"""The result store, and the ``$result`` reference that is its whole point."""

import json

import pytest

from agent_service.results import (
    RESULT_REF_KEY,
    ResultCycle,
    ResultNotFound,
    ResultStore,
    ResultTooDeep,
)


def test_put_returns_a_short_handle_not_the_payload(results):
    meta = results.put("x" * 5000, skill_id="echo", owner_id="user-1")

    assert len(meta.result_id) <= 12
    # The handle carries no trace of the content it points at.
    assert "x" * 100 not in json.dumps(meta.to_ref())


def test_read_returns_the_full_payload(results):
    body = "a" * 10_000
    meta = results.put(body, skill_id="fetch", owner_id="user-1")

    assert results.read(meta.result_id, "user-1").content == body


def test_read_is_paged(results):
    body = "0123456789" * 10  # 100 characters
    meta = results.put(body, skill_id="fetch", owner_id="user-1")

    first = results.read(meta.result_id, "user-1", offset=0, limit=50)
    assert first.content == body[:50]
    assert first.truncated is True
    assert first.next_offset == 50

    second = results.read(meta.result_id, "user-1", offset=first.next_offset, limit=50)
    assert first.content + second.content == body
    assert second.truncated is False
    assert second.next_offset is None


def test_offset_past_the_end_is_empty_not_an_error(results):
    meta = results.put("short", skill_id="echo", owner_id="user-1")

    result = results.read(meta.result_id, "user-1", offset=999)

    assert result.content == ""
    assert result.truncated is False


def test_grep_finds_lines_without_loading_everything(results):
    body = "\n".join(
        f"row {i} {'NEEDLE' if i == 7 else 'hay'}" for i in range(500)
    )
    meta = results.put(body, skill_id="fetch", owner_id="user-1")

    hits = results.grep(meta.result_id, "user-1", "needle")

    assert hits == [{"line": 8, "text": "row 7 NEEDLE"}]


def test_grep_caps_the_number_of_matches(results):
    body = "\n".join(f"line with needle {i}" for i in range(100))
    meta = results.put(body, skill_id="fetch", owner_id="user-1")

    assert len(results.grep(meta.result_id, "user-1", "needle", limit=5)) == 5


def test_results_are_scoped_to_their_owner(results):
    meta = results.put("secret", skill_id="echo", owner_id="user-1")

    # A different user must not be able to tell the id apart from a bogus one.
    with pytest.raises(ResultNotFound):
        results.read(meta.result_id, "user-2")
    with pytest.raises(ResultNotFound):
        results.read("does-not-exist", "user-2")


def test_results_expire(results):
    expiring = ResultStore(backend="memory", ttl=-1)
    meta = expiring.put("gone soon", skill_id="echo", owner_id="user-1")

    with pytest.raises(ResultNotFound):
        expiring.read(meta.result_id, "user-1")


# ---- the reference mechanism ---------------------------------------------


def test_reference_is_expanded_for_the_skill_not_the_model(results):
    meta = results.put("the original data", skill_id="fetch", owner_id="user-1")

    resolved = results.resolve({RESULT_REF_KEY: meta.result_id}, "user-1")

    assert resolved == "the original data"


def test_reference_resolves_inside_a_larger_structure(results):
    first = results.put([1, 2, 3], skill_id="fetch", owner_id="user-1")
    second = results.put("x", skill_id="echo", owner_id="user-1")

    resolved = results.resolve(
        {"items": {RESULT_REF_KEY: first.result_id}, "label": {RESULT_REF_KEY: second.result_id}},
        "user-1",
    )

    assert resolved == {"items": [1, 2, 3], "label": "x"}


def test_json_results_come_back_structured(results):
    meta = results.put({"rows": [{"id": 1}]}, skill_id="fetch", owner_id="user-1")

    assert results.resolve({RESULT_REF_KEY: meta.result_id}, "user-1") == {
        "rows": [{"id": 1}]
    }


