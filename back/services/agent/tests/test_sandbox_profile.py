"""The sandbox profile is a pure data structure, so its *shape* is testable.

These assert what the profile asks the kernel for -- no home directory in the
mount list, no service credential in the environment, network always unshared,
a read grant appearing as a read-only bind and a write grant as a writable one.
They do not prove the kernel obeys; the isolation tests do that. Keeping the two
apart is deliberate: a shape test that silently degrades to "skip" would look
like proof and be none.
"""

import os

from agent_service.permissions import (
    PERM_FS_READ,
    PERM_FS_WRITE,
    PERM_SYSTEM_EXEC,
    Grant,
)
from agent_service.sandbox.profile import (
    BASE_ENV,
    ExecLimits,
    build_profile,
)


def _profile(tmp_path, *, grants=(), runtime_type="python", limits=None, inner_argv=None):
    skill_dir = tmp_path / "skills" / "s"
    skill_dir.mkdir(parents=True, exist_ok=True)
    run_dir = tmp_path / "runs" / "r"
    run_dir.mkdir(parents=True, exist_ok=True)
    return build_profile(
        skill_id="s",
        skill_dir=str(skill_dir),
        runtime_type=runtime_type,
        inner_argv=inner_argv or ["/usr/bin/python3", "-I", "main.py"],
        run_dir=str(run_dir),
        grants=grants,
        exec_allow_extra=["/usr/bin/python3"],
        timeout_seconds=5,
        limits=limits or ExecLimits(),
        bwrap_bin="/usr/bin/bwrap",
        inner_python="/usr/bin/python3",
    )


def test_the_network_is_always_unshared(tmp_path):
    profile = _profile(tmp_path)

    assert "--unshare-net" in profile.argv
    assert "--unshare-user" in profile.argv


def test_no_home_directory_is_ever_mounted(tmp_path):
    profile = _profile(tmp_path)

    # The only host paths under a home directory that may appear are the two
    # trusted applier files, and they are mounted read-only at /run/aurora.
    for part in profile.argv:
        if part.startswith("/home") or part.startswith("/root"):
            assert os.path.basename(part) in {"inner.py", "landlock.py"}
    assert "/home" not in profile.argv
    assert "/root" not in profile.argv
    # Likewise the environment carries no home directory but the scratch mount.
    assert profile.env["HOME"] == "/tmp"


def test_the_environment_is_an_allowlist_not_an_inheritance(tmp_path):
    profile = _profile(tmp_path)

    assert set(profile.env) == set(BASE_ENV) | {"GOCACHE", "GOMODCACHE", "GOTMPDIR"}
    for secret in ("AGENT_DB_URL", "AWS_SECRET_ACCESS_KEY", "REDIS_URL", "S3_SECRET_KEY"):
        assert secret not in profile.env


def test_bwrap_is_told_the_same_environment(tmp_path):
    profile = _profile(tmp_path)

    for key, value in profile.env.items():
        index = profile.argv.index(key)
        assert profile.argv[index - 1] == "--setenv"
        assert profile.argv[index + 1] == value


def test_the_runtime_is_executed_by_the_inner_landlock_applier(tmp_path):
    """Landlock cannot be applied before bwrap, so the bwrap command is the
    applier, which then execs the runtime."""
    profile = _profile(tmp_path, inner_argv=["/usr/bin/python3", "-I", "main.py"])

    assert profile.argv[-4:] == [
        "/usr/bin/python3",
        "-I",
        "/run/aurora/inner.py",
        "/run/aurora/profile.json",
    ]
    # The runtime the applier will exec is preserved separately.
    assert profile.inner_argv == ["/usr/bin/python3", "-I", "main.py"]


def test_a_read_grant_becomes_a_read_only_bind(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    profile = _profile(
        tmp_path, grants=(Grant(PERM_FS_READ, {"paths": [str(data)]}, True, "once"),)
    )

    assert ["--ro-bind", str(data), str(data)] == _slice(profile.argv, str(data))


def test_a_write_grant_becomes_a_writable_bind(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    profile = _profile(
        tmp_path, grants=(Grant(PERM_FS_WRITE, {"paths": [str(data)]}, True, "once"),)
    )

    assert ["--bind", str(data), str(data)] == _slice(profile.argv, str(data))


def test_without_system_exec_the_system_is_not_executable(tmp_path):
    profile = _profile(tmp_path)

    assert "/usr" not in profile.exec_allow
    assert "/bin/sh" not in profile.exec_allow
    # The interpreter is still executable; only the runtime may run.
    assert "/usr/bin/python3" in profile.exec_allow


def test_system_exec_widens_only_the_execute_allowlist(tmp_path):
    profile = _profile(
        tmp_path, grants=(Grant(PERM_SYSTEM_EXEC, {}, True, "once"),)
    )

    assert "/usr" in profile.exec_allow
    # It does not hand over a writable mount or a second namespace.
    assert "--unshare-net" in profile.argv


def test_go_run_gets_no_address_space_limit_but_python_does(tmp_path):
    python = _profile(tmp_path)
    go = _profile(tmp_path, runtime_type="go_run", inner_argv=["/usr/bin/go", "run", "."])

    assert "AS" in python.rlimits
    assert "AS" not in go.rlimits


def test_there_is_no_process_count_limit(tmp_path):
    """RLIMIT_NPROC is per real user, not per sandbox: a low value breaks fork
    on a busy host and a high one lets a skill exhaust the operator's budget."""
    profile = _profile(tmp_path)

    assert "NPROC" not in profile.rlimits


def test_scratch_and_cache_are_mounted_writable(tmp_path):
    profile = _profile(tmp_path)

    assert ["--bind", str(profile.scratch), "/tmp"] == _slice(profile.argv, "/tmp")
    assert ["--bind", str(profile.cache), "/var/cache/aurora-skill"] == _slice(
        profile.argv, "/var/cache/aurora-skill"
    )


def _slice(argv: list[str], marker: str) -> list[str]:
    """The argv entries for the bind whose *destination* is ``marker``.

    A path can appear twice (source and destination) and a PATH-like value can
    appear in ``--setenv`` too, so the destination is identified by the bind
    flag two entries back rather than by the first occurrence.
    """
    flags = {"--bind", "--ro-bind", "--ro-bind-try"}
    for index in range(2, len(argv)):
        if argv[index] == marker and argv[index - 2] in flags:
            return argv[index - 2 : index + 1]
    raise AssertionError(f"no bind to {marker} in {argv}")
