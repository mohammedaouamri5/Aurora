"""The permission HTTP surface, and the process-registration rules.

A container with a real (in-memory) permission manager is wired in, so these
exercise the endpoints end to end: declare, decide, revoke, and the statuses the
UI renders. The skills here are registered as ``http`` because the endpoints do
not care how a skill runs; the *process* registration rules are checked
separately, and a successful one is registered against a temporary skill tree.
"""

import dataclasses
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from agent_service import container as container_module
from agent_service import db, main
from agent_service import permissions as permissions_module
from agent_service.config import settings
from agent_service.db import Base
from agent_service.executor import Dispatcher, HttpExecutor
from agent_service.permissions import PERM_NETWORK, PERM_SYSTEM_EXEC
from conftest import executor_url


@pytest.fixture
def client(registry, results, permissions, monkeypatch, host):
    monkeypatch.setattr(main, "init_db", lambda: None)
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    monkeypatch.setattr(
        db,
        "SessionLocal",
        sessionmaker(bind=engine, autoflush=False, autocommit=False),
    )
    dispatcher = Dispatcher(
        executors={"http": HttpExecutor(client_factory=host.client)},
        results=results,
        permissions=permissions,
    )
    container_module.set_container(
        container_module.Container(
            registry=registry,
            results=results,
            dispatcher=dispatcher,
            index=None,
            permissions=permissions,
        )
    )
    with TestClient(main.app) as test_client:
        yield test_client
    container_module.set_container(None)


def auth(user=None):
    return {"X-Aurora-User-Id": user or str(uuid.uuid4())}


def _register(client, skill_id, permissions=None, **extra):
    body = {
        "skill_id": skill_id,
        "name": skill_id,
        "description": "d",
        "executor_url": executor_url(skill_id),
        **extra,
    }
    if permissions is not None:
        body["permissions"] = permissions
    return client.post("/skills", headers=auth(), json=body)


# ---- reading decisions -----------------------------------------------------


def test_a_skill_with_no_permissions_declares_nothing(client):
    _register(client, "plain")

    body = client.get("/skills/plain/permissions", headers=auth()).json()

    assert body["permissions"] == []


def test_an_undeclared_decision_reads_as_ask_then_granted(client):
    _register(
        client,
        "execer",
        permissions={"required": [{"permission": PERM_SYSTEM_EXEC}]},
    )
    user = str(uuid.uuid4())

    before = client.get("/skills/execer/permissions", headers=auth(user)).json()
    assert len(before["permissions"]) == 1
    assert before["permissions"][0]["status"] == "ask"
    assert before["permissions"][0]["required"] is True
    assert before["permissions"][0]["supported"] is True

    decided = client.post(
        "/skills/execer/permissions/decide",
        headers=auth(user),
        json={
            "permission": PERM_SYSTEM_EXEC,
            "decision": "granted",
            "duration": "persistent",
        },
    )
    assert decided.status_code == 200
    assert decided.json()["decision"] == "granted"

    after = client.get("/skills/execer/permissions", headers=auth(user)).json()
    assert after["permissions"][0]["status"] == "granted"
    assert after["permissions"][0]["duration"] == "persistent"


def test_decisions_are_per_user(client):
    _register(
        client,
        "execer",
        permissions={"required": [{"permission": PERM_SYSTEM_EXEC}]},
    )
    alice, bob = str(uuid.uuid4()), str(uuid.uuid4())
    client.post(
        "/skills/execer/permissions/decide",
        headers=auth(alice),
        json={
            "permission": PERM_SYSTEM_EXEC,
            "decision": "granted",
            "duration": "persistent",
        },
    )

    assert (
        client.get("/skills/execer/permissions", headers=auth(alice)).json()[
            "permissions"
        ][0]["status"]
        == "granted"
    )
    assert (
        client.get("/skills/execer/permissions", headers=auth(bob)).json()[
            "permissions"
        ][0]["status"]
        == "ask"
    )


def test_network_is_listed_as_unsupported(client):
    _register(
        client,
        "netty",
        permissions={"required": [{"permission": PERM_NETWORK}]},
    )

    entry = client.get("/skills/netty/permissions", headers=auth()).json()[
        "permissions"
    ][0]

    assert entry["status"] == "unavailable"
    assert entry["supported"] is False


