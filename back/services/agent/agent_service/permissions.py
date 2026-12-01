"""Permissions: what a process skill declares, and what the user has allowed.

This module is deliberately the *only* place consent is decided. A manifest
declares what a skill wants; it never grants anything. The decision belongs to
the user, is stored per ``(owner, skill, permission)``, and is looked up here
immediately before a sandbox is built. Nothing downstream of
:meth:`PermissionManager.authorize` may widen a grant.

The vocabulary is intentionally small. Every permission listed as supported has
a real enforcement mechanism behind it (see ``sandbox/``); a permission with no
mechanism is either unavailable (``network`` until the broker exists) or
reserved and rejected at registration (the device family). Claiming support for
a capability the sandbox cannot enforce is the one mistake this module exists to
make impossible.

Three durations exist:

* ``once``       -- one execution, consumed after a successful run;
* ``session``    -- until the agent service restarts (in memory, single worker);
* ``persistent`` -- until revoked or the manifest's permission block changes.

A decision is only honoured while its stored ``manifest_hash`` matches the
current manifest. Re-registering a skill with a different permission block
invalidates every previous decision, grant *and* denial alike. The rows are kept
for audit; they simply stop applying.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import (
    DateTime,
    ForeignKey,
    JSON,
    String,
    UniqueConstraint,
    func,
    select,
)
from sqlalchemy.orm import Mapped, mapped_column

from .config import settings
from .db import Base, SessionLocal

log = logging.getLogger("aurora-agent.permissions")

# ---- vocabulary -----------------------------------------------------------

PERM_NETWORK = "network"
PERM_FS_READ = "filesystem.read"
PERM_FS_WRITE = "filesystem.write"
PERM_SYSTEM_EXEC = "system.exec"

#: Declarable *and* enforceable in this version. The value is the shape of the
#: required ``scope``: ``"paths"`` for the filesystem permissions, ``None`` for
#: the ones that are global capabilities.
SUPPORTED: dict[str, str | None] = {
    PERM_FS_READ: "paths",
    PERM_FS_WRITE: "paths",
    PERM_SYSTEM_EXEC: None,
}

#: Declarable so manifests stay forward-compatible, but not grantable: no
#: enforcement mechanism exists yet, so a required one must refuse execution.
#: The HTTP broker that will back this is a later phase.
UNAVAILABLE: dict[str, str] = {
    PERM_NETWORK: (
        "network access needs the HTTP broker, which is not part of this "
        "version; a required network permission refuses execution"
    ),
}

#: Reserved names. Rejected at registration rather than silently ignored: a
#: skill that declares a microphone it can never be granted is a skill whose
#: manifest lies.
RESERVED: frozenset[str] = frozenset(
    {
        "device.microphone",
        "device.camera",
        "device.location",
        "device.audio_output",
        "device.notification",
    }
)

KNOWN = frozenset(SUPPORTED) | frozenset(UNAVAILABLE) | RESERVED

#: At most this many entries per list. A manifest is a declaration, not a data
#: dump; the cap keeps prompts and profile building bounded.
MAX_ENTRIES_PER_LIST = 16

DECISION_GRANTED = "granted"
DECISION_DENIED = "denied"
DECISIONS = (DECISION_GRANTED, DECISION_DENIED)

DURATION_ONCE = "once"
DURATION_SESSION = "session"
DURATION_PERSISTENT = "persistent"
DURATIONS = (DURATION_ONCE, DURATION_SESSION, DURATION_PERSISTENT)


class PermissionManifestError(ValueError):
    """A declared permission block is not valid."""


class PermissionRequired(Exception):
    """Execution needs a decision the user has not made yet.

    Raised at the dispatch boundary; the tools layer turns it into a structured
    result for the client instead of an error the model retries blindly.
    """

    def __init__(self, skill_id: str, request_id: str, permissions: list[dict]):
        self.skill_id = skill_id
        self.request_id = request_id
        self.permissions = permissions
        super().__init__(
            f"{skill_id}: waiting for permission decision on "
            f"{', '.join(p['permission'] for p in permissions)}"
        )


class PermissionDenied(Exception):
    """A required permission was refused by the user, or cannot be supported."""

    def __init__(self, skill_id: str, permission: str, reason: str, message: str):
        self.skill_id = skill_id
        self.permission = permission
        self.reason = reason
        self.message = message
        super().__init__(f"{skill_id}: {message}")


def empty_manifest() -> dict:
    """The deny-all manifest every skill starts from."""
    return {"required": [], "optional": []}


def manifest_entries(manifest: dict) -> list[tuple[dict, bool]]:
    """Every declared entry as ``(entry, required)`` in declaration order."""
    manifest = manifest or empty_manifest()
    out: list[tuple[dict, bool]] = []
    for entry in manifest.get("required") or []:
        out.append((entry, True))
    for entry in manifest.get("optional") or []:
        out.append((entry, False))
    return out


def find_entry(manifest: dict, permission: str) -> tuple[dict, bool] | None:
    for entry, required in manifest_entries(manifest):
        if entry.get("permission") == permission:
            return entry, required
    return None


# ---- validation -----------------------------------------------------------


def _default_exec_base() -> Path:
    return Path(settings.skill_exec_base)


def _resolved(path: Path) -> Path:
    try:
        return path.resolve()
    except OSError:  # pragma: no cover - defensive
        return path.absolute()


def _overlaps_skill_code(path: Path, exec_base: Path) -> bool:
    """True if ``path`` is, contains, or lives inside the skill-exec tree.

    A skill must never be able to touch its own executable code or another
    skill's files through a filesystem grant, so the whole tree is off limits in
    both directions.
    """
    rp = _resolved(path)
    rb = _resolved(exec_base)
    return rp == rb or rb in rp.parents or rp in rb.parents


def _validate_paths(
    permission: str, scope: Any, exec_base: Path
) -> dict:
    if not isinstance(scope, dict):
        raise PermissionManifestError(
            f"{permission}: scope must be an object with a 'paths' list"
        )
    paths = scope.get("paths")
    if not isinstance(paths, list) or not paths:
        raise PermissionManifestError(
            f"{permission}: scope.paths must be a non-empty list"
        )
    clean: list[str] = []
    for raw in paths:
        if not isinstance(raw, str) or not raw.strip():
            raise PermissionManifestError(
                f"{permission}: every path must be a non-empty string"
            )
        candidate = Path(raw)
        if not candidate.is_absolute():
            raise PermissionManifestError(f"{permission}: {raw!r} is not absolute")
        if ".." in candidate.parts:
            raise PermissionManifestError(
                f"{permission}: {raw!r} contains a traversal segment"
            )
        normalised = Path(os.path.normpath(raw))
        if _overlaps_skill_code(normalised, exec_base):
            raise PermissionManifestError(
                f"{permission}: {raw!r} overlaps the skill execution tree "
                f"({exec_base})"
            )
        if not normalised.exists():
            raise PermissionManifestError(f"{permission}: {raw!r} does not exist")
        clean.append(str(normalised))
    return {"paths": sorted(set(clean))}


def _validate_entry(entry: Any, exec_base: Path) -> dict:
    if not isinstance(entry, dict):
        raise PermissionManifestError("each permission entry must be an object")
    permission = entry.get("permission")
    if not isinstance(permission, str) or not permission:
        raise PermissionManifestError("each permission entry needs a 'permission'")
    if permission in RESERVED:
        raise PermissionManifestError(
            f"{permission!r} is reserved for a future version and cannot be declared"
        )
    if permission not in KNOWN:
        raise PermissionManifestError(f"unknown permission {permission!r}")
    if permission in SUPPORTED and SUPPORTED[permission] == "paths":
        scope = _validate_paths(permission, entry.get("scope"), exec_base)
        return {"permission": permission, "scope": scope}
    # system.exec and network carry no scope.
    if entry.get("scope"):
        raise PermissionManifestError(
            f"{permission!r} does not take a scope"
        )
    return {"permission": permission}


def validate_permissions(
    raw: Any,
    *,
    require: bool = False,
    exec_base: Path | None = None,
) -> dict:
    """Validate a declared permissions block and return it canonicalised.

    ``require`` is for process runtimes: registering one without a permissions
    key is a 400, because silence must not be able to mean "no restrictions". An
    explicit ``{"required": [], "optional": []}`` is the way to request nothing.
    """
    if raw is None:
        if require:
            raise PermissionManifestError(
                "process skills must declare a 'permissions' block "
                '(use {"required": [], "optional": []} to request nothing)'
            )
        return empty_manifest()
    if not isinstance(raw, dict):
        raise PermissionManifestError("permissions must be an object")
    unknown = set(raw) - {"required", "optional"}
    if unknown:
        raise PermissionManifestError(
            f"unknown permissions key(s): {', '.join(sorted(unknown))}"
        )

    base = exec_base if exec_base is not None else _default_exec_base()
    required_raw = raw.get("required") or []
    optional_raw = raw.get("optional") or []
    for name, values in (("required", required_raw), ("optional", optional_raw)):
        if not isinstance(values, list):
            raise PermissionManifestError(f"permissions.{name} must be a list")
        if len(values) > MAX_ENTRIES_PER_LIST:
            raise PermissionManifestError(
                f"permissions.{name} holds more than {MAX_ENTRIES_PER_LIST} entries"
            )

    required = [_validate_entry(e, base) for e in required_raw]
    optional = [_validate_entry(e, base) for e in optional_raw]

    seen: set[str] = set()
    for entry in required + optional:
        name = entry["permission"]
        if name in seen:
            raise PermissionManifestError(
                f"{name!r} is declared more than once"
            )
        seen.add(name)

    return {
        "required": sorted(required, key=lambda e: e["permission"]),
        "optional": sorted(optional, key=lambda e: e["permission"]),
    }


def permissions_hash(manifest: dict | None) -> str:
    """Stable hash of a permission block, used to invalidate old decisions."""
    canonical = json.dumps(
        manifest or empty_manifest(), sort_keys=True, separators=(",", ":")
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def default_scope_for(manifest: dict, permission: str) -> dict:
    entry = find_entry(manifest, permission)
    if entry is None:
        return {}
    return dict(entry[0].get("scope") or {})


def _request(permission: str, required: bool, scope: dict) -> dict:
    """One permission as it is put to the user in a decision request.

    ``required`` is carried so a client can render *why* the run is stopped:
    a required permission blocks execution, an optional one does not.
    """
    request = {"permission": permission, "required": required}
    scope = scope or {}
    if scope:
        request["scope"] = scope
    return request


def _scope_covers(declared: Any, granted: Any) -> bool:
    """True when the granted scope still permits everything the skill declared.

    Only ``paths`` scopes exist in this version, so coverage is set inclusion.
    """
    declared = declared or {}
    granted = granted or {}
    declared_paths = set(declared.get("paths") or [])
    granted_paths = set(granted.get("paths") or [])
    return declared_paths <= granted_paths


# ---- decision store -------------------------------------------------------


class SkillPermissionGrant(Base):
    """One user's decision about one skill's one permission.

    ``manifest_hash`` is what ties a decision to the exact declaration it was
    made against: a re-registered skill with a different permission block gets a
    new hash and every old row stops applying without being deleted.
    """

    __tablename__ = "skill_permission_grants"
    __table_args__ = (
        UniqueConstraint(
            "owner_id", "skill_id", "permission", name="uq_skill_permission_grant"
        ),
    )

    grant_id: Mapped[str] = mapped_column(
        String(64), primary_key=True, default=lambda: uuid.uuid4().hex
    )
    owner_id: Mapped[str] = mapped_column(String(64), index=True)
    skill_id: Mapped[str] = mapped_column(
        String(128), ForeignKey("skills.skill_id", ondelete="CASCADE"), index=True
    )
    permission: Mapped[str] = mapped_column(String(32))
    scope: Mapped[dict] = mapped_column(JSON, default=dict)
    decision: Mapped[str] = mapped_column(String(16))
    duration: Mapped[str] = mapped_column(String(16))
    manifest_hash: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[object] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    used_at: Mapped[object | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    revoked_at: Mapped[object | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


@dataclass(frozen=True)
class Decision:
    """A stored decision, detached from its session."""

    permission: str
    decision: str
    duration: str
    scope: dict = field(default_factory=dict)
    manifest_hash: str = ""
    used: bool = False
    revoked: bool = False
    source: str = "persistent"  # "persistent" | "session"

    @property
    def granted(self) -> bool:
        return self.decision == DECISION_GRANTED


class GrantStore:
    """Persistent decisions, keyed by user, skill and permission."""

    def __init__(self, session_factory=SessionLocal):
        self._sessions = session_factory

    @staticmethod
    def _to_decision(row: SkillPermissionGrant) -> Decision:
        return Decision(
            permission=row.permission,
            decision=row.decision,
            duration=row.duration,
            scope=dict(row.scope or {}),
            manifest_hash=row.manifest_hash,
            used=row.used_at is not None,
            revoked=row.revoked_at is not None,
        )

    def get(self, owner_id: str, skill_id: str, permission: str) -> Decision | None:
        with self._sessions() as session:
            row = session.execute(
                select(SkillPermissionGrant).where(
                    SkillPermissionGrant.owner_id == owner_id,
                    SkillPermissionGrant.skill_id == skill_id,
                    SkillPermissionGrant.permission == permission,
                )
            ).scalar_one_or_none()
            return self._to_decision(row) if row is not None else None

    def all_for(self, owner_id: str, skill_id: str) -> list[Decision]:
        with self._sessions() as session:
            rows = session.execute(
                select(SkillPermissionGrant).where(
                    SkillPermissionGrant.owner_id == owner_id,
                    SkillPermissionGrant.skill_id == skill_id,
                )
            ).scalars()
            return [self._to_decision(r) for r in rows]

    def put(
        self,
        owner_id: str,
        skill_id: str,
        permission: str,
        *,
        decision: str,
        duration: str,
        scope: dict,
        manifest_hash: str,
    ) -> None:
        with self._sessions() as session:
            row = session.execute(
                select(SkillPermissionGrant).where(
                    SkillPermissionGrant.owner_id == owner_id,
                    SkillPermissionGrant.skill_id == skill_id,
                    SkillPermissionGrant.permission == permission,
                )
            ).scalar_one_or_none()
            if row is None:
                row = SkillPermissionGrant(
                    owner_id=owner_id, skill_id=skill_id, permission=permission
                )
                session.add(row)
            row.decision = decision
            row.duration = duration
            row.scope = scope
            row.manifest_hash = manifest_hash
            # A fresh decision revives the row: it is no longer revoked and has
            # not been spent.
            row.used_at = None
            row.revoked_at = None
            session.commit()

    def mark_used(self, owner_id: str, skill_id: str, permission: str) -> None:
        with self._sessions() as session:
            row = session.execute(
                select(SkillPermissionGrant).where(
                    SkillPermissionGrant.owner_id == owner_id,
                    SkillPermissionGrant.skill_id == skill_id,
                    SkillPermissionGrant.permission == permission,
                )
            ).scalar_one_or_none()
            if row is not None and row.used_at is None:
                row.used_at = datetime.now(timezone.utc)
                session.commit()

    def revoke(self, owner_id: str, skill_id: str, permission: str | None = None) -> int:
        now = datetime.now(timezone.utc)
        with self._sessions() as session:
            stmt = select(SkillPermissionGrant).where(
                SkillPermissionGrant.owner_id == owner_id,
                SkillPermissionGrant.skill_id == skill_id,
            )
            if permission:
                stmt = stmt.where(SkillPermissionGrant.permission == permission)
            count = 0
            for row in session.execute(stmt).scalars():
                if row.revoked_at is None:
                    row.revoked_at = now
                    count += 1
            session.commit()
            return count


# ---- authorization --------------------------------------------------------


@dataclass(frozen=True)
class Grant:
    """An effective capability, after the user's decisions are applied."""

    permission: str
    scope: dict
    required: bool
    duration: str


