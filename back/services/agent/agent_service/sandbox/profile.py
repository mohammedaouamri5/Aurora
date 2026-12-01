"""The sandbox profile: what the kernel is asked to give a skill process.

This module is a pure builder. It takes the effective grants, the runtime's
argv and the per-run directories and returns a :class:`SandboxProfile` -- the
bwrap argv, the child environment, the resource limits and the Landlock EXECUTE
allowlist. It touches the filesystem only to create the cache subdirectories
that ``go`` expects to find; everything else is data.

Keeping it pure is what lets the unit tests assert the *shape* of the sandbox
(no ``/home`` in the mount list, no Aurora credential in the environment) without
a kernel that can enforce any of it. The isolation tests are the ones that prove
the kernel actually does what this asks for.
"""

from __future__ import annotations

import glob
import json
import os
from dataclasses import dataclass, field
from math import ceil
from pathlib import Path

#: Environment handed to a skill. Built from an allowlist, never inherited:
#: Aurora's database URL, object-store keys, Redis and LLM addresses, and the
#: caller's identity header simply do not exist in this dict.
BASE_ENV: dict[str, str] = {
    "PATH": "/usr/bin:/bin",
    "HOME": "/tmp",
    "TMPDIR": "/tmp",
    "LANG": "C.UTF-8",
    "PYTHONHASHSEED": "0",
    "PYTHONNOUSERSITE": "1",
    "PYTHONDONTWRITEBYTECODE": "1",
    "CGO_ENABLED": "0",
    "GOPROXY": "off",
    "GOFLAGS": "-mod=mod",
}

#: System directories always visible read-only inside the sandbox. Each is bound
#: with ``--ro-bind-try`` so an absent one (a non-usrmirge distro, a missing
#: cacerts package) is skipped instead of failing the launch.
_SYSTEM_RO_BINDS = (
    "/usr",
    "/bin",
    "/sbin",
    "/lib",
    "/lib64",
    "/etc/ld.so.cache",
    "/etc/ld.so.conf",
    "/etc/ld.so.conf.d",
    "/etc/ssl",
    "/etc/ca-certificates",
    "/etc/localtime",
    "/etc/nsswitch.conf",
    "/etc/passwd",
    "/etc/group",
    "/etc/hosts",
)

#: Executable-directory roots added to the Landlock allowlist when
#: ``system.exec`` is granted.
_SYSTEM_EXEC_ROOTS = (
    "/usr",
    "/bin",
    "/sbin",
    "/usr/sbin",
    "/usr/local/bin",
    "/usr/local/sbin",
    "/opt",
)

_LOADER_GLOBS = (
    "/lib/ld-linux*.so*",
    "/lib64/ld-linux*.so*",
    "/usr/lib/ld-linux*.so*",
    "/usr/lib64/ld-linux*.so*",
    "/lib/ld-musl*.so*",
    "/usr/lib/ld-musl*.so*",
)

CACHE_MOUNT = "/var/cache/aurora-skill"

#: Where the in-sandbox Landlock applier and its inputs are mounted. Landlock
#: cannot be applied before bwrap (a Landlock domain makes bwrap's own mount
#: propagation fail with EPERM), so it is applied *inside* the namespaces by a
#: tiny applier that then execs the runtime. These are the fixed paths that
#: applier sees.
INNER_DIR = "/run/aurora"
INNER_SCRIPT = f"{INNER_DIR}/inner.py"
LANDLOCK_SCRIPT = f"{INNER_DIR}/landlock.py"
PROFILE_MOUNT = f"{INNER_DIR}/profile.json"

#: The two trusted files copied into the sandbox for the applier. They are
#: mounted by their real path read-only; nothing else from the service is
#: visible.
_SANDBOX_SOURCE = Path(__file__).resolve().parent


@dataclass(frozen=True)
class ExecLimits:
    """The per-process ceilings, enforced top to bottom in the launcher.

    There is deliberately no ``RLIMIT_NPROC`` here. It counts processes per
    *real user* across the whole host, not per sandbox: a finite value that is
    below the user's current process count makes every ``fork`` fail, and one
    that is above it lets a skill exhaust the operator's own process budget --
    a denial of service against the host, not the skill. A real process cap
    needs the cgroups pids controller, which is a later phase; until then the
    PID namespace, the wall clock and RLIMIT_CPU are the bound.
    """

    mem_mb: int = 2048
    fsize_mb: int = 64
    nofile: int = 256
    stdout_bytes: int = 1024 * 1024
    stderr_bytes: int = 256 * 1024
    max_concurrent: int = 4


