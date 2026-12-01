# Sandbox V1 Security

This document captures the threat model, the design constraints that forced the
approach ("Secure V1"), and the concrete guarantees it provides. It is intended
to be the source of truth for operators reviewing how a registered skill runs on
the host.

## Threat model

The attacker is a registered skill. The skill's manifest is written by its
maintainer, but the code inside `entrypoint` runs in the sandbox. The following
properties must hold, with no silent fallback:

- A skill cannot read files outside the set of host paths the operator granted
  (`filesystem.read`), cannot write outside `filesystem.write`, and cannot
  execute binaries outside `system.exec`.
- A skill cannot create arbitrary processes; `go_run`, `go_binary`, `python` and
  `python_function` all share one fail-closed execution path.
- The sandbox rejects the run if its prerequisites cannot be satisfied. The
  host never "falls back" to unconfined execution when `SANDBOX_REQUIRED=1`
  (default).
- A skill cannot escalate by overriding environment variables, paths or the
  permission set. The environment is an allowlist. The decision to run is taken
  at the dispatch choke point, never inside the skill.
- Network is not made available to the sandbox. `network` is declared but
  unsupported in V1 and any required network permission is refused.
  `--unshare-net` is always applied.
- Consuming a `once` grant is atomic with execution (it is only marked used
  after the runner started), so a skill that aborts cannot steal the approval.

## Prerequisites

| Check | Why |
|---|---|
| `bwrap` available | bubblewrap is the user-namespaced chroot that builds the view. |
| unprivileged user namespaces enabled | `--unshare-user` must work. |
| Landlock ABI >= 1 | the EXECUTE allowlist is enforced with Landlock. |

If any is missing and `SANDBOX_REQUIRED=1`, `run_probe` returns `refuse` and the
service will not execute a process runtime.

The mode (`enforce` / `refuse` / `disabled`) is exposed at `/health` as
`sandbox`.

`disabled` is only possible with `SANDBOX_REQUIRED=0` (default off), is
WARNING-logged on every use, and is not intended for production. It must not be
used to "paper over" a missing prerequisite.

## The one choke point

All authorisation lives in `PermissionManager`. At `Dispatcher.execute`:

1. Resolve and expand `$result` references, validate JSON Schema.
2. If the selected executor requires authorisation, call `authorize(record, owner_id)`.
3. `NeedDecision` → `PermissionRequired` (propagated to the client as an ask).
4. `Refused` (`denied` or `unavailable`) → `PermissionDenied` (cannot run).
5. `Allowed` → run, passing the `grants` tuple; `once` grants are consumed after
   the executor is entered.

`http` executors declare `requires_authorization=False`. Process executors
(`go_binary`, `go_run`, `python`, `python_function`) all share the same
`requires_authorization=True` and the same executor class (`ProcessExecutor`).

Nothing below the dispatcher may grant or deny. A process runtime cannot bypass
consent.

## Permissions vocabulary (V1)

| Permission | Scope | Enforcement | Notes |
|---|---|---|---|
| `filesystem.read` | `{"paths": ["/abs/host/dir", ...]}` | `--ro-bind` of each granted path to itself. The path must exist at registration, be absolute, canonical, not contain `..`, and not overlap `SKILL_EXEC_BASE`. | Grant must cover declared paths. |
| `filesystem.write` | `{"paths": [...]}` | `--bind` (writable). Same invariants as read. | Never recursive across Aurora control directories. |
| `system.exec` | none | EXECUTE-only Landlock allowlist: only paths in `exec_allow` are executable. | Required to `execve` anything outside the minimal runtime (e.g. `/bin/sh`). |
| `network` | none | none (broker deferred) | If required, authorisation returns `Refused(unavailable)`. Optional is logged as a notice. Always `--unshare-net`. |

`device.*` are reserved and rejected at registration and at decision time.

## Sandbox shape

- Namespaces: user (unshare-user), pid, net (unshare-net), ipc, uts; `--die-with-parent`.
- Caps: `--cap-drop ALL` (no Linux capabilities).
- FS view: `--ro-bind-try` of `/usr`, `/bin`, `/sbin`, `/lib`, `/lib64`, `/etc/*` essentials for libraries and CA roots; the skill's directory read-only; granted read/write paths as specified; scratch at `/tmp` (bind from run scratch), cache at `/var/cache/aurora-skill` (bind), `--tmpfs /run`, `--dev /dev`, `--proc /proc`. Order: overlays (tmp, cache, tmpfs/dev/proc) precede specific skill/grant binds (so a grant under `/tmp` is reachable).
- Environment: allowlisted (`PATH=/usr/bin:/bin`, `HOME=/tmp`, `TMPDIR=/tmp`, `LANG=C.UTF-8`, `PYTHON*` hygiene, `CGO_ENABLED=0`, `GOPROXY=off`, `GOFLAGS=-mod=mod`). No Aurora credentials, DB URLs, S3, Redis or caller headers.
- Resource limits: `RLIMIT_CPU`, `RLIMIT_AS` (absent for `go_run`/`go_binary` for now), `RLIMIT_FSIZE`, `RLIMIT_NOFILE`, `RLIMIT_MEMLOCK`, `RLIMIT_CORE`. `RLIMIT_NPROC` is removed (per-real-user global; unsafe).
- Landlock: EXECUTE-only, applied **inside** the namespaces by an inner applier (`agent_service/sandbox/inner.py`) because applying it before bwrap breaks bwrap's mount setup. The profile carries an `exec_allow` list and `inner_argv`; the applier `restrict_self` after installing the allowlist, then `execve`s the runtime.

