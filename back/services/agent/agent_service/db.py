import uuid

from sqlalchemy import (
    JSON,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    Uuid,
    create_engine,
    func,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker

from .config import settings


class Base(DeclarativeBase):
    pass


class Workflow(Base):
    __tablename__ = "workflows"

    workflow_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), index=True)
    title: Mapped[str] = mapped_column(String(255), default="New Workflow")
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[object] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class WorkflowTurn(Base):
    __tablename__ = "workflow_turns"

    turn_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    workflow_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("workflows.workflow_id", ondelete="CASCADE"), index=True
    )
    role: Mapped[str] = mapped_column(String(16))
    content: Mapped[str] = mapped_column(Text, default="")
    skills: Mapped[list] = mapped_column(JSON, default=list)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), server_default=func.now())


class WorkflowTraceEvent(Base):
    """One step of a run, kept so the run can be taken apart afterwards.

    A turn says what the model answered and which skills ran. This says how:
    every model call, every tool call, every result written to the store, with
    the arguments, the sizes and the failures. It is a log of a system that
    talks to a model and to other services, so it is the only place the whole
    path is visible after the fact.

    ``event_id`` is an autoincrementing integer rather than a uuid because
    ordering is the point: several events of one run routinely land in the same
    millisecond, and insertion order is what makes the trace readable.
    """

    __tablename__ = "workflow_trace_events"

    event_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    workflow_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("workflows.workflow_id", ondelete="CASCADE")
    )
    # Set null, not cascade: losing the turn must not lose the record of what
    # that turn caused.
    turn_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("workflow_turns.turn_id", ondelete="SET NULL"),
        nullable=True,
    )
    kind: Mapped[str] = mapped_column(String(32))
    name: Mapped[str] = mapped_column(String(128), default="")
    status: Mapped[str] = mapped_column(String(16), default="ok")
    duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    detail: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), server_default=func.now())


# Declared here as well as in the migration, because init_db() creates the
# tables from this metadata in dev and a trace read always walks one workflow in
# event order. The leading workflow_id is what makes that a single index scan.
Index("idx_workflow_trace_events_workflow", WorkflowTraceEvent.workflow_id, WorkflowTraceEvent.event_id)
Index("idx_workflow_trace_events_turn", WorkflowTraceEvent.turn_id)


engine = create_engine(settings.db_url, pool_pre_ping=True)
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)


def init_db() -> None:
    Base.metadata.create_all(engine)


def create_workflow(user_id: uuid.UUID, title: str) -> Workflow:
    with SessionLocal() as session:
        wf = Workflow(user_id=user_id, title=title)
        session.add(wf)
        session.commit()
        session.refresh(wf)
        return wf


def list_workflows(user_id: uuid.UUID) -> list[Workflow]:
    with SessionLocal() as session:
        return (
            session.query(Workflow)
            .filter(Workflow.user_id == user_id)
            .order_by(Workflow.updated_at.desc())
            .all()
        )


def get_workflow(user_id: uuid.UUID, workflow_id: uuid.UUID) -> Workflow | None:
    with SessionLocal() as session:
        return (
            session.query(Workflow)
            .filter(Workflow.user_id == user_id, Workflow.workflow_id == workflow_id)
            .first()
        )


def touch_workflow(workflow_id: uuid.UUID) -> None:
    with SessionLocal() as session:
        wf = session.get(Workflow, workflow_id)
        if wf is not None:
            wf.updated_at = func.now()
            session.commit()


def delete_workflow(user_id: uuid.UUID, workflow_id: uuid.UUID) -> bool:
    with SessionLocal() as session:
        wf = (
            session.query(Workflow)
            .filter(Workflow.user_id == user_id, Workflow.workflow_id == workflow_id)
            .first()
        )
        if wf is None:
            return False
        session.delete(wf)
        session.commit()
        return True


def list_turns(workflow_id: uuid.UUID) -> list[WorkflowTurn]:
    with SessionLocal() as session:
        return (
            session.query(WorkflowTurn)
            .filter(WorkflowTurn.workflow_id == workflow_id)
            .order_by(WorkflowTurn.created_at.asc())
            .all()
        )


def add_turn(
    workflow_id: uuid.UUID, role: str, content: str, skills: list[str] | None = None
) -> WorkflowTurn:
    with SessionLocal() as session:
        turn = WorkflowTurn(
            workflow_id=workflow_id, role=role, content=content, skills=skills or []
        )
        session.add(turn)
        session.commit()
        session.refresh(turn)
        return turn


def add_trace_event(
    workflow_id: uuid.UUID,
    kind: str,
    *,
    name: str = "",
    status: str = "ok",
    duration_ms: int | None = None,
    detail: dict | None = None,
    turn_id: uuid.UUID | None = None,
) -> WorkflowTraceEvent:
    """Append one step of a run to the trace.

    Not batched: a run writes its events as it happens, so a trace of a run that
    is still going is already readable. The cost is a row per event, which for
    one run is tens, not thousands.
    """
    with SessionLocal() as session:
        event = WorkflowTraceEvent(
            workflow_id=workflow_id,
            turn_id=turn_id,
            kind=kind,
            name=name,
            status=status,
            duration_ms=duration_ms,
            detail=detail,
        )
        session.add(event)
        session.commit()
        session.refresh(event)
        return event


def list_trace_events(workflow_id: uuid.UUID) -> list[WorkflowTraceEvent]:
    """A workflow's trace in the order it happened."""
    with SessionLocal() as session:
        return (
            session.query(WorkflowTraceEvent)
            .filter(WorkflowTraceEvent.workflow_id == workflow_id)
            .order_by(WorkflowTraceEvent.event_id.asc())
            .all()
        )