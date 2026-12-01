"""gRPC surface for aurora.memory.v1.MemoryService.

Long-term personal memory: extraction, storage and retrieval. Memories are
embedded through the LLM gateway and stored in the Qdrant ``memories``
collection, scoped by ``owner_id`` so a caller only ever sees its own data
(goal §13 / §14 / §24).
"""

from __future__ import annotations

import logging
import os
import uuid
from concurrent import futures
from datetime import datetime, timezone

import grpc
from grpc_health.v1 import health, health_pb2, health_pb2_grpc
from grpc_reflection.v1alpha import reflection

from aurora.memory.v1 import memory_pb2, memory_pb2_grpc

logger = logging.getLogger("aurora-memory")

SERVICE_NAME = "aurora.memory.v1.MemoryService"
PORT = int(os.environ.get("MEMORY_PORT", "50057"))
DEFAULT_LIMIT = 5


def _rid(context) -> str:
    """Trace id injected by the gateway (x-request-id metadata)."""
    try:
        md = dict(context.invocation_metadata())
    except Exception:
        return ""
    return md.get("x-request-id", "")


def _valid_user_id(user_id: str, context) -> bool:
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


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class MemoryService(memory_pb2_grpc.MemoryServiceServicer):
    def __init__(self, embedder, store, extractor):
        self.embedder = embedder
        self.store = store
        self.extractor = extractor

    # ------------------------------------------------------------------ store
    def Store(self, request, context):
        logger.info("Store user_id=%s request_id=%s", request.user_id, _rid(context))
        if not _valid_user_id(request.user_id, context):
            return memory_pb2.StoreResponse()
        content = request.content.strip()
        if not content:
            context.set_code(grpc.StatusCode.INVALID_ARGUMENT)
            context.set_details("content is required")
            return memory_pb2.StoreResponse()

        try:
            vector = self.embedder.embed([content])[0]
        except grpc.RpcError as err:
            context.set_code(grpc.StatusCode.UNAVAILABLE)
            context.set_details(f"embedding failed: {err.details()}")
            return memory_pb2.StoreResponse()
        except Exception as err:  # noqa: BLE001
            logger.exception("embedding failed")
            context.set_code(grpc.StatusCode.INTERNAL)
            context.set_details(f"embedding failed: {err}")
            return memory_pb2.StoreResponse()

        point_id = str(uuid.uuid4())
        payload = {
            "content": content,
            "owner_id": request.user_id,
            "metadata": dict(request.metadata),
            "created_at": _now_iso(),
        }
        try:
            self.store.upsert(point_id, vector, payload)
        except Exception as err:  # noqa: BLE001
            logger.exception("memory upsert failed")
            context.set_code(grpc.StatusCode.INTERNAL)
            context.set_details(f"store failed: {err}")
            return memory_pb2.StoreResponse()

        return memory_pb2.StoreResponse(id=point_id)

    # ----------------------------------------------------------------- search
    def Search(self, request, context):
        logger.info("Search user_id=%s query=%r request_id=%s", request.user_id, request.query, _rid(context))
        if not _valid_user_id(request.user_id, context):
            return memory_pb2.SearchResponse()
        query = request.query.strip()
        if not query:
            context.set_code(grpc.StatusCode.INVALID_ARGUMENT)
            context.set_details("query is required")
            return memory_pb2.SearchResponse()

        limit = request.limit if request.limit > 0 else DEFAULT_LIMIT
        try:
            vector = self.embedder.embed([query])[0]
        except grpc.RpcError as err:
            context.set_code(grpc.StatusCode.UNAVAILABLE)
            context.set_details(f"embedding failed: {err.details()}")
            return memory_pb2.SearchResponse()
        except Exception as err:  # noqa: BLE001
            logger.exception("embedding failed")
            context.set_code(grpc.StatusCode.INTERNAL)
            context.set_details(f"embedding failed: {err}")
            return memory_pb2.SearchResponse()

        try:
            points = self.store.search(vector, request.user_id, limit)
        except Exception as err:  # noqa: BLE001
            logger.exception("memory search failed")
            context.set_code(grpc.StatusCode.INTERNAL)
            context.set_details(f"search failed: {err}")
            return memory_pb2.SearchResponse()

        response = memory_pb2.SearchResponse()
        for point in points:
            payload = point.payload or {}
            response.results.append(
                memory_pb2.SearchResult(
                    id=str(point.id),
                    content=payload.get("content", ""),
                    score=float(point.score),
                    metadata={k: str(v) for k, v in (payload.get("metadata") or {}).items()},
                )
            )
        return response

    # ---------------------------------------------------------------- extract
    def Extract(self, request, context):
        logger.info("Extract user_id=%s conversation_id=%s messages=%d request_id=%s", request.user_id, request.conversation_id, len(request.messages), _rid(context))
        if not _valid_user_id(request.user_id, context):
            return memory_pb2.ExtractResponse()
        texts = [
            m.content
            for m in request.messages
            if m.role == "user" and m.content.strip()
        ]
        if not texts:
            return memory_pb2.ExtractResponse()

        facts = self.extractor.extract(texts)
        if not facts:
            return memory_pb2.ExtractResponse()

        try:
            vectors = self.embedder.embed(facts)
        except Exception as err:  # noqa: BLE001
            logger.exception("extraction embedding failed")
            context.set_code(grpc.StatusCode.INTERNAL)
            context.set_details(f"embedding failed: {err}")
            return memory_pb2.ExtractResponse()

        ids: list[str] = []
        for fact, vector in zip(facts, vectors):
            point_id = str(uuid.uuid4())
            payload = {
                "content": fact,
                "owner_id": request.user_id,
                "metadata": {
                    "source": "user",
                    "conversation_id": request.conversation_id,
                },
                "created_at": _now_iso(),
            }
            try:
                self.store.upsert(point_id, vector, payload)
            except Exception as err:  # noqa: BLE001
                logger.exception("extraction upsert failed")
                context.set_code(grpc.StatusCode.INTERNAL)
                context.set_details(f"store failed: {err}")
                return memory_pb2.ExtractResponse()
            ids.append(point_id)

        return memory_pb2.ExtractResponse(ids=ids)


def serve(embedder, store, extractor, port: int = PORT) -> grpc.Server:
    server = grpc.server(
        futures.ThreadPoolExecutor(max_workers=10),
        options=[
            ("grpc.max_send_message_length", 512 * 1024 * 1024),
            ("grpc.max_receive_message_length", 512 * 1024 * 1024),
        ],
    )
    memory_pb2_grpc.add_MemoryServiceServicer_to_server(
        MemoryService(embedder=embedder, store=store, extractor=extractor), server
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
