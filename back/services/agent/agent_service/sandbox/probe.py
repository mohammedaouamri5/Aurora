"""What the host can actually enforce, decided once at startup.

The probe is the honest part of the sandbox. It does not assume bubblewrap
exists, that user namespaces are permitted, or that Landlock is present: it
checks each one and reports a single effective mode. From that:

* ``enforce``  -- everything holds; process skills run sandboxed;
* ``refuse``   -- something is missing and the operator has not overridden the
  requirement; process skills refuse to run;
* ``disabled`` -- the operator explicitly set ``SANDBOX_REQUIRED=0``; the one
  and only unrestricted path, logged loudly on every use.

The mode is surfaced through ``/health`` so a deployment cannot quietly be
running with less isolation than it thinks.
"""

from __future__ import annotations

import logging
import shutil
import subprocess
from dataclasses import dataclass

from ..config import settings
from . import landlock

log = logging.getLogger("aurora-agent.sandbox.probe")

_SMOKE_TIMEOUT = 5.0


@dataclass(frozen=True)
class SandboxProbe:
    bwrap: bool
    userns: bool
    landlock_abi: int
    required: bool
    detail: str = ""

    @property
    def enforce(self) -> bool:
        return self.bwrap and self.userns and self.landlock_abi >= 1

    @property
    def mode(self) -> str:
        if not self.required:
            return "disabled"
        return "enforce" if self.enforce else "refuse"

    def as_dict(self) -> dict:
        return {
            "mode": self.mode,
            "bwrap": self.bwrap,
            "userns": self.userns,
            "landlockAbi": self.landlock_abi,
            "required": self.required,
            "detail": self.detail,
        }


def _bwrap_smoke(bwrap: str) -> bool:
    """Run bwrap with a user namespace to prove it works here.

    A bind mount of ``/`` read-only is the smallest thing that exercises
    ``CLONE_NEWUSER`` and the mount namespace without depending on distro
    layout. The exit status is the answer; a container that forbids unprivileged
    user namespaces fails here rather than at the first skill invocation.
    """
    try:
        completed = subprocess.run(
            [
                bwrap,
                "--unshare-user",
                "--unshare-net",
                "--ro-bind",
                "/",
                "/",
                "--",
                "/bin/true",
            ],
            capture_output=True,
            timeout=_SMOKE_TIMEOUT,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        log.info("bwrap smoke test could not run: %s", exc)
        return False
    if completed.returncode != 0:
        log.info(
            "bwrap smoke test failed (%s): %s",
            completed.returncode,
            completed.stderr.decode("utf-8", "replace").strip()[:200],
        )
        return False
    return True


def run_probe(*, required: bool | None = None) -> SandboxProbe:
    bwrap_bin = settings.sandbox_bwrap_bin
    bwrap = bool(shutil.which(bwrap_bin) or shutil.which("bwrap"))
    resolved = shutil.which(bwrap_bin) or shutil.which("bwrap")
    userns = _bwrap_smoke(resolved) if resolved else False
    abi = landlock.abi_version()

    if required is None:
        required = settings.sandbox_required

    reasons: list[str] = []
    if not bwrap:
        reasons.append("bubblewrap not found")
    elif not userns:
        reasons.append("bubblewrap user namespace failed")
    if abi < 1:
        reasons.append("Landlock unavailable")
    detail = "ok" if not reasons else "; ".join(reasons)

    probe = SandboxProbe(
        bwrap=bwrap,
        userns=userns,
        landlock_abi=abi,
        required=bool(required),
        detail=detail,
    )
    log.info(
        "sandbox probe: mode=%s bwrap=%s userns=%s landlock_abi=%s (%s)",
        probe.mode,
        probe.bwrap,
        probe.userns,
        probe.landlock_abi,
        detail,
    )
    return probe


__all__ = ["SandboxProbe", "run_probe"]
