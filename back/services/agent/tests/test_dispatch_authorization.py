"""Authorization at the one choke point: :meth:`Dispatcher.execute`.

The dispatcher is where a permission is checked, so these tests use a fake
executor whose only job is to record what it was handed. That keeps the focus on
the decision -- allowed, required, denied, unavailable -- and on the rule that a
one-shot grant is spent only after the run actually started.
"""

import pytest

from agent_service.executor import Dispatcher
from agent_service.permissions import (
    DECISION_DENIED,
    DECISION_GRANTED,
    DURATION_ONCE,
    DURATION_PERSISTENT,
    PERM_NETWORK,
    PERM_SYSTEM_EXEC,
    PermissionDenied,
    PermissionRequired,
)
from agent_service.executor.dispatch import SkillError
from agent_service.registry.store import SkillRecord


class FakeProcessExecutor:
    """A process executor that runs nothing and remembers its grants."""

    runtime_type = "python"
    requires_authorization = True

    def __init__(self):
        self.calls = []

    def run(self, record, arguments, grants=()):
        self.calls.append((arguments, grants))
        return {"ok": True}


def _record(manifest):
    return SkillRecord(
        skill_id="echo",
        name="Echo",
        description="d",
        purpose=None,
        runtime_type="python",
        executor_url=None,
        input_schema={},
        output_schema=None,
        entrypoint="main.py",
        permissions=manifest,
    )


def _manifest(required=(), optional=()):
    return {"required": list(required), "optional": list(optional)}


def _dispatcher(results, executor, permissions=None):
    return Dispatcher(
        {executor.runtime_type: executor},
        results,
        permissions=permissions,
    )


def test_a_process_executor_without_a_manager_fails_closed(results):
    executor = FakeProcessExecutor()
    dispatcher = _dispatcher(results, executor)

    with pytest.raises(SkillError, match="permission manager is not configured"):
        dispatcher.execute(
            _record(_manifest(required=[{"permission": PERM_SYSTEM_EXEC}])),
            {},
            "user-1",
        )
    assert executor.calls == []


def test_an_undecided_required_permission_stops_before_the_run(results, permissions):
    executor = FakeProcessExecutor()
    dispatcher = _dispatcher(results, executor, permissions)

    with pytest.raises(PermissionRequired) as caught:
        dispatcher.execute(
            _record(_manifest(required=[{"permission": PERM_SYSTEM_EXEC}])),
            {},
            "user-1",
        )

    assert caught.value.skill_id == "echo"
    assert caught.value.permissions[0]["permission"] == PERM_SYSTEM_EXEC
    assert caught.value.permissions[0]["required"] is True
    assert executor.calls == []


def test_a_denied_permission_is_refused(results, permissions):
    record = _record(_manifest(required=[{"permission": PERM_SYSTEM_EXEC}]))
    permissions.decide(
        record,
        "user-1",
        PERM_SYSTEM_EXEC,
        decision=DECISION_DENIED,
        duration=DURATION_PERSISTENT,
    )
    executor = FakeProcessExecutor()
    dispatcher = _dispatcher(results, executor, permissions)

    with pytest.raises(PermissionDenied) as caught:
        dispatcher.execute(record, {}, "user-1")

    assert caught.value.reason == "denied"
    assert executor.calls == []


def test_an_unavailable_required_permission_is_refused(results, permissions):
    """``network`` is declarable but has no broker in this version, so a
    required one must refuse rather than run unisolated."""
    record = _record(_manifest(required=[{"permission": PERM_NETWORK}]))
    executor = FakeProcessExecutor()
    dispatcher = _dispatcher(results, executor, permissions)

    with pytest.raises(PermissionDenied) as caught:
        dispatcher.execute(record, {}, "user-1")

    assert caught.value.reason == "unavailable"
    assert executor.calls == []


def test_a_granted_permission_reaches_the_executor_as_a_grant(results, permissions):
    record = _record(_manifest(required=[{"permission": PERM_SYSTEM_EXEC}]))
    permissions.decide(
        record,
        "user-1",
        PERM_SYSTEM_EXEC,
        decision=DECISION_GRANTED,
        duration=DURATION_PERSISTENT,
    )
    executor = FakeProcessExecutor()
    dispatcher = _dispatcher(results, executor, permissions)

    outcome = dispatcher.execute(record, {"a": 1}, "user-1")

    assert outcome.content == {"ok": True}
    assert outcome.notices == ()
    arguments, grants = executor.calls[0]
    assert arguments == {"a": 1}
    assert [(g.permission, g.required) for g in grants] == [(PERM_SYSTEM_EXEC, True)]


def test_an_ungranted_optional_permission_is_a_notice(results, permissions):
    record = _record(_manifest(optional=[{"permission": PERM_SYSTEM_EXEC}]))
    executor = FakeProcessExecutor()
    dispatcher = _dispatcher(results, executor, permissions)

    outcome = dispatcher.execute(record, {}, "user-1")

    assert len(executor.calls) == 1
    assert outcome.notices and PERM_SYSTEM_EXEC in outcome.notices[0]
    assert executor.calls[0][1] == ()


def test_a_once_grant_is_spent_after_the_run(results, permissions):
    record = _record(_manifest(required=[{"permission": PERM_SYSTEM_EXEC}]))
    permissions.decide(
        record,
        "user-1",
        PERM_SYSTEM_EXEC,
        decision=DECISION_GRANTED,
        duration=DURATION_ONCE,
    )
    executor = FakeProcessExecutor()
    dispatcher = _dispatcher(results, executor, permissions)

    dispatcher.execute(record, {}, "user-1")

    with pytest.raises(PermissionRequired):
        dispatcher.execute(record, {}, "user-1")
    assert len(executor.calls) == 1


def test_a_failed_run_does_not_spend_a_once_grant(results, permissions, monkeypatch):
    """The grant is consumed only after the executor is entered, so a skill that
    blows up does not silently eat the user's one approval."""
    record = _record(_manifest(required=[{"permission": PERM_SYSTEM_EXEC}]))
    permissions.decide(
        record,
        "user-1",
        PERM_SYSTEM_EXEC,
        decision=DECISION_GRANTED,
        duration=DURATION_ONCE,
    )

    class Exploding(FakeProcessExecutor):
        def run(self, record, arguments, grants=()):
            raise SkillError("boom")

    executor = Exploding()
    dispatcher = _dispatcher(results, executor, permissions)

    with pytest.raises(SkillError):
        dispatcher.execute(record, {}, "user-1")

    # Still decided, so the next attempt runs without asking again.
    from agent_service.permissions import Allowed

    assert isinstance(permissions.authorize(record, "user-1"), Allowed)