def test_revoke_clears_the_decision(client):
    _register(
        client,
        "execer",
        permissions={"required": [{"permission": PERM_SYSTEM_EXEC}]},
    )
    user = str(uuid.uuid4())
    client.post(
        "/skills/execer/permissions/decide",
        headers=auth(user),
        json={
            "permission": PERM_SYSTEM_EXEC,
            "decision": "granted",
            "duration": "persistent",
        },
    )

    removed = client.delete("/skills/execer/permissions", headers=auth(user)).json()

    assert removed == {"revoked": 1, "skill_id": "execer"}
    assert (
        client.get("/skills/execer/permissions", headers=auth(user)).json()[
            "permissions"
        ][0]["status"]
        == "ask"
    )


def test_deciding_an_undeclared_permission_is_rejected(client):
    _register(client, "plain")

    response = client.post(
        "/skills/plain/permissions/decide",
        headers=auth(),
        json={
            "permission": PERM_SYSTEM_EXEC,
            "decision": "granted",
            "duration": "persistent",
        },
    )

    assert response.status_code == 400


def test_permission_endpoints_require_identity(client):
    _register(client, "plain")

    assert client.get("/skills/plain/permissions").status_code == 401
    assert client.delete("/skills/plain/permissions").status_code == 401


def test_permissions_for_an_unknown_skill_are_404(client):
    assert client.get("/skills/nope/permissions", headers=auth()).status_code == 404
    assert client.delete("/skills/nope/permissions", headers=auth()).status_code == 404


# ---- process registration rules --------------------------------------------


def test_a_process_skill_needs_an_entrypoint(client):
    response = client.post(
        "/skills",
        headers=auth(),
        json={
            "skill_id": "p",
            "description": "d",
            "runtime_type": "python",
            "permissions": {"required": []},
        },
    )

    assert response.status_code == 400
    assert "entrypoint" in response.json()["detail"]


def test_a_process_skill_needs_a_permissions_block(client):
    response = client.post(
        "/skills",
        headers=auth(),
        json={
            "skill_id": "p",
            "description": "d",
            "runtime_type": "python",
            "entrypoint": "main.py",
        },
    )

    assert response.status_code == 400
    assert "permissions" in response.json()["detail"]


def test_an_http_skill_may_not_carry_an_entrypoint(client):
    response = client.post(
        "/skills",
        headers=auth(),
        json={
            "skill_id": "h",
            "description": "d",
            "executor_url": executor_url("h"),
            "entrypoint": "main.py",
        },
    )

    assert response.status_code == 400
    assert "entrypoint" in response.json()["detail"]


def test_a_process_skill_may_not_carry_an_executor_url(client):
    response = client.post(
        "/skills",
        headers=auth(),
        json={
            "skill_id": "p",
            "description": "d",
            "runtime_type": "python",
            "executor_url": executor_url("p"),
            "entrypoint": "main.py",
            "permissions": {"required": []},
        },
    )

    assert response.status_code == 400
    assert "executor_url" in response.json()["detail"]


def test_a_process_skill_is_registered_against_its_own_tree(
    client, tmp_path, monkeypatch
):
    exec_base = tmp_path / "skills"
    (exec_base / "greet").mkdir(parents=True)
    (exec_base / "greet" / "main.py").write_text("def handle(p): return p\n")
    patched = dataclasses.replace(settings, skill_exec_base=str(exec_base))
    monkeypatch.setattr(main, "settings", patched)
    monkeypatch.setattr(permissions_module, "settings", patched)

    response = client.post(
        "/skills",
        headers=auth(),
        json={
            "skill_id": "greet",
            "description": "Greets.",
            "runtime_type": "python",
            "entrypoint": "main.py",
            "permissions": {"required": []},
        },
    )

    assert response.status_code == 200
    detail = response.json()
    assert detail["runtime_type"] == "python"
    assert detail["entrypoint"] == "main.py"
    assert detail["permissions"] == {"required": [], "optional": []}
