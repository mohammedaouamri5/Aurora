"""Run a skill's own program inside the sandbox: the process runtimes.

One executor serves ``go_binary``, ``go_run``, ``python`` and
``python_function``. They differ only in the argv they hand to the shared
sandbox; everything security-relevant -- authorisation, the profile, the
launcher, the limits -- is identical by construction, so a new runtime cannot
quietly appear with a weaker path.

The contract with the program is deliberately narrow:

* the arguments arrive as one JSON object on stdin;
* the program prints one JSON value on stdout and nothing else;
* diagnostics go to stderr;
* exit code 0 means the JSON on stdout is the result, non-zero means failure.

A zero exit with non-JSON on stdout is an error, not a text result. A skill that
wants to return a string prints a JSON string; letting a stray ``print`` become
a successful result would make every skill's real output ambiguous.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
import uuid
from pathlib import Path

from ..permissions import PERM_SYSTEM_EXEC
from ..registry.store import (
    RUNTIME_GO_BINARY,
    RUNTIME_GO_RUN,
    RUNTIME_PYTHON,
    RUNTIME_PYTHON_FUNCTION,
)
from ..sandbox import ExecLimits, SandboxRunner, build_profile
from .dispatch import SkillError

log = logging.getLogger("aurora-agent.executor.process")

#: The body of the ``python_function`` shim. Run with ``-c`` so nothing extra has
#: to be mounted into the sandbox: the shim is part of the audit surface here,
#: not a file the skill could shadow.
PYRUNNER = r"""
import importlib.util, json, sys

target = sys.argv[1]
path, _, func_name = target.rpartition(":")
payload = json.load(sys.stdin)

spec = importlib.util.spec_from_file_location("aurora_skill_entry", path)
if spec is None or spec.loader is None:
    print(f"cannot load {path}", file=sys.stderr)
    raise SystemExit(2)
module = importlib.util.module_from_spec(spec)
sys.modules["aurora_skill_entry"] = module
spec.loader.exec_module(module)

func = getattr(module, func_name, None)
if not callable(func):
    print(f"{func_name} is not a callable in {path}", file=sys.stderr)
    raise SystemExit(2)

