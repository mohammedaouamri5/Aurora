"""The process executor's contract, without a kernel that can enforce it.

The ``command_builder`` seam in :class:`SandboxRunner` replaces the bwrap launch
with a direct exec of the runtime argv. That is enough to test the part of the
executor that is protocol -- stdin is one JSON object, stdout is one JSON value,
a zero exit with non-JSON is a hard error -- while the isolation tests cover the
part that is the kernel. Injecting the seam also disables the fail-closed mode
check, so these tests never depend on the host's sandbox support.
"""

import sys

import pytest

from agent_service.executor.dispatch import SkillError
from agent_service.executor.process import ProcessExecutor, validate_entrypoint
from agent_service.permissions import empty_manifest
from agent_service.registry.store import SkillRecord
from agent_service.sandbox import ExecLimits, SandboxProbe, SandboxRunner


def _runner(limits=None):
    probe = SandboxProbe(bwrap=True, userns=True, landlock_abi=5, required=True)
    return SandboxRunner(
        probe,
        limits=limits or ExecLimits(),
        # Run the runtime directly: no bwrap, no Landlock, no namespaces.
        command_builder=lambda profile: (
            profile.inner_argv,
            profile.env,
            profile.cwd,
        ),
    )


def _executor(base, *, limits=None, python_bin=None):
    return ProcessExecutor(
        _runner(limits),
        base_dir=str(base),
        python_bin=python_bin or sys.executable,
        go_bin="/nonexistent/go",
        default_timeout=10,
        limits=limits or ExecLimits(),
    )


def _record(entrypoint="main.py", runtime_type="python", timeout=None):
    return SkillRecord(
        skill_id="echo",
        name="Echo",
        description="d",
        purpose=None,
        runtime_type=runtime_type,
        executor_url=None,
        input_schema={},
        output_schema=None,
        entrypoint=entrypoint,
        timeout_seconds=timeout,
        permissions=empty_manifest(),
    )


def _write_skill(base, source="main.py", text=""):
    skill_dir = base / "echo"
    skill_dir.mkdir(parents=True, exist_ok=True)
    (skill_dir / source).write_text(text)
    return skill_dir


def test_a_python_skill_reads_one_json_object_and_writes_one(tmp_path):
    _write_skill(
        tmp_path,
        text=(
            "import json, sys\n"
            "data = json.load(sys.stdin)\n"
            "json.dump({'doubled': data['value'] * 2}, sys.stdout)\n"
        ),
    )

    result = _executor(tmp_path).run(_record(), {"value": 21})

    assert result == {"doubled": 42}


def test_stdout_that_is_not_json_is_a_hard_error(tmp_path):
    """A stray print must not become a successful text result: it would make
    every skill's real output ambiguous."""
    _write_skill(tmp_path, text="print('hello, not json')\n")

    with pytest.raises(SkillError, match="stdout was not JSON"):
        _executor(tmp_path).run(_record(), {})


def test_a_nonzero_exit_is_a_failure_with_the_stderr_tail(tmp_path):
    _write_skill(tmp_path, text="import sys; sys.stderr.write('boom'); raise SystemExit(3)\n")

    with pytest.raises(SkillError, match="exited with 3"):
        _executor(tmp_path).run(_record(), {})


def test_empty_stdout_with_a_zero_exit_is_a_failure(tmp_path):
    _write_skill(tmp_path, text="pass\n")

    with pytest.raises(SkillError, match="no output on stdout"):
        _executor(tmp_path).run(_record(), {})


def test_a_python_function_entrypoint_is_wrapped(tmp_path):
    _write_skill(
        tmp_path,
        text="def handle(payload):\n    return {'seen': payload['n'] + 1}\n",
    )

    result = _executor(tmp_path).run(
        _record(entrypoint="main.py:handle", runtime_type="python_function"),
        {"n": 41},
    )

    assert result == {"seen": 42}


def test_a_timeout_is_reported_as_a_timeout(tmp_path):
    _write_skill(tmp_path, text="import time; time.sleep(30)\n")

    with pytest.raises(SkillError, match="timed out"):
        _executor(tmp_path).run(_record(timeout=1), {})


def test_output_past_the_cap_is_killed_and_reported(tmp_path):
    _write_skill(tmp_path, text="import sys; sys.stdout.write('x' * 100000)\n")
    limits = ExecLimits(stdout_bytes=100)

    with pytest.raises(SkillError, match="output limit exceeded"):
        _executor(tmp_path, limits=limits).run(_record(), {})


def test_a_missing_skill_directory_is_a_clear_error(tmp_path):
    with pytest.raises(SkillError, match="skill directory"):
        _executor(tmp_path).run(_record(), {})


def test_an_entrypoint_that_escapes_the_skill_directory_is_refused(tmp_path):
    _write_skill(tmp_path, text="print(1)")
    skill_dir = tmp_path / "echo"
    outside = tmp_path / "outside.py"
    outside.write_text("print(1)")
    # A symlink that looks contained but resolves out of the tree.
    (skill_dir / "link.py").symlink_to(outside)

    with pytest.raises(ValueError, match="escapes"):
        validate_entrypoint("link.py", str(skill_dir), runtime_type="python")


def test_an_entrypoint_with_a_traversal_segment_is_refused(tmp_path):
    _write_skill(tmp_path, text="print(1)")

    with pytest.raises(ValueError, match=r"\.\."):
        validate_entrypoint("../outside.py", str(tmp_path / "echo"), runtime_type="python")


def test_an_absolute_entrypoint_is_refused(tmp_path):
    _write_skill(tmp_path, text="print(1)")

    with pytest.raises(ValueError, match="relative"):
        validate_entrypoint("/etc/passwd", str(tmp_path / "echo"), runtime_type="python")


def test_a_python_function_entrypoint_needs_a_function_name(tmp_path):
    _write_skill(tmp_path, text="def handle(p): return p\n")

    with pytest.raises(ValueError, match="function"):
        validate_entrypoint("main.py", str(tmp_path / "echo"), runtime_type="python_function")
