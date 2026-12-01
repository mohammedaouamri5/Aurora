"""Sandboxed process execution: probe, profile, launcher, runner.

The public surface is intentionally small. :func:`run_probe` answers what the
host can enforce; :class:`SandboxRunner` runs one profile under those limits;
:func:`build_profile` turns grants plus a runtime argv into that profile. The
process executor in :mod:`agent_service.executor.process` is the only caller.
"""

from .profile import ExecLimits, SandboxProfile, build_profile
from .probe import SandboxProbe, run_probe
from .runner import CommandBuilder, ExecResult, SandboxRunner, SandboxUnavailable

__all__ = [
    "CommandBuilder",
    "ExecLimits",
    "ExecResult",
    "SandboxProfile",
    "SandboxProbe",
    "SandboxRunner",
    "SandboxUnavailable",
    "build_profile",
    "run_probe",
]
