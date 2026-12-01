"""The trusted outer launcher: apply resource limits, then exec bubblewrap.

This is the only piece of the system that runs with the full privileges of the
agent service and then deliberately drops them. It is a separate process for one
reason: ``execve`` replaces the process image, so the resource limits installed
here are inherited by bwrap and, through it, by the skill -- while the code that
installed them is gone before any skill code runs.

Landlock is *not* installed here. A Landlock domain on the process makes bwrap's
own mount-propagation step fail with ``EPERM``, so the EXECUTE allowlist is
installed inside the namespaces instead, by
:mod:`agent_service.sandbox.inner`, which bwrap runs as its command and which
then execs the runtime.

If any step raises, the process exits non-zero and nothing is executed. The
runner treats a failed launch as a failed skill; there is no fallback path here.
"""

from __future__ import annotations

import json
import os
import resource
import sys

from .profile import SandboxProfile


def _apply_rlimits(rlimits: dict[str, list[int]]) -> None:
    for name, pair in rlimits.items():
        limit = getattr(resource, f"RLIMIT_{name}", None)
        if limit is None:  # pragma: no cover - platform dependent
            continue
        soft, hard = int(pair[0]), int(pair[1])
        try:
            resource.setrlimit(limit, (soft, hard))
        except (ValueError, OSError) as exc:
            raise SystemExit(f"cannot set RLIMIT_{name}: {exc}") from exc


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("usage: python -m agent_service.sandbox.launcher <profile.json>", file=sys.stderr)
        return 2
    with open(argv[1], "r", encoding="utf-8") as handle:
        profile = SandboxProfile.from_json(json.load(handle))

    _apply_rlimits(profile.rlimits)
    os.execve(profile.argv[0], profile.argv, profile.env)
    # execve never returns on success.
    print("execve failed", file=sys.stderr)  # pragma: no cover
    return 127  # pragma: no cover


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
