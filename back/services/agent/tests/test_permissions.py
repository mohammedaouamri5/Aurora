"""The permission vocabulary, manifest validation and the decision manager.

Everything here is hermetic: validation touches real temporary directories (a
scope path has to exist before it can be granted), but no process is ever
launched. The isolation tests are what prove the grants mean something to the
kernel.
"""

import pytest

from agent_service.permissions import (
    Allowed,
    DECISION_DENIED,
    DECISION_GRANTED,
    DURATION_ONCE,
    DURATION_PERSISTENT,
    DURATION_SESSION,
    GrantStore,
    NeedDecision,
    PERM_FS_READ,
    PERM_NETWORK,
    PERM_SYSTEM_EXEC,
    PermissionManifestError,
    PermissionManager,
    Refused,
    empty_manifest,
    find_entry,
    permissions_hash,
    validate_permissions,
)
from agent_service.registry.store import SkillRecord


def _record(manifest=None, skill_id="echo"):
    return SkillRecord(
        skill_id=skill_id,
        name="Echo",
        description="Echoes its input.",
        purpose=None,
        runtime_type="python",
        executor_url=None,
        input_schema={},
        output_schema=None,
        entrypoint="main.py",
        permissions=manifest if manifest is not None else empty_manifest(),
    )


def _manifest(required=(), optional=()):
    return {"required": list(required), "optional": list(optional)}


# ---- vocabulary and validation --------------------------------------------


def test_an_empty_block_is_the_deny_all_starting_point():
    assert validate_permissions(None) == {"required": [], "optional": []}
    assert validate_permissions({"required": [], "optional": []}) == {
        "required": [],
        "optional": [],
    }


def test_a_process_skill_must_declare_a_block():
    """Silence must not be able to mean "no restrictions"."""
    with pytest.raises(PermissionManifestError, match="permissions"):
        validate_permissions(None, require=True)


def test_reserved_device_permissions_are_rejected_forever():
    for name in ("device.microphone", "device.camera", "device.location"):
        with pytest.raises(PermissionManifestError, match="reserved"):
            validate_permissions({"required": [{"permission": name}]})


def test_unknown_permissions_are_rejected():
    with pytest.raises(PermissionManifestError, match="unknown permission"):
        validate_permissions({"required": [{"permission": "teleport"}]})


def test_network_is_declarable_but_has_no_scope():
    canonical = validate_permissions({"required": [{"permission": PERM_NETWORK}]})
    assert canonical["required"] == [{"permission": PERM_NETWORK}]

    with pytest.raises(PermissionManifestError, match="does not take a scope"):
        validate_permissions(
            {"required": [{"permission": PERM_NETWORK, "scope": {"paths": ["/x"]}}]}
        )


def test_system_exec_takes_no_scope():
    with pytest.raises(PermissionManifestError, match="does not take a scope"):
        validate_permissions(
            {
                "required": [
                    {
                        "permission": PERM_SYSTEM_EXEC,
                        "scope": {"paths": ["/usr/bin"]},
                    }
                ]
            }
        )


def test_a_permission_cannot_be_declared_twice():
    with pytest.raises(PermissionManifestError, match="more than once"):
        validate_permissions(
            {
                "required": [{"permission": PERM_SYSTEM_EXEC}],
                "optional": [{"permission": PERM_SYSTEM_EXEC}],
            }
        )


def test_unknown_top_level_keys_are_rejected():
    with pytest.raises(PermissionManifestError, match="unknown permissions key"):
        validate_permissions({"required": [], "extras": []})


def test_a_path_scope_must_be_absolute_and_exist(tmp_path):
    with pytest.raises(PermissionManifestError, match="not absolute"):
        validate_permissions(
            {"required": [{"permission": PERM_FS_READ, "scope": {"paths": ["rel"]}}]}
        )
    with pytest.raises(PermissionManifestError, match="does not exist"):
        validate_permissions(
            {
                "required": [
                    {
                        "permission": PERM_FS_READ,
                        "scope": {"paths": [str(tmp_path / "nope")]},
                    }
                ]
            }
        )


