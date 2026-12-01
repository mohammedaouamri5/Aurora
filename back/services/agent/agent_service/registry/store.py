"""The skill registry of record.

Qdrant is a *derived* index, never the registry: this module owns the schema,
the versioning and the lifecycle. A skill that exists only in Qdrant (or whose
row drifted from the executable) is exactly the failure mode that makes a model
hallucinate a call that cannot resolve, so the index is always rebuildable
from these tables and rows are never hand-written into Qdrant.

A skill is a stable ``skill_id``, a JSON Schema, and an ``executor_url``. There is
nothing else a row can name: the registry describes capabilities that live
somewhere else, so the service ships with no capabilities of its own and every
one of them arrives over HTTP. Skills carry a list of natural-language
``examples`` -- the phrasings a user
might actually type. Those are what get embedded into Qdrant, so the model
retrieves a capability by intent instead of holding every schema in context.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass, field

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Integer,
    JSON,
    String,
    Text,
    func,
    select,
)
from sqlalchemy.orm import Mapped, mapped_column

from ..db import Base, SessionLocal
from ..permissions import empty_manifest, validate_permissions

log = logging.getLogger("aurora-agent.registry")

# Two families of runtime. ``http`` names an endpoint the agent POSTs to and is
# unchanged. The process runtimes launch a program inside the sandbox and all
# share one execution path (``executor/process.py``); they are spelled out
# separately only so registration can require an entrypoint and a permission
# block from them.
RUNTIME_HTTP = "http"
RUNTIME_GO_BINARY = "go_binary"
RUNTIME_GO_RUN = "go_run"
RUNTIME_PYTHON = "python"
RUNTIME_PYTHON_FUNCTION = "python_function"

PROCESS_RUNTIME_TYPES = (
    RUNTIME_GO_BINARY,
    RUNTIME_GO_RUN,
    RUNTIME_PYTHON,
    RUNTIME_PYTHON_FUNCTION,
)

RUNTIME_TYPES = (RUNTIME_HTTP, *PROCESS_RUNTIME_TYPES)

STATUS_ACTIVE = "active"
STATUS_DEPRECATED = "deprecated"


class Skill(Base):
    """One registered capability.

    ``skill_id`` is a slug, not a uuid: the model types it into tool calls, so
    it has to be stable, readable and short.
    """

    __tablename__ = "skills"

    skill_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    name: Mapped[str] = mapped_column(String(255), default="")
    description: Mapped[str] = mapped_column(Text, default="")
    purpose: Mapped[str | None] = mapped_column(Text, nullable=True)
    runtime_type: Mapped[str] = mapped_column(String(32), default=RUNTIME_HTTP)
    executor_url: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    # Process runtimes only: path to the program, relative to the skill's
    # directory under SKILL_EXEC_BASE. Never an absolute path or a URL.
    entrypoint: Mapped[str | None] = mapped_column(Text, nullable=True)
    timeout_seconds: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # What the skill declares it needs. A declaration, never a grant; the
    # effective grants come from PermissionManager at invoke time.
    permissions: Mapped[dict] = mapped_column(JSON, default=empty_manifest)
    input_schema: Mapped[dict] = mapped_column(JSON, default=dict)
    output_schema: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    tags: Mapped[list] = mapped_column(JSON, default=list)
    status: Mapped[str] = mapped_column(String(16), default=STATUS_ACTIVE, index=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    visible: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[object] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[object] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class SkillExample(Base):
    """One natural-language phrasing that should retrieve its skill."""

    __tablename__ = "skill_examples"

    example_id: Mapped[str] = mapped_column(
        String(64), primary_key=True, default=lambda: uuid.uuid4().hex
    )
    skill_id: Mapped[str] = mapped_column(
        String(128), ForeignKey("skills.skill_id", ondelete="CASCADE"), index=True
    )
    text: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[object] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


@dataclass(frozen=True)
class SkillRecord:
    """A skill as the rest of the service sees it."""

    skill_id: str
    name: str
    description: str
    purpose: str | None
    runtime_type: str
    executor_url: str | None
    input_schema: dict
    output_schema: dict | None
    entrypoint: str | None = None
    timeout_seconds: int | None = None
    permissions: dict = field(default_factory=empty_manifest)
    tags: list[str] = field(default_factory=list)
    status: str = STATUS_ACTIVE
    version: int = 1
    visible: bool = True
    examples: list[str] = field(default_factory=list)

    @property
    def active(self) -> bool:
        return self.status == STATUS_ACTIVE and self.visible

    def capability_text(self) -> str:
        """Canonical one-shot description used as a retrieval point.

        Examples carry the colloquial phrasings, but a query that matches none
        of them exactly would otherwise score badly, so every skill also gets
        a single vector built from its own metadata.
        """
        parts = [self.name or self.skill_id, self.description]
        if self.purpose:
            parts.append(self.purpose)
        if self.tags:
            parts.append(" ".join(self.tags))
        return " — ".join(p for p in parts if p)

    def to_schema(self) -> dict:
        """Model-facing shape: identity plus interface, never implementation."""
        return {
            "skill_id": self.skill_id,
            "name": self.name,
            "description": self.description,
            "input_schema": self.input_schema or {"type": "object", "properties": {}},
        }


def _to_record(row: Skill, examples: list[str]) -> SkillRecord:
    return SkillRecord(
        skill_id=row.skill_id,
        name=row.name,
        description=row.description or "",
        purpose=row.purpose,
        runtime_type=row.runtime_type,
        executor_url=row.executor_url,
        input_schema=row.input_schema or {},
        output_schema=row.output_schema,
        entrypoint=row.entrypoint,
        timeout_seconds=row.timeout_seconds,
        permissions=row.permissions or empty_manifest(),
        tags=list(row.tags or []),
        status=row.status,
        version=row.version,
        visible=bool(row.visible),
        examples=examples,
    )


class Registry:
    """CRUD over the skill tables.

    The session factory is injectable so the registry can be exercised against
    an in-memory database without standing up Postgres.
    """

    def __init__(self, session_factory=SessionLocal):
        self._sessions = session_factory

    def upsert(
        self,
        skill_id: str,
        name: str,
        description: str,
        *,
        purpose: str | None = None,
        runtime_type: str = RUNTIME_HTTP,
        executor_url: str | None = None,
        entrypoint: str | None = None,
        timeout_seconds: int | None = None,
        permissions: dict | None = None,
        input_schema: dict | None = None,
        output_schema: dict | None = None,
        tags: list[str] | None = None,
        examples: list[str] | None = None,
        visible: bool = True,
    ) -> SkillRecord:
        if runtime_type not in RUNTIME_TYPES:
            raise ValueError(
                f"unknown runtime_type {runtime_type!r}; expected one of {RUNTIME_TYPES}"
            )
        # Re-assert the manifest rules here as well as at the API boundary: a
        # caller reaching the registry directly must not be able to store a
        # declaration the executor would refuse to interpret. Process runtimes
        # must say what they need; http skills may leave it empty.
        manifest = validate_permissions(
            permissions, require=runtime_type in PROCESS_RUNTIME_TYPES
        )
        with self._sessions() as session:
            row = session.get(Skill, skill_id)
            created = row is None
            if row is None:
                row = Skill(skill_id=skill_id)
                session.add(row)
            row.name = name or skill_id
            row.description = description or ""
            row.purpose = purpose
            row.runtime_type = runtime_type
            row.executor_url = executor_url
            row.entrypoint = entrypoint
            row.timeout_seconds = timeout_seconds
            row.permissions = manifest
            row.input_schema = input_schema or {"type": "object", "properties": {}}
            row.output_schema = output_schema
            row.tags = tags or []
            row.visible = visible
            row.status = STATUS_ACTIVE
            if not created:
                row.version = (row.version or 0) + 1
            session.commit()
            if examples is not None:
                self._replace_examples(session, skill_id, examples)
                session.commit()
            session.refresh(row)
            return _to_record(row, self._examples_of(session, skill_id))

    @staticmethod
    def _replace_examples(session, skill_id: str, examples: list[str]) -> None:
        for existing in session.execute(
            select(SkillExample).where(SkillExample.skill_id == skill_id)
        ).scalars():
            session.delete(existing)
        seen: set[str] = set()
        for text in examples:
            clean = (text or "").strip()
            if not clean or clean in seen:
                continue
            seen.add(clean)
            session.add(SkillExample(skill_id=skill_id, text=clean))

    @staticmethod
    def _examples_of(session, skill_id: str) -> list[str]:
        rows = session.execute(
            select(SkillExample.text)
            .where(SkillExample.skill_id == skill_id)
            .order_by(SkillExample.created_at.asc())
        ).scalars()
        return [r for r in rows if r]

    def get(self, skill_id: str) -> SkillRecord | None:
        with self._sessions() as session:
            row = session.get(Skill, skill_id)
            if row is None:
                return None
            return _to_record(row, self._examples_of(session, skill_id))

    def list(
        self, *, active_only: bool = True, visible_only: bool = True
    ) -> list[SkillRecord]:
        with self._sessions() as session:
            stmt = select(Skill)
            if active_only:
                stmt = stmt.where(Skill.status == STATUS_ACTIVE)
            rows = list(session.execute(stmt.order_by(Skill.skill_id)).scalars())
            return [
                _to_record(r, self._examples_of(session, r.skill_id))
                for r in rows
                if r.visible or not visible_only
            ]

    def deprecate(self, skill_id: str) -> bool:
        """Soft-delete: rows are never removed, so audit history survives."""
        with self._sessions() as session:
            row = session.get(Skill, skill_id)
            if row is None:
                return False
            row.status = STATUS_DEPRECATED
            session.commit()
            return True

    def examples(self) -> list[tuple[str, str]]:
        """Every ``(skill_id, example_text)`` pair, for a full index rebuild."""
        with self._sessions() as session:
            stmt = (
                select(Skill.skill_id, SkillExample.text)
                .join(SkillExample, SkillExample.skill_id == Skill.skill_id)
                .where(Skill.status == STATUS_ACTIVE)
            )
            return [(sid, text) for sid, text in session.execute(stmt).all()]