@dataclass(frozen=True)
class Allowed:
    grants: tuple[Grant, ...]
    notices: tuple[str, ...]
    manifest_hash: str


@dataclass(frozen=True)
class NeedDecision:
    permissions: tuple[dict, ...]
    manifest_hash: str


@dataclass(frozen=True)
class Refused:
    permission: str
    reason: str  # "denied" | "unavailable" | "unsupported"
    message: str


Authorization = Allowed | NeedDecision | Refused


class PermissionManager:
    """Decides what a skill may actually do for one user, right now.

    The single place consent is read. ``session`` decisions live here in memory;
    everything else comes from the store. The manager is a singleton in the
    container, which is sound because the service runs one worker.
    """

    def __init__(self, store: GrantStore | None = None):
        self._store = store or GrantStore()
        self._session: dict[tuple[str, str, str], Decision] = {}

    # -- lookup -------------------------------------------------------------

    def _valid_decision(
        self, owner_id: str, skill_id: str, permission: str, manifest_hash: str
    ) -> Decision | None:
        decision = self._session.get((owner_id, skill_id, permission))
        if decision is None:
            decision = self._store.get(owner_id, skill_id, permission)
        if decision is None:
            return None
        if decision.revoked or decision.manifest_hash != manifest_hash:
            return None
        if decision.duration == DURATION_ONCE and decision.used:
            return None
        return decision

    # -- authorization ------------------------------------------------------

    def authorize(self, record, owner_id: str) -> Authorization:
        manifest = getattr(record, "permissions", None) or empty_manifest()
        manifest_hash = permissions_hash(manifest)

        grants: list[Grant] = []
        notices: list[str] = []
        undecided: list[dict] = []

        for entry, required in manifest_entries(manifest):
            permission = entry["permission"]
            declared_scope = entry.get("scope") or {}
            if not required:
                continue
            if permission in UNAVAILABLE:
                return Refused(
                    permission=permission,
                    reason="unavailable",
                    message=(
                        f"{record.skill_id} requires {permission!r}, which is not "
                        f"available in this version: {UNAVAILABLE[permission]}"
                    ),
                )
            if permission not in SUPPORTED:
                return Refused(
                    permission=permission,
                    reason="unsupported",
                    message=f"{record.skill_id} requires unsupported {permission!r}",
                )
            decision = self._valid_decision(
                owner_id, record.skill_id, permission, manifest_hash
            )
            if decision is None:
                undecided.append(_request(permission, True, declared_scope))
            elif decision.decision == DECISION_DENIED:
                return Refused(
                    permission=permission,
                    reason="denied",
                    message=(
                        f"{record.skill_id} was denied {permission!r}. Review it at "
                        f"GET /skills/{record.skill_id}/permissions and decide again."
                    ),
                )
            else:
                grants.append(
                    Grant(
                        permission=permission,
                        scope=decision.scope or declared_scope,
                        required=True,
                        duration=decision.duration,
                    )
                )

        if undecided:
            return NeedDecision(
                permissions=tuple(undecided), manifest_hash=manifest_hash
            )

        for entry, required in manifest_entries(manifest):
            permission = entry["permission"]
            declared_scope = entry.get("scope") or {}
            if required:
                continue
            if permission in UNAVAILABLE:
                notices.append(f"ran without {permission} ({UNAVAILABLE[permission]})")
                continue
            if permission not in SUPPORTED:
                notices.append(f"ran without unsupported {permission}")
                continue
            decision = self._valid_decision(
                owner_id, record.skill_id, permission, manifest_hash
            )
            if decision is not None and decision.decision == DECISION_GRANTED:
                grants.append(
                    Grant(
                        permission=permission,
                        scope=decision.scope or declared_scope,
                        required=False,
                        duration=decision.duration,
                    )
                )
            elif decision is not None and decision.decision == DECISION_DENIED:
                notices.append(f"ran without {permission} (denied)")
            else:
                notices.append(f"ran without optional {permission} (not granted)")

        return Allowed(
            grants=tuple(grants), notices=tuple(notices), manifest_hash=manifest_hash
        )

    # -- decisions ----------------------------------------------------------

    def decide(
        self,
        record,
        owner_id: str,
        permission: str,
        *,
        decision: str,
        duration: str,
        scope: dict | None = None,
    ) -> Decision:
        manifest = getattr(record, "permissions", None) or empty_manifest()
        found = find_entry(manifest, permission)
        if found is None:
            raise PermissionManifestError(
                f"{record.skill_id} does not declare {permission!r}"
            )
        if decision not in DECISIONS:
            raise PermissionManifestError(
                f"decision must be one of {DECISIONS}, got {decision!r}"
            )
        if duration not in DURATIONS:
            raise PermissionManifestError(
                f"duration must be one of {DURATIONS}, got {duration!r}"
            )

        entry, _required = found
        declared_scope = dict(entry.get("scope") or {})
        if SUPPORTED.get(permission) == "paths":
            if scope:
                granted_scope = _validate_decision_scope(permission, scope)
                if not _scope_covers(declared_scope, granted_scope):
                    raise PermissionManifestError(
                        f"scope for {permission!r} must cover the declared paths"
                    )
            else:
                granted_scope = declared_scope
        else:
            granted_scope = {}

        result = Decision(
            permission=permission,
            decision=decision,
            duration=duration,
            scope=granted_scope,
            manifest_hash=permissions_hash(manifest),
            source="session" if duration == DURATION_SESSION else "persistent",
        )
        if duration == DURATION_SESSION:
            self._session[(owner_id, record.skill_id, permission)] = result
        else:
            self._store.put(
                owner_id,
                record.skill_id,
                permission,
                decision=decision,
                duration=duration,
                scope=granted_scope,
                manifest_hash=result.manifest_hash,
            )
        return result

    def revoke(self, record, owner_id: str, permission: str | None = None) -> int:
        removed = 0
        keys = [
            key
            for key in list(self._session)
            if key[0] == owner_id
            and key[1] == record.skill_id
            and (permission is None or key[2] == permission)
        ]
        for key in keys:
            del self._session[key]
            removed += 1
        removed += self._store.revoke(owner_id, record.skill_id, permission)
        return removed

    def consume_once(self, record, owner_id: str, grants: tuple[Grant, ...]) -> None:
        """Spend the one-shot grants after a run has actually started."""
        for grant in grants:
            if grant.duration != DURATION_ONCE:
                continue
            key = (owner_id, record.skill_id, grant.permission)
            session_decision = self._session.get(key)
            if session_decision is not None:
                # Session decisions never expire through use; a once-duration
                # session grant is stored persistently instead, so this is only
                # reachable defensively.
                continue
            self._store.mark_used(owner_id, record.skill_id, grant.permission)

    # -- reporting ----------------------------------------------------------

    def decisions_for(self, record, owner_id: str) -> list[dict]:
        """Declaration plus this user's decisions, for the client to render."""
        manifest = getattr(record, "permissions", None) or empty_manifest()
        manifest_hash = permissions_hash(manifest)
        out: list[dict] = []
        for entry, required in manifest_entries(manifest):
            permission = entry["permission"]
            supported = permission in SUPPORTED
            decision = self._valid_decision(
                owner_id, record.skill_id, permission, manifest_hash
            )
            stale = None
            if decision is None:
                raw = self._session.get(
                    (owner_id, record.skill_id, permission)
                ) or self._store.get(owner_id, record.skill_id, permission)
                # A revoked row is not stale: revocation returns the permission
                # to the undecided state. Staleness is specifically a decision
                # made against a permission block that has since changed.
                if (
                    raw is not None
                    and not raw.revoked
                    and raw.manifest_hash != manifest_hash
                ):
                    stale = raw
            out.append(
                {
                    "permission": permission,
                    "required": required,
                    "scope": dict(entry.get("scope") or {}),
                    "supported": supported,
                    "status": _status(decision, supported, stale),
                    "decision": decision.decision if decision else (
                        stale.decision if stale else None
                    ),
                    "duration": decision.duration if decision else None,
                    "used": decision.used if decision else bool(stale and stale.used),
                }
            )
        return out