def test_traversal_in_a_scope_path_is_rejected(tmp_path):
    with pytest.raises(PermissionManifestError, match="traversal"):
        validate_permissions(
            {
                "required": [
                    {"permission": PERM_FS_READ, "scope": {"paths": ["/tmp/../etc"]}}
                ]
            }
        )


def test_a_scope_may_not_overlap_the_skill_exec_tree(tmp_path):
    exec_base = tmp_path / "skills"
    exec_base.mkdir()
    with pytest.raises(PermissionManifestError, match="skill execution tree"):
        validate_permissions(
            {
                "required": [
                    {"permission": PERM_FS_READ, "scope": {"paths": [str(exec_base)]}}
                ]
            },
            exec_base=exec_base,
        )


def test_valid_paths_are_canonicalised_and_deduplicated(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    canonical = validate_permissions(
        {
            "required": [
                {
                    "permission": PERM_FS_READ,
                    # The trailing slash normalises to the same path.
                    "scope": {"paths": [str(data), str(data) + "/"]},
                }
            ]
        },
        exec_base=tmp_path / "skills",
    )
    assert canonical["required"] == [
        {"permission": PERM_FS_READ, "scope": {"paths": [str(data)]}}
    ]


def test_too_many_entries_in_one_list_is_rejected():
    entries = [{"permission": PERM_SYSTEM_EXEC} for _ in range(17)]
    with pytest.raises(PermissionManifestError, match="more than"):
        validate_permissions({"required": entries})


def test_the_hash_is_stable_and_changes_with_the_block():
    a = _manifest([{"permission": PERM_SYSTEM_EXEC}])
    assert permissions_hash(a) == permissions_hash(dict(a))
    assert permissions_hash(a) != permissions_hash(_manifest())


def test_find_entry_reports_required_ness():
    entry, required = find_entry(
        _manifest(required=[{"permission": PERM_SYSTEM_EXEC}]), PERM_SYSTEM_EXEC
    )
    assert required is True
    assert entry["permission"] == PERM_SYSTEM_EXEC
    assert find_entry(empty_manifest(), PERM_SYSTEM_EXEC) is None


# ---- authorization ---------------------------------------------------------


def test_an_undeclared_skill_needs_nothing(permissions):
    decision = permissions.authorize(_record(), "user-1")
    assert isinstance(decision, Allowed)
    assert decision.grants == ()
    assert decision.notices == ()


def test_a_required_permission_without_a_decision_asks(permissions):
    record = _record(_manifest(required=[{"permission": PERM_SYSTEM_EXEC}]))

    decision = permissions.authorize(record, "user-1")

    assert isinstance(decision, NeedDecision)
    assert decision.permissions[0]["permission"] == PERM_SYSTEM_EXEC
    assert decision.permissions[0]["required"] is True


def test_a_granted_required_permission_becomes_a_grant(permissions):
    record = _record(_manifest(required=[{"permission": PERM_SYSTEM_EXEC}]))
    permissions.decide(
        record,
        "user-1",
        PERM_SYSTEM_EXEC,
        decision=DECISION_GRANTED,
        duration=DURATION_PERSISTENT,
    )

    decision = permissions.authorize(record, "user-1")

    assert isinstance(decision, Allowed)
    assert len(decision.grants) == 1
    assert decision.grants[0].permission == PERM_SYSTEM_EXEC
    assert decision.grants[0].required is True


def test_a_denied_required_permission_refuses(permissions):
    record = _record(_manifest(required=[{"permission": PERM_SYSTEM_EXEC}]))
    permissions.decide(
        record,
        "user-1",
        PERM_SYSTEM_EXEC,
        decision=DECISION_DENIED,
        duration=DURATION_PERSISTENT,
    )

    decision = permissions.authorize(record, "user-1")

    assert isinstance(decision, Refused)
    assert decision.reason == "denied"


def test_a_required_network_permission_is_refused_as_unavailable(permissions):
    """Declarable so manifests stay forward-compatible, but there is no broker
    yet, so a required one must refuse rather than run without it."""
    record = _record(_manifest(required=[{"permission": PERM_NETWORK}]))

    decision = permissions.authorize(record, "user-1")

    assert isinstance(decision, Refused)
    assert decision.reason == "unavailable"


def test_an_ungranted_optional_permission_is_a_notice_not_a_failure(permissions):
    record = _record(_manifest(optional=[{"permission": PERM_SYSTEM_EXEC}]))

    decision = permissions.authorize(record, "user-1")

    assert isinstance(decision, Allowed)
    assert decision.grants == ()
    assert any(PERM_SYSTEM_EXEC in note for note in decision.notices)


def test_a_granted_optional_permission_is_a_soft_grant(permissions):
    record = _record(_manifest(optional=[{"permission": PERM_SYSTEM_EXEC}]))
    permissions.decide(
        record,
        "user-1",
        PERM_SYSTEM_EXEC,
        decision=DECISION_GRANTED,
        duration=DURATION_PERSISTENT,
    )

    decision = permissions.authorize(record, "user-1")

    assert isinstance(decision, Allowed)
    assert [g.required for g in decision.grants] == [False]


def test_decisions_belong_to_one_user(permissions):
    record = _record(_manifest(required=[{"permission": PERM_SYSTEM_EXEC}]))
    permissions.decide(
        record,
        "user-1",
        PERM_SYSTEM_EXEC,
        decision=DECISION_GRANTED,
        duration=DURATION_PERSISTENT,
    )

    assert isinstance(permissions.authorize(record, "user-1"), Allowed)
    assert isinstance(permissions.authorize(record, "user-2"), NeedDecision)


def test_changing_the_manifest_invalidates_the_decision(permissions):
    """A decision is only honoured while it was made against this exact block."""
    original = _record(_manifest(required=[{"permission": PERM_SYSTEM_EXEC}]))
    permissions.decide(
        original,
        "user-1",
        PERM_SYSTEM_EXEC,
        decision=DECISION_GRANTED,
        duration=DURATION_PERSISTENT,
    )
    changed = _record(
        _manifest(
            required=[{"permission": PERM_SYSTEM_EXEC}],
            optional=[{"permission": PERM_NETWORK}],
        )
    )

    assert isinstance(permissions.authorize(changed, "user-1"), NeedDecision)


def test_the_old_decision_is_reported_as_stale_not_forgotten(permissions):
    original = _record(_manifest(required=[{"permission": PERM_SYSTEM_EXEC}]))
    permissions.decide(
        original,
        "user-1",
        PERM_SYSTEM_EXEC,
        decision=DECISION_GRANTED,
        duration=DURATION_PERSISTENT,
    )
    changed = _record(_manifest(required=[{"permission": PERM_SYSTEM_EXEC}], optional=[{"permission": PERM_NETWORK}]))

    view = permissions.decisions_for(changed, "user-1")
    entry = next(v for v in view if v["permission"] == PERM_SYSTEM_EXEC)

    assert entry["status"] == "stale"
    # The old decision is still visible for audit.
    assert entry["decision"] == DECISION_GRANTED


def test_a_once_grant_is_spent_after_use(permissions):
    record = _record(_manifest(required=[{"permission": PERM_SYSTEM_EXEC}]))
    permissions.decide(
        record,
        "user-1",
        PERM_SYSTEM_EXEC,
        decision=DECISION_GRANTED,
        duration=DURATION_ONCE,
    )
    first = permissions.authorize(record, "user-1")
    assert isinstance(first, Allowed)

    permissions.consume_once(record, "user-1", first.grants)

    assert isinstance(permissions.authorize(record, "user-1"), NeedDecision)


def test_a_session_grant_lives_in_memory_only(permissions, permission_store):
    record = _record(_manifest(required=[{"permission": PERM_SYSTEM_EXEC}]))
    permissions.decide(
        record,
        "user-1",
        PERM_SYSTEM_EXEC,
        decision=DECISION_GRANTED,
        duration=DURATION_SESSION,
    )

    assert isinstance(permissions.authorize(record, "user-1"), Allowed)
    # Nothing was written for a session decision...
    assert permission_store.all_for("user-1", record.skill_id) == []

    # ...so a fresh manager (a restart) has forgotten it.
    fresh = PermissionManager(permission_store)
    assert isinstance(fresh.authorize(record, "user-1"), NeedDecision)


def test_revoke_removes_session_and_persistent_decisions(permissions, tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    record = _record(
        _manifest(
            required=[
                {"permission": PERM_SYSTEM_EXEC},
                {"permission": PERM_FS_READ, "scope": {"paths": [str(data)]}},
            ]
        )
    )
    permissions.decide(
        record,
        "user-1",
        PERM_SYSTEM_EXEC,
        decision=DECISION_GRANTED,
        duration=DURATION_SESSION,
    )
    permissions.decide(
        record,
        "user-1",
        PERM_FS_READ,
        decision=DECISION_GRANTED,
        duration=DURATION_PERSISTENT,
    )

    removed = permissions.revoke(record, "user-1")

    assert removed == 2
    assert isinstance(permissions.authorize(record, "user-1"), NeedDecision)


def test_a_decision_scope_must_cover_the_declared_paths(permissions, tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    other = tmp_path / "other"
    other.mkdir()
    record = _record(
        _manifest(
            required=[
                {
                    "permission": PERM_FS_READ,
                    "scope": {"paths": [str(data), str(other)]},
                }
            ]
        )
    )

    with pytest.raises(PermissionManifestError, match="cover"):
        permissions.decide(
            record,
            "user-1",
            PERM_FS_READ,
            decision=DECISION_GRANTED,
            duration=DURATION_PERSISTENT,
            scope={"paths": [str(data)]},
        )


def test_deciding_an_undeclared_permission_is_an_error(permissions):
    record = _record(_manifest(required=[{"permission": PERM_SYSTEM_EXEC}]))

    with pytest.raises(PermissionManifestError, match="does not declare"):
        permissions.decide(
            record,
            "user-1",
            PERM_NETWORK,
            decision=DECISION_GRANTED,
            duration=DURATION_PERSISTENT,
        )


def test_deciding_with_a_bad_duration_or_decision_is_an_error(permissions):
    record = _record(_manifest(required=[{"permission": PERM_SYSTEM_EXEC}]))
    with pytest.raises(PermissionManifestError, match="decision"):
        permissions.decide(
            record,
            "user-1",
            PERM_SYSTEM_EXEC,
            decision="maybe",
            duration=DURATION_PERSISTENT,
        )
    with pytest.raises(PermissionManifestError, match="duration"):
        permissions.decide(
            record,
            "user-1",
            PERM_SYSTEM_EXEC,
            decision=DECISION_GRANTED,
            duration="forever",
        )


def test_decisions_for_reports_ask_then_granted(permissions):
    record = _record(_manifest(required=[{"permission": PERM_SYSTEM_EXEC}]))

    assert permissions.decisions_for(record, "user-1")[0]["status"] == "ask"

    permissions.decide(
        record,
        "user-1",
        PERM_SYSTEM_EXEC,
        decision=DECISION_GRANTED,
        duration=DURATION_PERSISTENT,
    )
    entry = permissions.decisions_for(record, "user-1")[0]
    assert entry["status"] == "granted"
    assert entry["duration"] == DURATION_PERSISTENT


def test_decisions_for_marks_an_unavailable_permission(permissions):
    record = _record(_manifest(required=[{"permission": PERM_NETWORK}]))
    entry = permissions.decisions_for(record, "user-1")[0]
    assert entry["status"] == "unavailable"
    assert entry["supported"] is False