json.dump(func(payload), sys.stdout)
"""

_STDERR_TAIL = 4000


def validate_entrypoint(entrypoint, skill_dir, *, runtime_type: str) -> str:
    """Resolve and contain an entrypoint beneath the skill's own directory.

    Returns the normalised entrypoint (``file.py:func`` kept for
    ``python_function``). Raises :class:`ValueError` on anything absolute,
    traversing, missing, or resolving outside the skill directory via a symlink.
    """
    if not isinstance(entrypoint, str) or not entrypoint or entrypoint != entrypoint.strip():
        raise ValueError("entrypoint must be a non-empty relative path")

    raw_path = entrypoint
    func: str | None = None
    if runtime_type == RUNTIME_PYTHON_FUNCTION:
        if ":" not in entrypoint:
            raise ValueError("python_function entrypoint must be 'file.py:function'")
        raw_path, _, func = entrypoint.rpartition(":")
        if not func.isidentifier():
            raise ValueError(f"{func!r} is not a valid function name")
    elif ":" in entrypoint:
        raise ValueError("entrypoint must not contain ':' for this runtime")

    if Path(raw_path).is_absolute():
        raise ValueError("entrypoint must be relative, not absolute")
    if ".." in Path(raw_path).parts:
        raise ValueError("entrypoint must not contain '..'")

    base = Path(skill_dir).resolve()
    if not base.is_dir():
        raise ValueError(f"skill directory {base} does not exist")
    target = (base / raw_path).resolve()
    if target != base and base not in target.parents:
        raise ValueError("entrypoint escapes the skill directory")

    if runtime_type in (RUNTIME_PYTHON, RUNTIME_PYTHON_FUNCTION, RUNTIME_GO_BINARY):
        if not target.is_file():
            raise ValueError(f"entrypoint {raw_path!r} is not a file")
    if runtime_type == RUNTIME_GO_BINARY and not os.access(target, os.X_OK):
        raise ValueError(f"entrypoint {raw_path!r} is not executable")
    if runtime_type == RUNTIME_GO_RUN and not target.exists():
        raise ValueError(f"entrypoint {raw_path!r} does not exist")
    if not target.exists():
        raise ValueError(f"entrypoint {raw_path!r} does not exist")

    relative = "." if target == base else str(target.relative_to(base))
    return f"{relative}:{func}" if func else relative


class ProcessExecutor:
    """Runs the program described by a process-runtime record, sandboxed."""

    requires_authorization = True
    runtime_type = "process"

    def __init__(
        self,
        runner: SandboxRunner,
        *,
        base_dir: str,
        python_bin: str,
        go_bin: str,
        default_timeout: float,
        limits: ExecLimits,
        max_timeout: float = 300.0,
    ):
        self._runner = runner
        self._limits = limits
        self._base_dir = Path(base_dir)
        self._python_bin = python_bin
        self._go_bin = go_bin
        self._default_timeout = default_timeout
        self._max_timeout = max_timeout
        self._go_root = self._discover_go_root(go_bin)

    # -- setup --------------------------------------------------------------

    @staticmethod
    def _discover_go_root(go_bin: str) -> str | None:
        try:
            completed = subprocess.run(
                [go_bin, "env", "GOROOT"],
                capture_output=True,
                timeout=5,
            )
        except (OSError, subprocess.TimeoutExpired):
            return None
        if completed.returncode != 0:
            return None
        root = completed.stdout.decode("utf-8", "replace").strip()
        return root or None

    def _skill_dir(self, skill_id: str) -> str:
        if not skill_id or "/" in skill_id or skill_id in (".", ".."):
            raise SkillError(f"unsafe skill_id {skill_id!r}")
        base = self._base_dir.resolve()
        target = (base / skill_id).resolve()
        if target != base and base not in target.parents:
            raise SkillError(f"skill {skill_id!r} resolves outside {base}")
        return str(target)

    # -- execution ----------------------------------------------------------

    def run(self, record, arguments: dict, grants=()) -> object:
        skill_dir = self._skill_dir(record.skill_id)
        if not Path(skill_dir).is_dir():
            raise SkillError(f"{record.skill_id}: skill directory {skill_dir} is missing")
        try:
            entrypoint = validate_entrypoint(
                record.entrypoint, skill_dir, runtime_type=record.runtime_type
            )
        except ValueError as exc:
            raise SkillError(f"{record.skill_id}: {exc}") from exc

        inner_argv, exec_allow_extra = self._inner_argv(record, entrypoint, skill_dir)
        timeout = self._timeout(record)

        runs_root = self._base_dir / "_runs"
        runs_root.mkdir(parents=True, exist_ok=True)
        run_dir = runs_root / uuid.uuid4().hex
        limits = self._limits
        try:
            profile = build_profile(
                skill_id=record.skill_id,
                skill_dir=skill_dir,
                runtime_type=record.runtime_type,
                inner_argv=inner_argv,
                run_dir=str(run_dir),
                grants=grants,
                exec_allow_extra=exec_allow_extra,
                timeout_seconds=timeout,
                limits=limits,
                bwrap_bin=self._bwrap_bin(),
                inner_python=self._resolved_python(),
            )
            stdin = json.dumps(arguments or {}).encode("utf-8")
            result = self._runner.run(profile, stdin)
        finally:
            shutil.rmtree(run_dir, ignore_errors=True)

        return self._interpret(record, result)

    def _bwrap_bin(self) -> str:
        # The probe already resolved this; the profile only needs a path for the
        # argv. Fall back to the literal setting so a disabled sandbox still
        # builds a (never-run) argv.
        from ..config import settings

        return shutil.which(settings.sandbox_bwrap_bin) or settings.sandbox_bwrap_bin

    def _resolved_python(self) -> str:
        """The interpreter the in-sandbox Landlock applier runs under."""
        return shutil.which(self._python_bin) or self._python_bin

    def _timeout(self, record) -> float:
        configured = getattr(record, "timeout_seconds", None)
        if configured is None:
            return self._default_timeout
        return float(max(1, min(int(configured), int(self._max_timeout))))

    def _inner_argv(self, record, entrypoint: str, skill_dir: str):
        runtime = record.runtime_type
        if runtime == RUNTIME_GO_BINARY:
            binary = str(Path(skill_dir) / entrypoint)
            return [binary], []
        if runtime == RUNTIME_GO_RUN:
            package = entrypoint
            if package != "." and not package.startswith(("./", "../")):
                package = f"./{package}"
            resolved_go = shutil.which(self._go_bin) or self._go_bin
            extra = [resolved_go]
            if self._go_root:
                extra.append(self._go_root)
            return [self._go_bin, "run", package], extra
        if runtime == RUNTIME_PYTHON:
            return [self._python_bin, "-I", str(Path(skill_dir) / entrypoint)], [
                shutil.which(self._python_bin) or self._python_bin
            ]
        if runtime == RUNTIME_PYTHON_FUNCTION:
            relative_file, _, func = entrypoint.rpartition(":")
            target = f"{Path(skill_dir) / relative_file}:{func}"
            return [self._python_bin, "-I", "-c", PYRUNNER, target], [
                shutil.which(self._python_bin) or self._python_bin
            ]
        raise SkillError(f"{record.skill_id}: unsupported runtime {runtime!r}")

    def _interpret(self, record, result) -> object:
        stderr_tail = result.stderr.decode("utf-8", "replace")[-_STDERR_TAIL:].strip()
        if result.timed_out:
            raise SkillError(
                f"{record.skill_id}: timed out after {result.duration_ms} ms"
            )
        if result.output_exceeded:
            raise SkillError(f"{record.skill_id}: output limit exceeded")
        if result.returncode != 0:
            raise SkillError(
                f"{record.skill_id}: exited with {result.returncode}"
                + (f": {stderr_tail}" if stderr_tail else "")
            )
        stdout = result.stdout.decode("utf-8", "replace")
        if not stdout.strip():
            raise SkillError(f"{record.skill_id}: produced no output on stdout")
        try:
            return json.loads(stdout)
        except ValueError as exc:
            raise SkillError(
                f"{record.skill_id}: stdout was not JSON ({exc}); "
                "skills must print exactly one JSON value"
            ) from exc


__all__ = ["PYRUNNER", "ProcessExecutor", "validate_entrypoint"]
