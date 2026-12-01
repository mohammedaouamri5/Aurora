"""The Landlock EXECUTE allowlist, via the raw syscalls.

Landlock is the mechanism behind the ``system.exec`` permission. The launcher
installs a ruleset that handles exactly one access right -- EXECUTE -- and then
allows it beneath an explicit set of paths. Everything else in the mount view is
still not executable: ``/bin/sh``, ``curl`` and ``ssh`` return ``EACCES`` to a
skill that was not granted ``system.exec``.

Handling only EXECUTE is deliberate. Landlock filters the file-open path too,
so a ruleset that also handled READ_FILE/WRITE_FILE would police bwrap's own
bind mounts and the interpreter's library loads. EXECUTE-only leaves those alone
(``execve`` is the only thing filtered), which is what makes it safe to apply
before bwrap builds the sandbox.

No Python binding exists for Landlock in the standard library, so this is a
thin, auditable ctypes wrapper over three generic syscalls (444-446 on every
architecture that supports Landlock). If any of it fails the launcher fails
closed; a host without Landlock is a host that refuses process skills.
"""

from __future__ import annotations

import ctypes
import errno
import logging
import os

log = logging.getLogger("aurora-agent.sandbox.landlock")

# Generic syscall numbers. Landlock's three calls were assigned in the
# asm-generic range, so they are the same on x86_64, aarch64 and friends.
_SYS_CREATE_RULESET = 444
_SYS_ADD_RULE = 445
_SYS_RESTRICT_SELF = 446

_LANDLOCK_CREATE_RULESET_VERSION = 1
_LANDLOCK_RULE_PATH_BENEATH = 1
_LANDLOCK_ACCESS_FS_EXECUTE = 1 << 0

_PR_SET_NO_NEW_PRIVS = 38

# struct landlock_ruleset_attr for a filesystem-only ruleset. Passing only the
# first field is legal: fields beyond the given size are treated as zero, so
# network is simply left unhandled (unrestricted) on kernels that have it.
class _RulesetAttr(ctypes.Structure):
    _fields_ = [("handled_access_fs", ctypes.c_uint64)]


# struct landlock_path_beneath_attr is __attribute__((packed)).
class _PathBeneathAttr(ctypes.Structure):
    _pack_ = 1
    _fields_ = [
        ("allowed_access", ctypes.c_uint64),
        ("parent_fd", ctypes.c_int32),
    ]


def _libc() -> ctypes.CDLL:
    return ctypes.CDLL(None, use_errno=True)


def abi_version() -> int:
    """The Landlock ABI version, or 0 when Landlock is unavailable.

    ``landlock_create_ruleset(NULL, 0, LANDLOCK_CREATE_RULESET_VERSION)`` is the
    documented way to ask; it returns the ABI or -1 with ENOSYS/EOPNOTSUPP.
    """
    try:
        fn = _libc().syscall
    except OSError:  # pragma: no cover - exotic
        return 0
    fn.argtypes = [
        ctypes.c_long,
        ctypes.c_void_p,
        ctypes.c_size_t,
        ctypes.c_uint,
    ]
    fn.restype = ctypes.c_long
    result = fn(_SYS_CREATE_RULESET, None, 0, _LANDLOCK_CREATE_RULESET_VERSION)
    return int(result) if result >= 0 else 0


def _create_ruleset(handled: int) -> int:
    attr = _RulesetAttr(handled_access_fs=handled)
    fn = _libc().syscall
    fn.argtypes = [ctypes.c_long, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_uint]
    fn.restype = ctypes.c_long
    fd = fn(
        _SYS_CREATE_RULESET,
        ctypes.byref(attr),
        ctypes.sizeof(attr),
        0,
    )
    if fd < 0:
        raise OSError(ctypes.get_errno(), "landlock_create_ruleset failed")
    return int(fd)


def _add_path_rule(ruleset_fd: int, path: str, access: int) -> None:
    target_fd = os.open(path, os.O_PATH | os.O_CLOEXEC)
    try:
        attr = _PathBeneathAttr(allowed_access=access, parent_fd=target_fd)
        fn = _libc().syscall
        fn.argtypes = [
            ctypes.c_long,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_void_p,
            ctypes.c_uint,
        ]
        fn.restype = ctypes.c_long
        result = fn(
            _SYS_ADD_RULE,
            ruleset_fd,
            _LANDLOCK_RULE_PATH_BENEATH,
            ctypes.byref(attr),
            0,
        )
        if result < 0:
            raise OSError(ctypes.get_errno(), f"landlock_add_rule failed for {path}")
    finally:
        os.close(target_fd)


def _restrict_self(ruleset_fd: int) -> None:
    fn = _libc().syscall
    fn.argtypes = [ctypes.c_long, ctypes.c_int, ctypes.c_uint]
    fn.restype = ctypes.c_long
    result = fn(_SYS_RESTRICT_SELF, ruleset_fd, 0)
    if result < 0:
        raise OSError(ctypes.get_errno(), "landlock_restrict_self failed")


def _set_no_new_privs() -> None:
    fn = _libc().prctl
    fn.argtypes = [ctypes.c_int, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_ulong]
    fn.restype = ctypes.c_int
    if fn(_PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0) != 0:
        raise OSError(ctypes.get_errno(), "prctl(PR_SET_NO_NEW_PRIVS) failed")


def apply_execute_allowlist(paths: list[str]) -> int:
    """Restrict this process to executing only files beneath ``paths``.

    The restriction survives ``execve`` and is inherited by every descendant, so
    installing it before bwrap launches is enough. Returns the number of rules
    actually installed. Raises on any failure: a launcher that cannot enforce
    the rule must not go on to start an unconfined process.
    """
    abi = abi_version()
    if abi < 1:
        raise RuntimeError("Landlock is not available on this kernel")

    ruleset_fd = _create_ruleset(_LANDLOCK_ACCESS_FS_EXECUTE)
    installed = 0
    try:
        for path in paths:
            if not path:
                continue
            if not os.path.exists(path):
                continue
            try:
                _add_path_rule(ruleset_fd, path, _LANDLOCK_ACCESS_FS_EXECUTE)
            except OSError as exc:
                # ENOMSG means the filesystem cannot be confined (e.g. some
                # network filesystems). Skip it, but do not let it abort the
                # ruleset: the paths that did work still constrain exec.
                if exc.errno == errno.ENOMSG:
                    log.warning("landlock: %s cannot be confined; skipping", path)
                    continue
                raise
            installed += 1
        _set_no_new_privs()
        _restrict_self(ruleset_fd)
    finally:
        os.close(ruleset_fd)
    return installed


__all__ = ["abi_version", "apply_execute_allowlist"]
