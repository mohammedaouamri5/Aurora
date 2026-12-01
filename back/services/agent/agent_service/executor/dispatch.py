"""Resolve a ``skill_id`` to a real execution and run it.

Two responsibilities live here and they are the security boundary:

1. **Resolution.** A ``skill_id`` coming from the model is looked up in the
   registry. The model never supplies an address, a path or a body of code --
   the only thing it controls is which registered capability to run, so a
   hostile prompt cannot turn into arbitrary execution.
2. **Reference expansion.** ``{"$result": "id"}`` markers in the arguments are
   replaced with the stored payload *here*, immediately before the call. The
   data therefore goes from the result store straight into the skill and never
   appears in a message.
"""

from __future__ import annotations

import logging
import time
import uuid
from dataclasses import dataclass
from typing import Any, Protocol

from ..results.store import ResultStore, normalise
from .urls import ExecutorUrlRejected, check_executor_url

log = logging.getLogger("aurora-agent.executor")


class SkillError(RuntimeError):
    """A skill could not be resolved, validated or executed."""


@dataclass(frozen=True)
class Outcome:
    skill_id: str
    content: Any
    content_type: str
    duration_ms: int
    resolved_refs: int
    # Additive, non-fatal notes produced by authorization (for example, an
    # optional permission that was not granted, so the skill ran without it).
    notices: tuple[str, ...] = ()


class Executor(Protocol):
    """One way of running a registered skill."""

    runtime_type: str

    #: Whether the executor needs the permission manager to authorise the run
    #: first. Process runtimes do; the HTTP executor does not.
    requires_authorization: bool

    def run(self, record, arguments: dict, grants=()) -> Any: ...



def validate_arguments(record, arguments: dict) -> dict:
    """Check arguments against the registry's stored JSON Schema.

    Deliberately partial -- required keys and primitive types. It exists to
    turn a malformed model call into a legible error the model can correct,
    not to be a validator.
    """
    schema = record.input_schema or {}
    properties = schema.get("properties") or {}
    required = schema.get("required") or []

    if not isinstance(arguments, dict):
        raise SkillError(f"{record.skill_id}: arguments must be an object")

    missing = [key for key in required if key not in arguments]
    if missing:
        raise SkillError(
            f"{record.skill_id}: missing required argument(s) {', '.join(missing)}"
        )

    checked: dict = {}
    for key, value in arguments.items():
        expected = (properties.get(key) or {}).get("type")
        if expected and not _matches(value, expected):
            raise SkillError(
                f"{record.skill_id}: argument {key!r} should be {expected}, "
                f"got {type(value).__name__}"
            )
        checked[key] = value
    return checked


def _matches(value: Any, expected: str) -> bool:
    if expected == "string":
        return isinstance(value, str)
    if expected == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if expected == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if expected == "boolean":
        return isinstance(value, bool)
    if expected == "array":
        return isinstance(value, (list, tuple))
    if expected == "object":
        return isinstance(value, dict)
    return True


class HttpExecutor:
    """Runs a skill that lives behind an HTTP endpoint.

    This is how a skill becomes language-agnostic: the registry row declares a
    JSON Schema and a URL, and whether the program behind it is Python, Go or
    anything else stops mattering. It also means untrusted skills are a network
    hop away from the agent process rather than code running inside it.

    It is the only executor, and that is the point. Every capability the agent
    can reach is declared by a row in the registry and resolved to an address,
    so nothing a caller registers can become code running inside this process,
    and the service has no capabilities of its own to be confused about.
    """

    runtime_type = "http"
    requires_authorization = False

    def __init__(
        self,
        timeout: float = 30.0,
        client_factory=None,
        allow_private_targets: bool = True,
    ):
        self.timeout = timeout
        # When injected (tests, pooling) the caller owns the client's lifetime.
        self._client_factory = client_factory
        # Internal skill services normally sit on a private network, so private
        # addresses are permitted by default. Link-local and cloud-metadata
        # targets are refused either way.
        self.allow_private_targets = allow_private_targets

    def _client(self):
        if self._client_factory is not None:
            return self._client_factory()
        import httpx

        return httpx.Client(timeout=self.timeout)

    def run(self, record, arguments: dict, grants=()) -> Any:
        if not record.executor_url:
            raise SkillError(f"{record.skill_id}: http skill has no executor_url")
        # Re-checked here, not only at registration: this check resolves DNS, so
        # a hostname that pointed somewhere permitted when it was registered can
        # point somewhere forbidden by the time the skill is invoked.
        try:
            url = check_executor_url(
                record.executor_url, strict=not self.allow_private_targets
            )
        except ExecutorUrlRejected as exc:
            raise SkillError(f"{record.skill_id} endpoint refused: {exc}") from exc
        client = self._client()
        injected = self._client_factory is not None
        try:
            response = client.post(url, json=arguments)
            response.raise_for_status()
            try:
                return response.json()
            except ValueError:
                return response.text
        except Exception as exc:
            raise SkillError(f"{record.skill_id} endpoint failed: {exc}") from exc
        finally:
            if not injected:
                client.close()


