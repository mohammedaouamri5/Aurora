"""The executor URL allowlist, exercised against the real resolver and a real
HTTP server.

The unit tests in ``test_executor_urls.py`` stub DNS, which is right for pinning
the rules but cannot show that the rules produce the intended verdicts against
an actual resolver. These do: a genuine ``getaddrinfo``, a genuine loopback HTTP
server, and a genuine refusal of the cloud-metadata address.
"""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from agent_service.executor import ExecutorUrlRejected, HttpExecutor, SkillError
from agent_service.executor.urls import check_executor_url
from agent_service.registry.store import SkillRecord

pytestmark = pytest.mark.integration


class _Echo(BaseHTTPRequestHandler):
    def do_POST(self):  # noqa: N802 - the BaseHTTPRequestHandler API
        length = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(length)
        payload = json.dumps(
            {"ok": True, "len": len(body), "path": self.path}
        ).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *args):
        return


@pytest.fixture
def echo_server():
    server = HTTPServer(("127.0.0.1", 0), _Echo)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}/run"
    finally:
        server.shutdown()
        thread.join(timeout=5)


def _record(url):
    return SkillRecord(
        skill_id="remote",
        name="Remote",
        description="A skill behind HTTP.",
        purpose=None,
        runtime_type="http",
        executor_url=url,
        input_schema={"type": "object", "properties": {}},
        output_schema=None,
    )


# ---- verdicts against a real resolver --------------------------------------


def test_a_loopback_skill_service_is_accepted_by_default(echo_server):
    """A skill service on localhost is an ordinary development setup, and the
    guard exists to stop SSRF, not to make local development impossible."""
    assert check_executor_url(echo_server, strict=False) == echo_server


def test_a_loopback_skill_service_is_refused_in_strict_mode(echo_server):
    with pytest.raises(ExecutorUrlRejected, match="private or loopback"):
        check_executor_url(echo_server, strict=True)


def test_the_cloud_metadata_address_is_refused_even_when_permissive():
    """The single highest-value SSRF target: a server that holds live cloud
    credentials should not be able to be aimed at the instance metadata API."""
    with pytest.raises(ExecutorUrlRejected, match="link-local"):
        check_executor_url("http://169.254.169.254/latest/meta-data/", strict=False)


def test_a_non_http_scheme_is_refused():
    with pytest.raises(ExecutorUrlRejected, match="scheme"):
        check_executor_url("gopher://127.0.0.1:6379/_FLUSHALL")


# ---- a real skill really runs ----------------------------------------------


def test_an_allowed_http_skill_runs_end_to_end(echo_server):
    executor = HttpExecutor(timeout=10)

    out = executor.run(_record(echo_server), {"q": "hello"})

    assert out["ok"] is True
    assert out["path"] == "/run"
    # httpx serialises the body compactly, so compare against its own encoding
    # rather than a hand-written literal.
    assert out["len"] == len(json.dumps({"q": "hello"}, separators=(",", ":")))


def test_strict_mode_refuses_at_invoke_time_not_just_at_registration(echo_server):
    """The authoritative check is at the point of use. A URL accepted when it
    was registered can be refused when it is invoked."""
    executor = HttpExecutor(timeout=5, allow_private_targets=False)

    with pytest.raises(SkillError, match="refused"):
        executor.run(_record(echo_server), {})
