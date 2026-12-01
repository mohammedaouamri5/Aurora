"""Apply the Landlock EXECUTE allowlist *inside* the sandbox, then exec.

Landlock cannot be installed before bwrap: a Landlock domain on the process
makes bwrap's own mount-propagation step fail with ``EPERM``. So the order is
inverted. The trusted *outer* launcher applies the resource limits and execs
bwrap; bwrap runs this applier as the first command inside the namespaces; the
applier installs the same allowlist and then replaces itself with the skill's
runtime.

Because it runs after bwrap, every allowlist path is resolved in the sandbox's
own mount view -- the same view the runtime will see. The profile JSON is
mounted read-only beside this file, and only ``exec_allow`` and ``inner_argv``
are read from it. Nothing here imports the service; the two files mounted
together (this one and ``landlock.py``) are the whole audit surface.
"""

from __future__ import annotations

import json
import os
import sys

# ``-I`` (isolated) includes ``-P``, which deliberately does not put the
# script's directory on ``sys.path``. The applier's sibling module is right
# here, so add it back explicitly.
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import landlock  # noqa: E402 - must follow the path fix above


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("usage: inner.py <profile.json>", file=sys.stderr)
        return 2
    with open(argv[1], "r", encoding="utf-8") as handle:
        profile = json.load(handle)

    # Raises on any failure: if the allowlist cannot be installed the runtime
    # must not start, and a non-zero exit is how that refusal reaches the
    # runner. There is no unconfined fallback here.
    landlock.apply_execute_allowlist(profile.get("exec_allow") or [])

    runtime = list(profile["inner_argv"])
    os.execve(runtime[0], runtime, profile.get("env") or {})
    print("execve failed", file=sys.stderr)  # pragma: no cover
    return 127  # pragma: no cover


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