def _status(decision: Decision | None, supported: bool, stale: Decision | None) -> str:
    if not supported:
        return "unavailable"
    if decision is None:
        return "stale" if stale is not None else "ask"
    return decision.decision


def _validate_decision_scope(permission: str, scope: Any) -> dict:
    if not isinstance(scope, dict):
        raise PermissionManifestError(f"{permission}: scope must be an object")
    paths = scope.get("paths")
    if not isinstance(paths, list) or not paths:
        raise PermissionManifestError(f"{permission}: scope.paths must be a non-empty list")
    clean = []
    for raw in paths:
        if not isinstance(raw, str) or not raw.strip() or not Path(raw).is_absolute():
            raise PermissionManifestError(f"{permission}: {raw!r} is not absolute")
        if ".." in Path(raw).parts:
            raise PermissionManifestError(f"{permission}: {raw!r} contains '..'")
        clean.append(str(Path(os.path.normpath(raw))))
    return {"paths": sorted(set(clean))}


__all__ = [
    "Allowed",
    "DECISION_DENIED",
    "DECISION_GRANTED",
    "DURATION_ONCE",
    "DURATION_PERSISTENT",
    "DURATION_SESSION",
    "DURATIONS",
    "Decision",
    "Grant",
    "GrantStore",
    "KNOWN",
    "MAX_ENTRIES_PER_LIST",
    "NeedDecision",
    "PERM_FS_READ",
    "PERM_FS_WRITE",
    "PERM_NETWORK",
    "PERM_SYSTEM_EXEC",
    "PermissionDenied",
    "PermissionManager",
    "PermissionManifestError",
    "PermissionRequired",
    "RESERVED",
    "Refused",
    "SUPPORTED",
    "SkillPermissionGrant",
    "UNAVAILABLE",
    "default_scope_for",
    "empty_manifest",
    "find_entry",
    "manifest_entries",
    "permissions_hash",
    "validate_permissions",
]
