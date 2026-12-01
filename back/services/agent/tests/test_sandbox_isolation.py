"""Real operating-system isolation: the tests that prove the kernel obeys.

These launch the actual sandbox -- bubblewrap, namespaces, Landlock -- and assert
that a skill which tries to read ``/etc/shadow``, exec ``/bin/sh`` or open a
socket is stopped. They are deliberately separate from the hermetic unit tests
and are opt-in, because a skipped test proves nothing: the CI that does not run
them must not claim they passed.

Enable with ``AURORA_ISOLATION_TESTS=1``. They also skip themselves when the host
cannot enforce a sandbox (no bwrap, no unprivileged user namespaces, no
Landlock), so a developer laptop without them still sees a clear skip rather than
a failure.
"""

import os

import pytest

from agent_service.executor.process import ProcessExecutor
from agent_service.permissions import (
    PERM_FS_READ,
    PERM_FS_WRITE,
    PERM_SYSTEM_EXEC,
    Grant,
    empty_manifest,
)
from agent_service.registry.store import SkillRecord
from agent_service.sandbox import ExecLimits, SandboxRunner, run_probe

if os.environ.get("AURORA_ISOLATION_TESTS") != "1":
    pytest.skip(
        "set AURORA_ISOLATION_TESTS=1 to run the real sandbox tests",
        allow_module_level=True,
    )

pytestmark = pytest.mark.isolation

#: A Python that exists inside the sandbox mount view. The venv interpreter is
#: not mounted; the system one is, and ``inner_python`` is mounted separately.
PYTHON = "/usr/bin/python3"


@pytest.fixture
def probe():
    probe = run_probe(required=True)
    if probe.mode != "enforce":
        pytest.skip(f"sandbox not enforceable on this host: {probe.detail}")
    return probe


@pytest.fixture
def executor(probe, tmp_path):
    runner = SandboxRunner(probe)
    return ProcessExecutor(
        runner,
        base_dir=str(tmp_path),
        python_bin=PYTHON,
        go_bin="/usr/bin/go",
        default_timeout=15,
        limits=ExecLimits(),
    )


def _record(manifest=None, entrypoint="main.py"):
    return SkillRecord(
        skill_id="echo",
        name="Echo",
        description="d",
        purpose=None,
        runtime_type="python",
        executor_url=None,
        input_schema={},
        output_schema=None,
        entrypoint=entrypoint,
        permissions=manifest or empty_manifest(),
    )


def _run(executor, tmp_path, source, *, grants=(), manifest=None, payload=None):
    skill_dir = tmp_path / "echo"
    skill_dir.mkdir(parents=True, exist_ok=True)
    (skill_dir / "main.py").write_text(source)
    return executor.run(_record(manifest), payload or {}, grants=grants)


def test_a_python_skill_runs_and_returns_json(executor, tmp_path):
    result = _run(
        executor,
        tmp_path,
        "import json, sys\n"
        "data = json.load(sys.stdin)\n"
        "json.dump({'cwd': __import__('os').getcwd(), 'got': data['n']}, sys.stdout)\n",
        payload={"n": 7},
    )

    assert result["got"] == 7
    assert result["cwd"] == str(tmp_path / "echo")


def test_an_ungranted_host_file_is_not_visible(executor, tmp_path):
    result = _run(
        executor,
        tmp_path,
        "import json, sys\n"
        "try:\n"
        "    open('/etc/shadow').read()\n"
        "    out = 'read'\n"
        "except OSError as exc:\n"
        "    out = type(exc).__name__\n"
        "json.dump({'shadow': out}, sys.stdout)\n",
    )

    assert result["shadow"] in {"FileNotFoundError", "PermissionError"}


def test_exec_is_denied_without_the_system_exec_permission(executor, tmp_path):
    result = _run(
        executor,
        tmp_path,
        "import json, subprocess, sys\n"
        "try:\n"
        "    subprocess.run(['/bin/sh', '-c', 'echo hi'], capture_output=True)\n"
        "    out = 'ran'\n"
        "except OSError as exc:\n"
        "    out = 'denied' if exc.errno == 13 else type(exc).__name__\n"
        "json.dump({'exec': out}, sys.stdout)\n",
    )

    assert result["exec"] == "denied"


def test_the_system_exec_permission_permits_exec(executor, tmp_path):
    result = _run(
        executor,
        tmp_path,
        "import json, subprocess, sys\n"
        "proc = subprocess.run(['/bin/sh', '-c', 'echo EXEC_OK'], capture_output=True, text=True)\n"
        "json.dump({'exec': proc.stdout.strip()}, sys.stdout)\n",
        manifest={"required": [{"permission": PERM_SYSTEM_EXEC}]},
        grants=(Grant(PERM_SYSTEM_EXEC, {}, True, "once"),),
    )

    assert result["exec"] == "EXEC_OK"


def test_a_read_grant_exposes_exactly_that_directory(executor, tmp_path):
    data = tmp_path / "shared"
    data.mkdir()
    (data / "secret.txt").write_text("the-secret")

    result = _run(
        executor,
        tmp_path,
        "import json, sys\n"
        f"json.dump({{'read': open({str(data / 'secret.txt')!r}).read()}}, sys.stdout)\n",
        manifest={"required": [{"permission": PERM_FS_READ, "scope": {"paths": [str(data)]}}]},
        grants=(Grant(PERM_FS_READ, {"paths": [str(data)]}, True, "once"),),
    )

    assert result["read"] == "the-secret"


def test_a_write_grant_persists_to_the_host(executor, tmp_path):
    data = tmp_path / "outbox"
    data.mkdir()
    target = data / "written.txt"

    result = _run(
        executor,
        tmp_path,
        "import json, sys\n"
        f"open({str(target)!r}, 'w').write('from-the-sandbox')\n"
        "json.dump({'wrote': True}, sys.stdout)\n",
        manifest={"required": [{"permission": PERM_FS_WRITE, "scope": {"paths": [str(data)]}}]},
        grants=(Grant(PERM_FS_WRITE, {"paths": [str(data)]}, True, "once"),),
    )

    assert result["wrote"] is True
    assert target.read_text() == "from-the-sandbox"


def test_an_ungranted_directory_cannot_be_written(executor, tmp_path):
    data = tmp_path / "outbox"
    data.mkdir()
    target = data / "written.txt"

    result = _run(
        executor,
        tmp_path,
        "import json, sys\n"
        "try:\n"
        f"    open({str(target)!r}, 'w').write('x')\n"
        "    out = 'wrote'\n"
        "except OSError as exc:\n"
        "    out = type(exc).__name__\n"
        "json.dump({'write': out}, sys.stdout)\n",
    )

    assert result["write"] in {"FileNotFoundError", "PermissionError"}
    assert not target.exists()


def test_there_is_no_network_route(executor, tmp_path):
    result = _run(
        executor,
        tmp_path,
        "import json, socket, sys\n"
        "sock = socket.socket()\n"
        "sock.settimeout(2)\n"
        "try:\n"
        "    sock.connect(('1.1.1.1', 53))\n"
        "    out = 'connected'\n"
        "except OSError as exc:\n"
        "    out = 'blocked'\n"
        "json.dump({'net': out}, sys.stdout)\n",
    )

    assert result["net"] == "blocked"
