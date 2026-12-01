"""The executor URL allowlist.

``executor_url`` is where the agent service sends requests, so an unvalidated
value turns skill registration into an SSRF proxy. These tests pin the
behaviours that stop that, and in particular the fact that the check runs again
at the moment of the request.
"""

import pytest

from agent_service.executor import ExecutorUrlRejected, HttpExecutor, SkillError
from agent_service.executor.urls import check_executor_url
from agent_service.registry import RUNTIME_HTTP, STATUS_ACTIVE
from agent_service.registry.store import SkillRecord


def _record(url, skill_id="remote"):
    return SkillRecord(
        skill_id=skill_id,
        name="Remote",
        description="A skill behind HTTP.",
        purpose=None,
        runtime_type=RUNTIME_HTTP,
        executor_url=url,
        input_schema={"type": "object", "properties": {}},
        output_schema=None,
    )


# ---- scheme ---------------------------------------------------------------


@pytest.mark.parametrize(
    "url",
    [
        "file:///etc/passwd",
        "gopher://127.0.0.1:6379/_FLUSHALL",
        "ftp://example.com/x",
        "javascript:alert(1)",
        "example.com/no-scheme",
    ],
)
def test_only_http_schemes_are_accepted(url):
    with pytest.raises(ExecutorUrlRejected):
        check_executor_url(url)


def test_an_empty_url_is_rejected():
    with pytest.raises(ExecutorUrlRejected, match="empty"):
        check_executor_url("   ")


def test_credentials_in_a_url_are_rejected():
    with pytest.raises(ExecutorUrlRejected, match="credentials"):
        check_executor_url("http://user:pass@example.com/skill")


def test_a_missing_host_is_rejected():
    with pytest.raises(ExecutorUrlRejected, match="no host"):
        check_executor_url("http:///skill")


# ---- targets that are never legitimate ------------------------------------


@pytest.mark.parametrize(
    "url",
    [
        "http://169.254.169.254/latest/meta-data/",  # AWS/GCP/Azure metadata
        "http://169.254.1.1/",
        "http://[fe80::1]/",
    ],
)
def test_link_local_and_metadata_targets_are_always_refused(url):
    # Refused even in permissive mode: this is the highest-value SSRF target and
    # nothing legitimate ever hosts a skill executor there.
    with pytest.raises(ExecutorUrlRejected, match="link-local"):
        check_executor_url(url, strict=False)


@pytest.mark.parametrize(
    "url", ["http://10.1.2.3/skill", "http://192.168.1.10/skill", "http://172.20.0.5/skill"]
)
def test_private_targets_are_allowed_by_default_but_not_in_strict_mode(url):
    # Internal skill services normally live on a private network, so the
    # permissive default is the useful one.
    assert check_executor_url(url, strict=False) == url

    with pytest.raises(ExecutorUrlRejected, match="private or loopback"):
        check_executor_url(url, strict=True)


@pytest.mark.parametrize("url", ["http://127.0.0.1:9000/skill", "http://[::1]:9000/skill"])
def test_loopback_is_private_not_metadata(url):
    # Permitted by default, because a skill service on localhost is a normal
    # development setup; refused under strict mode.
    assert check_executor_url(url, strict=False) == url

    with pytest.raises(ExecutorUrlRejected):
        check_executor_url(url, strict=True)


def test_a_name_that_resolves_nowhere_is_rejected():
    with pytest.raises(ExecutorUrlRejected, match="cannot resolve"):
        check_executor_url("http://this-host-does-not-exist.invalid/skill")


# ---- checked again at the moment of use ------------------------------------


class _RecordingClient:
    def __init__(self):
        self.calls = []

    def post(self, url, json=None):
        self.calls.append(url)
        raise AssertionError("the request should never have been attempted")

    def close(self):
        return None


def test_a_refused_target_is_never_requested():
    """The authoritative check is at the point of use, not at registration."""
    client = _RecordingClient()
    executor = HttpExecutor(
        client_factory=lambda: client, allow_private_targets=False
    )

    with pytest.raises(SkillError, match="refused"):
        executor.run(_record("http://10.0.0.5/internal"), {})

    # The dangerous part: no request was ever made.
    assert client.calls == []


def test_a_url_that_became_forbidden_after_registration_is_refused(monkeypatch):
    """A hostname can resolve differently later than it did when it was
    registered, which is why registration alone is not enough."""
    import socket

    import agent_service.executor.urls as urls

    monkeypatch.setattr(
        urls.socket,
        "getaddrinfo",
        lambda *a, **k: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("169.254.169.254", 0))],
    )
    executor = HttpExecutor(client_factory=lambda: _RecordingClient())

    with pytest.raises(SkillError, match="metadata"):
        executor.run(_record("http://was-fine.example.com/skill"), {})


def test_every_address_a_name_resolves_to_must_pass(monkeypatch):
    """A name with both a public and a private record would otherwise be judged
    on whichever the resolver happened to return first."""
    import socket

    import agent_service.executor.urls as urls

    monkeypatch.setattr(
        urls.socket,
        "getaddrinfo",
        lambda *a, **k: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 0)),
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("169.254.169.254", 0)),
        ],
    )

    with pytest.raises(ExecutorUrlRejected):
        check_executor_url("http://split-horizon.example.com/skill", strict=True)


def test_a_permitted_target_is_actually_requested(monkeypatch):
    import socket

    import agent_service.executor.urls as urls

    monkeypatch.setattr(
        urls.socket,
        "getaddrinfo",
        lambda *a, **k: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 0))],
    )

    class _OK:
        def post(self, url, json=None):
            _OK.last = url
            return self

        def raise_for_status(self):
            return None

        def json(self):
            return {"ok": True}

        def close(self):
            return None

    executor = HttpExecutor(client_factory=_OK)

    assert executor.run(_record("http://skills.example.com/run"), {"a": 1}) == {"ok": True}
    assert _OK.last == "http://skills.example.com/run"


def test_a_skill_with_no_url_still_fails_clearly():
    with pytest.raises(SkillError, match="no executor_url"):
        HttpExecutor(client_factory=_RecordingClient()).run(_record(None), {})


# ---- the guard does not depend on registration state -----------------------


def test_registration_state_is_irrelevant_to_the_guard(registry):
    """Whether or not a row exists says nothing about whether its URL is safe."""
    registry.upsert(
        "remote",
        "Remote",
        "A skill behind HTTP.",
        runtime_type=RUNTIME_HTTP,
        executor_url="http://10.0.0.5/internal",
    )
    # The registry happily stores a private URL under permissive settings; the
    # executor is what refuses to call it under strict settings.
    assert registry.get("remote").status == STATUS_ACTIVE
    with pytest.raises(ExecutorUrlRejected):
        check_executor_url(registry.get("remote").executor_url, strict=True)
