"""Run one sandbox profile: spawn it, bound it, and collect its bytes.

The runner is deliberately the *only* code that turns a profile into a process.
It owns the four things a sandboxed skill can do to hurt the host regardless of
the filesystem view:

* run forever            -> wall-clock timeout, process-group kill;
* allocate without bound -> RLIMIT_AS / RLIMIT_CPU installed by the launcher;
* flood stdout/stderr    -> bounded read buffers, process-group kill on
                            overflow (an unbounded pipe would be read into
                            memory long before the child noticed);
* leave processes behind -> ``start_new_session`` and ``killpg`` on the whole
                            group, on timeout *and* on overflow.

The `command_builder` seam exists for the contract tests: it replaces the bwrap
launch with a direct one so the JSON/stdin/stdout/exit-code handling can be
tested without a kernel that can enforce the sandbox. It is never used by the
production container, and setting it disables the fail-closed mode check, so it
is explicit and reviewed rather than ambient.
"""

from __future__ import annotations

import logging
import os
import signal
import subprocess
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from .profile import ExecLimits, SandboxProfile
from .probe import SandboxProbe

log = logging.getLogger("aurora-agent.sandbox.runner")

#: ``(cmd, env, cwd)``. The default runs the trusted launcher; tests substitute a
#: builder that execs ``profile.inner_argv`` directly.
CommandBuilder = Callable[[SandboxProfile], tuple[list[str], dict[str, str], str]]


class SandboxUnavailable(RuntimeError):
    """The sandbox could not be established and the policy is to refuse."""


@dataclass
class ExecResult:
    returncode: int
    stdout: bytes
    stderr: bytes
    timed_out: bool = False
    output_exceeded: bool = False
    duration_ms: int = 0

    @property
    def ok(self) -> bool:
        return (
            self.returncode == 0
            and not self.timed_out
            and not self.output_exceeded
        )


class SandboxRunner:
    def __init__(
        self,
        probe: SandboxProbe,
        *,
        limits: ExecLimits | None = None,
        python_bin: str | None = None,
        command_builder: CommandBuilder | None = None,
    ):
        self._probe = probe
        self._limits = limits or ExecLimits()
        self._python_bin = python_bin or _service_python()
        self._command_builder = command_builder
        self._semaphore = threading.BoundedSemaphore(max(1, self._limits.max_concurrent))

    @property
    def probe(self) -> SandboxProbe:
        return self._probe

    @property
    def mode(self) -> str:
        return self._probe.mode

    def run(self, profile: SandboxProfile, stdin: bytes) -> ExecResult:
        if self._command_builder is not None:
            cmd, env, cwd = self._command_builder(profile)
        elif self._probe.mode == "refuse":
            raise SandboxUnavailable(
                f"process skills are refused: {self._probe.detail} "
                "(set SANDBOX_REQUIRED=0 to run without a sandbox, at your own risk)"
            )
        elif self._probe.mode == "disabled":
            log.warning(
                "SANDBOX_REQUIRED=0: running %s WITHOUT a sandbox",
                profile.skill_dir or profile.cwd,
            )
            cmd, env, cwd = profile.inner_argv, profile.env, profile.cwd
        else:
            profile_path = self._write_profile(profile)
            cmd = [self._python_bin, "-m", "agent_service.sandbox.launcher", profile_path]
            env = {"PATH": "/usr/bin:/bin", "PYTHONUNBUFFERED": "1"}
            cwd = profile.run_dir

        started = time.monotonic()
        with self._semaphore:
            result = self._spawn(
                cmd,
                env,
                cwd,
                stdin,
                timeout=profile.timeout_seconds,
            )
        result.duration_ms = int((time.monotonic() - started) * 1000)
        return result

    # -- internals ----------------------------------------------------------

    def _write_profile(self, profile: SandboxProfile) -> str:
        import json

        path = Path(profile.run_dir) / "profile.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(profile.to_json()), encoding="utf-8")
        return str(path)

    def _spawn(
        self,
        cmd: list[str],
        env: dict[str, str],
        cwd: str,
        stdin: bytes,
        *,
        timeout: float,
    ) -> ExecResult:
        try:
            proc = subprocess.Popen(
                cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                env=env,
                cwd=cwd,
                start_new_session=True,
                close_fds=True,
            )
        except OSError as exc:
            raise SandboxUnavailable(f"could not start sandboxed process: {exc}") from exc

        exceeded = threading.Event()

        def kill_group() -> None:
            try:
                os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass

        def pump(stream, sink: bytearray, cap: int) -> None:
            total = 0
            try:
                while True:
                    chunk = stream.read(65536)
                    if not chunk:
                        break
                    total += len(chunk)
                    if len(sink) < cap:
                        sink.extend(chunk[: cap - len(sink)])
                    if total > cap:
                        exceeded.set()
                        kill_group()
                        break
            finally:
                try:
                    stream.close()
                except OSError:
                    pass

        def feed() -> None:
            try:
                if stdin:
                    proc.stdin.write(stdin)
                    proc.stdin.flush()
            except (BrokenPipeError, ValueError, OSError):
                pass
            finally:
                try:
                    proc.stdin.close()
                except (BrokenPipeError, OSError):
                    pass

        out_buf = bytearray()
        err_buf = bytearray()
        threads = [
            threading.Thread(
                target=pump, args=(proc.stdout, out_buf, self._limits.stdout_bytes)
            ),
            threading.Thread(
                target=pump, args=(proc.stderr, err_buf, self._limits.stderr_bytes)
            ),
            threading.Thread(target=feed),
        ]
        for thread in threads:
            thread.daemon = True
            thread.start()

        timed_out = False
        try:
            proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            kill_group()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:  # pragma: no cover - SIGKILL is final
                pass

        for thread in threads:
            thread.join(timeout=5)

        return ExecResult(
            returncode=proc.returncode if proc.returncode is not None else -1,
            stdout=bytes(out_buf),
            stderr=bytes(err_buf),
            timed_out=timed_out,
            output_exceeded=exceeded.is_set(),
        )


def _service_python() -> str:
    """The interpreter that can import ``agent_service`` and run the launcher.

    ``sys.executable`` is the venv interpreter the service itself is running
    under, which is exactly the one with this package on its path. It never runs
    skill code -- it only installs the kernel restrictions and execs bwrap.
    """
    import sys

    return sys.executable


__all__ = [
    "CommandBuilder",
    "ExecResult",
    "SandboxRunner",
    "SandboxUnavailable",
]