class Dispatcher:
    """Picks the executor for a record and runs it.

    This is the single authorization choke point. Every executor that needs a
    decision declares ``requires_authorization``; the dispatcher asks the
    permission manager once, refuses on a denial or an unavailable permission,
    and raises :class:`PermissionRequired` when the user has not decided yet.
    No executor below this point decides anything about consent.
    """

    def __init__(
        self,
        executors: dict[str, Executor],
        results: ResultStore,
        max_ref_depth: int = 8,
        permissions=None,
    ):
        self._executors = executors
        self._results = results
        self._max_ref_depth = max_ref_depth
        self._permissions = permissions

    def execute(self, record, arguments: dict, owner_id: str) -> Outcome:
        executor = self._executors.get(record.runtime_type)
        if executor is None:
            raise SkillError(f"no executor for runtime_type {record.runtime_type!r}")

        # Lineage is read off the *unexpanded* arguments, because that is where
        # the model's references are.
        parent_id = self._results.find_parent(arguments or {})

        # Expansion happens before validation. A {"$result": id} marker is a
        # dict, so validating first would reject every reference as a type
        # error against whatever the skill actually declares.
        resolved = self._results.resolve(
            arguments or {}, owner_id, max_depth=self._max_ref_depth
        )
        checked = validate_arguments(record, resolved)
        resolved_refs = 0 if parent_id is None else 1

        grants: tuple = ()
        notices: tuple[str, ...] = ()
        needs_auth = getattr(executor, "requires_authorization", False)
        if needs_auth:
            grants, notices = self._authorize(record, owner_id)

        started = time.monotonic()
        if needs_auth:
            content = executor.run(record, checked, grants=grants)
            # A one-shot grant is spent only after the run actually started.
            self._permissions.consume_once(record, owner_id, grants)
        else:
            content = executor.run(record, checked)
        elapsed = int((time.monotonic() - started) * 1000)

        _, content_type = normalise(content)
        return Outcome(
            skill_id=record.skill_id,
            content=content,
            content_type=content_type,
            duration_ms=elapsed,
            resolved_refs=resolved_refs,
            notices=notices,
        )

    def _authorize(self, record, owner_id: str) -> tuple[tuple, tuple[str, ...]]:
        if self._permissions is None:
            # Fail closed: an executor that requires authorization but has no
            # manager wired is a configuration error, never an implicit allow.
            raise SkillError(
                f"{record.skill_id}: permission manager is not configured"
            )
        from ..permissions import (
            Allowed,
            NeedDecision,
            PermissionDenied,
            PermissionRequired,
            Refused,
        )

        decision = self._permissions.authorize(record, owner_id)
        if isinstance(decision, NeedDecision):
            raise PermissionRequired(
                record.skill_id, uuid.uuid4().hex, list(decision.permissions)
            )
        if isinstance(decision, Refused):
            raise PermissionDenied(
                record.skill_id, decision.permission, decision.reason, decision.message
            )
        assert isinstance(decision, Allowed)
        return decision.grants, decision.notices