def test_a_reference_cannot_read_another_users_result(results):
    meta = results.put("private", skill_id="echo", owner_id="user-1")

    with pytest.raises(ResultNotFound):
        results.resolve({RESULT_REF_KEY: meta.result_id}, "user-2")


def test_a_chain_of_references_resolves_transitively(results):
    base = results.put("the original data", skill_id="echo", owner_id="user-1")
    # A skill that forwards a handle instead of copying the payload.
    pass_through = results.put(
        {RESULT_REF_KEY: base.result_id}, skill_id="forward", owner_id="user-1"
    )

    assert results.resolve({RESULT_REF_KEY: pass_through.result_id}, "user-1") == (
        "the original data"
    )


def test_self_referencing_result_is_rejected(results):
    seed = results.put({RESULT_REF_KEY: "placeholder"}, skill_id="wrap", owner_id="user-1")
    # Rewrite the payload so the result points at itself.
    expires, _, meta, in_blob = results._memory[seed.result_id]
    meta["result_id"] = seed.result_id
    results._memory[seed.result_id] = (
        expires,
        json.dumps({RESULT_REF_KEY: seed.result_id}),
        meta,
        in_blob,
    )

    with pytest.raises(ResultCycle):
        results.resolve({RESULT_REF_KEY: seed.result_id}, "user-1")


def test_reference_nesting_is_bounded(results):
    store = ResultStore(backend="memory", ttl=60)
    deepest = store.put("bottom", skill_id="echo", owner_id="user-1")
    for depth in range(12):
        deepest = store.put(
            {RESULT_REF_KEY: deepest.result_id}, skill_id="wrap", owner_id="user-1"
        )

    with pytest.raises(ResultTooDeep):
        store.resolve({RESULT_REF_KEY: deepest.result_id}, "user-1", max_depth=4)


# ---- degraded infrastructure --------------------------------------------


def test_a_result_written_with_redis_down_is_still_readable():
    """The memory fallback must not be a second-class citizen.

    Redis being unreachable has to be a degradation, not data loss.
    """
    store = ResultStore(backend="redis", redis_url="redis://127.0.0.1:6399/0", ttl=60)
    meta = store.put("written while redis was down", skill_id="echo", owner_id="user-1")

    assert store.read(meta.result_id, "user-1").content == "written while redis was down"


def test_the_fallback_still_enforces_ownership():
    store = ResultStore(backend="redis", redis_url="redis://127.0.0.1:6399/0", ttl=60)
    meta = store.put("private", skill_id="echo", owner_id="user-1")

    with pytest.raises(ResultNotFound):
        store.read(meta.result_id, "user-2")


def test_a_large_result_falls_back_to_inline_when_s3_is_absent():
    """S3 down plus a payload over the inline limit must still store, not
    silently truncate to an empty body."""
    store = ResultStore(
        backend="s3",
        redis_url="redis://127.0.0.1:6399/0",
        inline_limit=100,
        s3_endpoint="127.0.0.1:6399",
        ttl=60,
    )
    body = "B" * 5_000
    meta = store.put(body, skill_id="fetch", owner_id="user-1")

    assert store.read(meta.result_id, "user-1").content == body


def test_s3_failure_is_warned_once_not_per_request():
    store = ResultStore(
        backend="s3",
        redis_url="redis://127.0.0.1:6399/0",
        inline_limit=10,
        s3_endpoint="127.0.0.1:6399",
        ttl=60,
    )
    for _ in range(3):
        store.put("Z" * 100, skill_id="echo", owner_id="user-1")

    # One deployment-level fact, said once, not once per result.
    assert "s3" in store._warned
    assert len(store._warned) <= 2


def test_find_parent_reports_lineage(results):
    meta = results.put("data", skill_id="fetch", owner_id="user-1")
    args = {"items": [{"nested": {RESULT_REF_KEY: meta.result_id}}]}

    assert results.find_parent(args) == meta.result_id
    assert results.find_parent({"plain": 1}) is None