@dataclass(frozen=True)
class SandboxProfile:
    """Everything needed to launch and monitor one sandboxed run.

    ``inner_argv`` is the runtime command (what must run inside the sandbox);
    ``argv`` is the full bwrap command that ends with it. The runner uses
    ``argv`` in enforce mode and ``inner_argv`` in the operator-disabled mode.
    """

    inner_argv: list[str]
    argv: list[str]
    env: dict[str, str]
    cwd: str
    rlimits: dict[str, list[int]]
    exec_allow: list[str]
    timeout_seconds: float
    run_dir: str
    scratch: str
    cache: str
    skill_dir: str = ""

    def to_json(self) -> dict:
        return {
            "inner_argv": list(self.inner_argv),
            "argv": list(self.argv),
            "env": dict(self.env),
            "cwd": self.cwd,
            "rlimits": {k: list(v) for k, v in self.rlimits.items()},
            "exec_allow": list(self.exec_allow),
            "timeout_seconds": self.timeout_seconds,
            "run_dir": self.run_dir,
            "scratch": self.scratch,
            "cache": self.cache,
            "skill_dir": self.skill_dir,
        }

    @classmethod
    def from_json(cls, data: dict) -> "SandboxProfile":
        return cls(
            inner_argv=list(data["inner_argv"]),
            argv=list(data["argv"]),
            env=dict(data["env"]),
            cwd=data["cwd"],
            rlimits={k: list(v) for k, v in data["rlimits"].items()},
            exec_allow=list(data["exec_allow"]),
            timeout_seconds=float(data["timeout_seconds"]),
            run_dir=data["run_dir"],
            scratch=data["scratch"],
            cache=data["cache"],
            skill_dir=data.get("skill_dir", ""),
        )


def loader_paths() -> list[str]:
    found: list[str] = []
    for pattern in _LOADER_GLOBS:
        found.extend(glob.glob(pattern))
    return found


def _rlimits(timeout_seconds: float, limits: ExecLimits, is_go: bool) -> dict[str, list[int]]:
    cpu = int(ceil(timeout_seconds)) + 2
    rlimits: dict[str, list[int]] = {
        "CPU": [cpu, cpu],
        "FSIZE": [limits.fsize_mb * 1024 * 1024, limits.fsize_mb * 1024 * 1024],
        "NOFILE": [limits.nofile, limits.nofile],
        "CORE": [0, 0],
    }
    # Go reserves a large virtual address space up front, so RLIMIT_AS would
    # abort it. Memory for go_* is bounded by the wall clock and FSIZE instead
    # until cgroups land. Documented limitation, not a guarantee.
    if not is_go:
        rlimits["AS"] = [limits.mem_mb * 1024 * 1024, limits.mem_mb * 1024 * 1024]
    return rlimits


def _go_cache_subdirs(cache: Path) -> None:
    for name in ("go-build", "go-mod", "go-tmp"):
        (cache / name).mkdir(parents=True, exist_ok=True)


