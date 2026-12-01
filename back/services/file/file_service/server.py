"""gRPC surface for aurora.file.v1.FileService.

Upload (dedupe + S3 + insert) and List faithfully port API/RAG.go's
UpdateFiles/GetUsersFilesHeader. Upload additionally runs the ingestion
pipeline (parse/OCR/chunk/embed -> Qdrant) and Retrieve returns the caller's
most relevant chunks (goal §12). Files are always scoped by owner_id."""

from __future__ import annotations

import logging
import os
import uuid
from concurrent import futures

import grpc
from grpc_health.v1 import health, health_pb2, health_pb2_grpc
from grpc_reflection.v1alpha import reflection

from aurora.common.v1 import common_pb2
from aurora.file.v1 import file_pb2, file_pb2_grpc

from .repo import DuplicateFile
from .storage import file_md5_uuid

logger = logging.getLogger("aurora-file")

SERVICE_NAME = "aurora.file.v1.FileService"
PORT = int(os.environ.get("FILE_PORT", "50056"))


def _rid(context) -> str:
    """Trace id injected by the gateway (x-request-id metadata)."""
    try:
        md = dict(context.invocation_metadata())
    except Exception:
        return ""
    return md.get("x-request-id", "")


def _uuid(value: str) -> common_pb2.UUID:
    return common_pb2.UUID(value=value)


def _ts(value) -> common_pb2.Timestamp:
    epoch = value.timestamp()
    return common_pb2.Timestamp(
        seconds=int(epoch),
        nanos=int((epoch - int(epoch)) * 1_000_000_000),
    )


def _valid_user_id(user_id: str, context) -> bool:
    """True when user_id is a non-empty UUID; otherwise sets the RPC error."""
    if not user_id:
        context.set_code(grpc.StatusCode.INVALID_ARGUMENT)
        context.set_details("user_id is required")
        return False
    try:
        uuid.UUID(user_id)
    except ValueError:
        context.set_code(grpc.StatusCode.INVALID_ARGUMENT)
        context.set_details(f"'{user_id}' is invalid")
        return False
    return True


DEFAULT_RETRIEVE_LIMIT = 5


class FileService(file_pb2_grpc.FileServiceServicer):
    def __init__(self, storage, repo, ingestor=None):
        self.storage = storage
        self.repo = repo
        self.ingestor = ingestor

    def Upload(self, request, context):
        logger.info("Upload file_name=%s user_id=%s request_id=%s", request.file_name, request.user_id, _rid(context))
        if not _valid_user_id(request.user_id, context):
            return file_pb2.UploadResponse()
        if not request.file_name:
            context.set_code(grpc.StatusCode.INVALID_ARGUMENT)
            context.set_details("file_name is required")
            return file_pb2.UploadResponse()

        file_id = file_md5_uuid(request.content, request.user_id)
        is_new = not self.repo.file_exists(file_id)

        if not is_new:
            created_at = self.repo.created_at(file_id)
        else:
            self.storage.put(
                file_id,
                request.content,
                content_type=request.content_type,
            )
            try:
                created_at = self.repo.insert_file(
                    file_id,
                    request.user_id,
                    request.file_name,
                )
            except DuplicateFile:
                created_at = self.repo.created_at(file_id)

        if is_new and self.ingestor is not None:
            status = '{"ingest":{"status":"processing","ingested":0,"failed":0}}'
            try:
                ingested = self.ingestor.ingest(
                    file_id,
                    request.user_id,
                    request.file_name,
                    request.content_type,
                    request.content,
                )
                failed = getattr(self.ingestor, "last_failed", 0)
                state = "ready" if failed == 0 else ("partial" if ingested > 0 else "failed")
                status = (
                    '{"ingest":{"status":"%s","ingested":%d,"failed":%d}}'
                    % (state, ingested, failed)
                )
            except Exception as err:  # noqa: BLE001 - upload must still succeed
                status = '{"ingest":{"status":"failed","ingested":0,"failed":-1}}'
                logger.warning("ingestion failed for %s: %s (request_id=%s)", file_id, err, _rid(context))
            try:
                self.repo.update_metadata(file_id, status)
            except Exception as err:  # noqa: BLE001 - status write must not break upload
                logger.warning("could not persist ingest status for %s: %s (request_id=%s)", file_id, err, _rid(context))

        return file_pb2.UploadResponse(
            file_id=_uuid(file_id),
            file_name=request.file_name,
            created_at=_ts(created_at) if created_at else None,
        )

    def List(self, request, context):
        logger.info("List user_id=%s request_id=%s", request.user_id, _rid(context))
        if not _valid_user_id(request.user_id, context):
            return file_pb2.ListFilesResponse()

        response = file_pb2.ListFilesResponse()
        for row in self.repo.list_files(request.user_id):
            response.files.append(
                file_pb2.FileInfo(
                    file_id=_uuid(row.file_id),
                    file_name=row.file_name,
                    metadata=row.metadata,
                    created_at=_ts(row.created_at) if row.created_at else None,
                    owner_id=row.owner_id,
                )
            )
        return response


    def Retrieve(self, request, context):
        logger.info("Retrieve user_id=%s query=%r request_id=%s", request.user_id, request.query, _rid(context))
        if not _valid_user_id(request.user_id, context):
            return file_pb2.RetrieveResponse()
        query = request.query.strip()
        if not query:
            context.set_code(grpc.StatusCode.INVALID_ARGUMENT)
            context.set_details("query is required")
            return file_pb2.RetrieveResponse()
        if self.ingestor is None:
            context.set_code(grpc.StatusCode.UNIMPLEMENTED)
            context.set_details("file retrieval is not configured")
            return file_pb2.RetrieveResponse()

        limit = request.limit if request.limit > 0 else DEFAULT_RETRIEVE_LIMIT
        file_ids = list(request.file_ids) or None
        try:
            points = self.ingestor.search(query, request.user_id, file_ids, limit)
        except Exception as err:  # noqa: BLE001
            logger.exception("file retrieval failed (request_id=%s)", _rid(context))
            context.set_code(grpc.StatusCode.INTERNAL)
            context.set_details(f"retrieval failed: {err}")
            return file_pb2.RetrieveResponse()

        response = file_pb2.RetrieveResponse()
        for point in points:
            payload = point.payload or {}
            response.chunks.append(
                file_pb2.Chunk(
                    file_id=payload.get("file_id", ""),
                    chunk_id=str(point.id),
                    text=payload.get("text", ""),
                    score=float(point.score),
                )
            )
        return response


MAX_MESSAGE = 512 * 1024 * 1024


def serve(storage, repo, ingestor=None, port: int = PORT) -> grpc.Server:
    server = grpc.server(
        futures.ThreadPoolExecutor(max_workers=10),
        options=[
            ("grpc.max_send_message_length", MAX_MESSAGE),
            ("grpc.max_receive_message_length", MAX_MESSAGE),
        ],
    )
    file_pb2_grpc.add_FileServiceServicer_to_server(
        FileService(storage=storage, repo=repo, ingestor=ingestor), server
    )

    health_servicer = health.HealthServicer()
    health_pb2_grpc.add_HealthServicer_to_server(health_servicer, server)
    health_servicer.set(SERVICE_NAME, health_pb2.HealthCheckResponse.SERVING)

    service_names = (
        SERVICE_NAME,
        health.SERVICE_NAME,
        reflection.SERVICE_NAME,
    )
    reflection.enable_server_reflection(service_names, server)

    server.add_insecure_port(f"[::]:{port}")
    return server