### Landlock detail

The allowlist includes, at minimum: the interpreter (`inner_python`), the runtime
executable (python3/go), dynamic loaders (`/lib`, `/lib64` for ELF), and
anything explicitly added by `system.exec` (only under paths in
`_SYSTEM_EXEC_ROOTS`: `/usr`, `/bin`, `/sbin`, `/lib`, `/lib64`). Each path is
resolved to an existing directory or file; missing entries are skipped.

`execve` of anything not in this list returns `EACCES`. The filesystem is not
otherwise restricted by Landlock (the bind mounts are what matter).

### Order of operations

1. Outer launcher: read profile JSON, apply rlimits, `execve` bubblewrap (no Landlock).
2. bubblewrap builds namespaces + mount view (order: overlays first, specifics last).
3. bubblewrap runs inner applier: `[inner_python, "-I", INNER_SCRIPT, PROFILE_MOUNT]`, with both `inner.py` and `landlock.py` + `profile.json` mounted read-only at `/run/aurora/`.
4. Inner applier: opens profile, `landlock.apply_execute_allowlist(exec_allow)`, `os.execve(runtime[0], runtime, env)`. No unconfined fallback.
5. Skill runs, writes to `stdout` one JSON value, `stderr` diagnostics. Runner enforces stdin/stdout caps, wall timeout, process-group cleanup.

## Execution contract

- Stdin: exactly one JSON object (validated by executor).
- Stdout: exactly one JSON value, no extra bytes. Exit 0 + non-JSON → `SkillError("stdout was not JSON")`. Exit 0 + empty → `SkillError("no output on stdout")`.
- Stderr: diagnostics (copied into the error tail on failure).
- Exit codes: non-zero → failure, the exit code and stderr tail are surfaced.
- Timeouts: per-skill (record `timeout_seconds`), bounded reads, kill whole process group on timeout or output overflow.
- Go runtimes: `go_run` compiles to a temp cache (`/var/cache/aurora-skill`) added to EXECUTE allowlist; `RLIMIT_AS` is not enforced for go binaries (documented limitation).

## Decision lifetimes and invalidation

- `once` → consumed by `Dispatcher._authorize` via `permissions.consume_once` after the executor started; not reusable.
- `session` → in `PermissionManager._session` (single worker, in memory). Lost on restart.
- `persistent` → stored in `skill_permission_grants` (SQLite in tests, Postgres in prod). Survives restart.
- A decision is honoured only if `manifest_hash` equals `permissions_hash(current manifest)`. Re-registering with a different permission block makes the decision `stale` (visible, but not applied). Any existing persistent decision is not auto-revoked unless `DELETE /skills/{skill_id}/permissions` is called.

Decisions are keyed by `(owner_id, skill_id, permission)` and cannot be narrowed
below what the manifest declares: for `filesystem.*`, the granted `scope.paths`
must cover every declared path.

## Edge cases & invariants

- Registration rejects: overlapping `SKILL_EXEC_BASE` and a granted path, relative paths, `..` traversal, reserved `device.*`, unknown permissions, duplicate entries, a path scope without absolute paths.
- Process skills must declare a non-empty permissions block (or manifest explicitly required). HTTP skills may omit.
- `entrypoint` must be relative to `skill_dir`, must not escape via `..` or symlink, and must exist.
- `python_function` uses `file.py:function` and is run via an embedded `-c` shim (`PYRUNNER`) — no extra file mounted into the sandbox (audit surface is the shim string).
- `command_builder` is a test-only seam: when present it runs `profile.inner_argv` directly and **disables** the fail-closed sandbox mode check. It is never used in production and must remain explicit.
- The health endpoint reports `sandbox: {"mode","bwrap","userns","landlockAbi","required","detail"}`. In a misconfigured deployment a manager can see at a glance if the host actually enforces anything.
- This is operator-installed skills only. Device brokers, fs broker ops, network scopes, seccomp, cgroups pids, Redis/multi-worker, pause/resume, Windows/macOS, auto dependency install are all deferred to a later version.

## Testing posture

- **Hermetic unit tests.** No kernel, no Postgres (SQLite), no Qdrant, no network: cover permissions, manifest validation, profile shape, executor contract (including `command_builder`), dispatcher authorisation, HTTP endpoints. These are the default `test-py` run (and the Make `test` target).
- **Real OS isolation tests.** Marked `isolation`, opt-in via `AURORA_ISOLATION_TESTS=1` (and `make test-isolation`), run the actual sandbox. They prove Landlock denies ungranted execs, read/write grants are scoped, `/etc/shadow` isn't visible, network is unshared, and the happy path works. On hosts without prerequisites they `skip` — which is intended and not proof.
- **Live infrastructure tests.** Marked `integration`, opt-in, require Postgres/Qdrant/S3/etc. and skip if absent.

A deployment should treat a green hermetic suite as necessary but never
sufficient; the `isolation` job is required on a real-enough host.