def build_profile(
    *,
    skill_id: str,
    skill_dir: str,
    runtime_type: str,
    inner_argv: list[str],
    run_dir: str,
    grants,
    exec_allow_extra: list[str],
    timeout_seconds: float,
    limits: ExecLimits,
    bwrap_bin: str,
    inner_python: str,
) -> SandboxProfile:
    """Assemble the sandbox description for one invocation.

    ``grants`` is the authorised tuple of
    :class:`~agent_service.permissions.Grant`. Only ``filesystem.read``,
    ``filesystem.write`` and ``system.exec`` influence the profile; anything
    else could not have been granted.

    ``inner_python`` is an interpreter that exists inside the sandbox and is
    used only for the Landlock applier in :mod:`agent_service.sandbox.inner`.
    It is never the runtime -- a disabled sandbox still runs ``inner_argv``
    directly.
    """
    run_path = Path(run_dir)
    scratch = run_path / "scratch"
    cache = run_path / "cache"
    scratch.mkdir(parents=True, exist_ok=True)
    cache.mkdir(parents=True, exist_ok=True)

    read_paths: list[str] = []
    write_paths: list[str] = []
    system_exec = False
    for grant in grants or ():
        if grant.permission == "filesystem.read":
            read_paths.extend((grant.scope or {}).get("paths") or [])
        elif grant.permission == "filesystem.write":
            write_paths.extend((grant.scope or {}).get("paths") or [])
        elif grant.permission == "system.exec":
            system_exec = True

    argv: list[str] = [
        bwrap_bin,
        "--unshare-user",
        "--unshare-pid",
        "--unshare-net",
        "--unshare-ipc",
        "--unshare-uts",
        "--die-with-parent",
        "--cap-drop",
        "ALL",
        "--clearenv",
    ]
    for path in _SYSTEM_RO_BINDS:
        argv += ["--ro-bind-try", path, path]
    # Overlay mounts first, then the specific bindings on top. bwrap applies
    # mounts in order, so a later bind is visible through an earlier one; binding
    # the skill directory *after* ``/tmp`` is what lets a skill tree that happens
    # to live under ``/tmp`` (as in tests) still be reached.
    argv += ["--bind", str(scratch), "/tmp"]
    argv += ["--bind", str(cache), CACHE_MOUNT]
    argv += ["--tmpfs", "/run"]
    # The in-sandbox Landlock applier, its syscall helper, and the profile it
    # reads -- all read-only, all trusted. Landlock is applied here rather than
    # in the outer launcher because a Landlock domain breaks bwrap's mount
    # setup; see :mod:`agent_service.sandbox.inner`.
    argv += ["--ro-bind", str(_SANDBOX_SOURCE / "inner.py"), INNER_SCRIPT]
    argv += ["--ro-bind", str(_SANDBOX_SOURCE / "landlock.py"), LANDLOCK_SCRIPT]
    argv += ["--ro-bind", str(run_path / "profile.json"), PROFILE_MOUNT]
    argv += ["--dev", "/dev", "--proc", "/proc"]
    # The skill's own code, read-only. Registration forbids a filesystem grant
    # from overlapping this tree in either direction.
    argv += ["--ro-bind", skill_dir, skill_dir]
    for path in sorted(set(read_paths)):
        argv += ["--ro-bind", path, path]
    for path in sorted(set(write_paths)):
        argv += ["--bind", path, path]
    argv += ["--chdir", skill_dir]

    env = dict(BASE_ENV)
    env.update(
        {
            "GOCACHE": f"{CACHE_MOUNT}/go-build",
            "GOMODCACHE": f"{CACHE_MOUNT}/go-mod",
            "GOTMPDIR": f"{CACHE_MOUNT}/go-tmp",
        }
    )
    for key, value in env.items():
        argv += ["--setenv", key, value]

    # The bwrap command is the Landlock applier, not the runtime: it installs
    # the allowlist from the mounted profile and then execs ``inner_argv``.
    argv += ["--", inner_python, "-I", INNER_SCRIPT, PROFILE_MOUNT]

    is_go = runtime_type in ("go_run", "go_binary")
    if runtime_type == "go_run":
        _go_cache_subdirs(cache)
        # ``go run`` compiles into GOTMPDIR and then executes the result, so the
        # cache tree has to be executable for the runtime itself.
        exec_allow_extra = [*exec_allow_extra, str(cache)]

    exec_allow: list[str] = [bwrap_bin, skill_dir]
    exec_allow += loader_paths()
    exec_allow += list(exec_allow_extra)
    if system_exec:
        exec_allow += [p for p in _SYSTEM_EXEC_ROOTS]

    return SandboxProfile(
        inner_argv=list(inner_argv),
        argv=argv,
        env=env,
        cwd=skill_dir,
        rlimits=_rlimits(timeout_seconds, limits, is_go),
        exec_allow=exec_allow,
        timeout_seconds=float(timeout_seconds),
        run_dir=str(run_path),
        scratch=str(scratch),
        cache=str(cache),
        skill_dir=skill_dir,
    )


__all__ = [
    "BASE_ENV",
    "CACHE_MOUNT",
    "ExecLimits",
    "SandboxProfile",
    "build_profile",
    "loader_paths",
]
