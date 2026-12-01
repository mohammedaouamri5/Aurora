"""Subprocess execution with sandboxing and resource limits."""
from __future__ import annotations

import logging
import os
import resource
import subprocess
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional, Dict

log = logging.getLogger("aurora-script-runner.runner")

MAX_RUNTIME_SECONDS = 120
MAX_MEMORY_MB = 512
MAX_OUTPUT_BYTES = 10 * 1024 * 1024  # 10MB


@dataclass
class RunResult:
    stdout: str
    stderr: str
    exit_code: int
    duration_ms: int
    killed: bool


def _set_limits() -> None:
    """Set resource limits for child process."""
    try:
        # CPU time limit (seconds)
        resource.setrlimit(resource.RLIMIT_CPU, (MAX_RUNTIME_SECONDS, MAX_RUNTIME_SECONDS))
    except Exception:
        pass
    try:
        # Memory limit (bytes)
        mem_limit = MAX_MEMORY_MB * 1024 * 1024
        resource.setrlimit(resource.RLIMIT_AS, (mem_limit, mem_limit))
        resource.setrlimit(resource.RLIMIT_DATA, (mem_limit, mem_limit))
        resource.setrlimit(resource.RLIMIT_STACK, (min(mem_limit, 8 * 1024 * 1024), min(mem_limit, 8 * 1024 * 1024)))
    except Exception:
        pass
    try:
        # File size limit
        resource.setrlimit(resource.RLIMIT_FSIZE, (MAX_OUTPUT_BYTES, MAX_OUTPUT_BYTES))
    except Exception:
        pass
    try:
        # Process limit (no fork bombs)
        resource.setrlimit(resource.RLIMIT_NPROC, (50, 50))
    except Exception:
        pass


def _prepare_script(script_path: str, runtime: str) -> str:
    """Prepare script for execution (set executable bit if needed). Returns command."""
    path = Path(script_path)
    runtime = runtime.lower() if runtime else "auto"

    # Make executable
    try:
        os.chmod(path, 0o755)
    except Exception:
        pass

    if runtime == "python" or runtime == "py":
        return f"python3 {path}"
    if runtime == "go":
        # For go, we might need to build first? Or if it's source, build; if binary, run directly
        # Assume source - try to build then run
        return f"python3 {path}"  # placeholder, handled specially below
    if runtime == "bash" or runtime == "sh" or runtime == "shell":
        return f"bash {path}"
    if runtime == "binary" or runtime == "bin":
        return str(path)

    # Auto-detect
    suffix = path.suffix.lower()
    if suffix == ".py":
        return f"python3 {path}"
    if suffix == ".sh":
        return f"bash {path}"
    if suffix == ".go":
        # Build and run
        return f"go run {path}"
    # Default: try to run directly
    return str(path)


def run_script(
    script_path: str,
    runtime: str = "auto",
    args: Optional[List[str]] = None,
    stdin: Optional[str] = None,
    timeout_seconds: int = 30,
    env: Optional[Dict[str, str]] = None,
) -> RunResult:
    """Run a script as a subprocess with sandboxing."""
    args = args or []
    timeout_seconds = min(timeout_seconds, MAX_RUNTIME_SECONDS)

    # Prepare working directory (isolated temp dir)
    workdir = tempfile.mkdtemp(prefix="script_run_")
    cmd = _prepare_script(script_path, runtime)
    # Build full command with args
    full_cmd = cmd.split() + args

    # Minimal env
    safe_env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "HOME": workdir,
        "TMPDIR": workdir,
        "PYTHONUNBUFFERED": "1",
    }
    if env:
        # Only allow whitelisted keys to prevent env injection
        allowed = {"LANG", "LC_ALL", "TZ"}
        for k, v in env.items():
            if k in allowed:
                safe_env[k] = v

    start = time.monotonic()
    killed = False
    try:
        proc = subprocess.Popen(
            full_cmd,
            cwd=workdir,
            stdin=subprocess.PIPE if stdin is not None else None,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=safe_env,
            preexec_fn=_set_limits,
            text=False,  # handle bytes for size limits
        )
        try:
            stdout_bytes, stderr_bytes = proc.communicate(input=stdin.encode("utf-8") if stdin else None, timeout=timeout_seconds)
        except subprocess.TimeoutExpired:
            proc.kill()
            try:
                proc.communicate(timeout=5)
            except Exception:
                pass
            killed = True
            stdout_bytes, stderr_bytes = b"", b""
            exit_code = -9  # SIGKILL
        else:
            exit_code = proc.returncode
    except Exception as exc:
        log.exception("failed to run script")
        stdout_bytes, stderr_bytes = b"", str(exc).encode("utf-8")
        exit_code = 1
        killed = False

    duration_ms = int((time.monotonic() - start) * 1000)

    # Truncate if too large
    if len(stdout_bytes) > MAX_OUTPUT_BYTES:
        stdout_bytes = stdout_bytes[:MAX_OUTPUT_BYTES] + b"\n[... truncated ...]"
    if len(stderr_bytes) > MAX_OUTPUT_BYTES:
        stderr_bytes = stderr_bytes[:MAX_OUTPUT_BYTES] + b"\n[... truncated ...]"

    # Decode safely
    try:
        stdout = stdout_bytes.decode("utf-8", errors="replace")
        stderr = stderr_bytes.decode("utf-8", errors="replace")
    except Exception:
        stdout = str(stdout_bytes)
        stderr = str(stderr_bytes)

    # Cleanup workdir
    try:
        import shutil
        shutil.rmtree(workdir, ignore_errors=True)
    except Exception:
        pass

    return RunResult(stdout=stdout, stderr=stderr, exit_code=exit_code, duration_ms=duration_ms, killed=killed)
