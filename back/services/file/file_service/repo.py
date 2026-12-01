"""RAG/file-upload persistence: port of API/RAG.go against the shared schema's
`files` table (Postgres). The shared schema names the metadata column
`metadata` (monolith used `meta_data`); the gateway maps proto -> frontend."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import (
    Column,
    DateTime,
    MetaData,
    String,
    Text,
    Table,
    Uuid,
    create_engine,
    func,
    select,
)

metadata = MetaData()

files_table = Table(
    "files",
    metadata,
    Column("file_id", Uuid, primary_key=True),
    Column("owner_id", Uuid, nullable=False),
    Column("file_name", String(255), nullable=False),
    Column("metadata", Text, nullable=False, server_default=""),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    Column("updated_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
)


class DuplicateFile(Exception):
    """Raised when the file_id row already exists (unique-key race)."""


class FileRow:
    def __init__(self, file_id, owner_id, file_name, metadata, created_at):
        self.file_id = file_id
        self.owner_id = owner_id
        self.file_name = file_name
        self.metadata = metadata
        self.created_at = created_at


class Repo:
    """Postgres surface for the files domain; tests substitute a fake."""

    def __init__(self, database_url: str):
        self.engine = create_engine(database_url, pool_pre_ping=True)

    def file_exists(self, file_id: str) -> bool:
        with self.engine.begin() as conn:
            row = conn.execute(
                select(files_table.c.file_id).where(files_table.c.file_id == uuid.UUID(file_id))
            ).first()
        return row is not None

    def update_metadata(self, file_id: str, metadata_json: str) -> None:
        """Persist a JSON blob into the existing `metadata` column. Rides the
        already-wired List -> FileInfo.Metadata -> gateway -> frontend path, so
        ingestion status is surfaced with zero proto/schema/gateway/client change."""
        stmt = (
            files_table.update()
            .where(files_table.c.file_id == uuid.UUID(file_id))
            .values(metadata=metadata_json)
        )
        with self.engine.begin() as conn:
            conn.execute(stmt)

    def created_at(self, file_id: str) -> Optional[datetime]:
        with self.engine.begin() as conn:
            row = conn.execute(
                select(files_table.c.created_at).where(files_table.c.file_id == uuid.UUID(file_id))
            ).first()
        return row.created_at if row else None

    def insert_file(self, file_id: str, owner_id: str, file_name: str) -> datetime:
        from sqlalchemy.exc import IntegrityError

        stmt = (
            files_table.insert()
            .values(file_id=uuid.UUID(file_id), owner_id=uuid.UUID(owner_id), file_name=file_name)
            .returning(files_table.c.created_at)
        )
        try:
            with self.engine.begin() as conn:
                row = conn.execute(stmt).first()
        except IntegrityError:
            raise DuplicateFile(file_id)
        return row.created_at

    def list_files(self, owner_id: str) -> list[FileRow]:
        stmt = (
            select(
                files_table.c.file_id,
                files_table.c.owner_id,
                files_table.c.file_name,
                files_table.c.metadata,
                files_table.c.created_at,
            )
            .where(files_table.c.owner_id == uuid.UUID(owner_id))
        )
        rows = []
        with self.engine.connect() as conn:
            found = conn.execute(stmt).all()
        for r in found:
            rows.append(
                FileRow(
                    file_id=str(r.file_id),
                    owner_id=str(r.owner_id),
                    file_name=r.file_name,
                    metadata=r.metadata or "",
                    created_at=r.created_at,
                )
            )
        return rows