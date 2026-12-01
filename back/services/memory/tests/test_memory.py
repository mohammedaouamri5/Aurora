import contextlib
from concurrent import futures

import grpc
import pytest
from grpc_health.v1 import health, health_pb2, health_pb2_grpc

from aurora.common.v1 import common_pb2
from aurora.memory.v1 import memory_pb2, memory_pb2_grpc

from memory_service.extract import parse_facts
from memory_service.server import SERVICE_NAME, MemoryService

OWNER = "18d1b57a-d4cd-4d50-879d-b9a3a6754bdc"
OTHER = "f47ac10b-58cc-4372-a567-0e02b2c3d479"


class FakeEmbedder:
    def embed(self, texts):
        return [[float(len(t)), 1.0, 0.5] for t in texts]


class FakeStore:
    def __init__(self):
        self.points = {}

    def upsert(self, point_id, vector, payload):
        self.points[point_id] = {"vector": vector, "payload": payload}

    def search(self, vector, owner_id, limit):
        class Point:
            def __init__(self, pid, score, payload):
                self.id = pid
                self.score = score
                self.payload = payload

        hits = [
            Point(pid, 0.9, p["payload"])
            for pid, p in self.points.items()
            if p["payload"]["owner_id"] == owner_id
        ]
        return hits[:limit]


class FakeExtractor:
    def __init__(self, facts):
        self.facts = facts
        self.seen = None

    def extract(self, texts):
        self.seen = texts
        return self.facts


@contextlib.contextmanager
def running_server(embedder=None, store=None, extractor=None):
    embedder = embedder or FakeEmbedder()
    store = store or FakeStore()
    extractor = extractor or FakeExtractor([])
    server = grpc.server(futures.ThreadPoolExecutor(max_workers=2))
    memory_pb2_grpc.add_MemoryServiceServicer_to_server(
        MemoryService(embedder=embedder, store=store, extractor=extractor), server
    )
    health_servicer = health.HealthServicer()
    health_pb2_grpc.add_HealthServicer_to_server(health_servicer, server)
    health_servicer.set(SERVICE_NAME, health_pb2.HealthCheckResponse.SERVING)
    port = server.add_insecure_port("[::]:0")
    server.start()
    channel = grpc.insecure_channel(f"localhost:{port}")
    try:
        yield channel, store
    finally:
        channel.close()
        server.stop(0)


def test_health_is_serving():
    with running_server() as (channel, _):
        stub = health_pb2_grpc.HealthStub(channel)
        resp = stub.Check(health_pb2.HealthCheckRequest(service=SERVICE_NAME))
    assert resp.status == health_pb2.HealthCheckResponse.SERVING


def test_parse_facts_handles_fences_and_garbage():
    assert parse_facts('```json\n["a", "b"]\n```') == ["a", "b"]
    assert parse_facts("not json") == []
    assert parse_facts('{"a":1}') == []
    assert parse_facts('["x", 3, "  "]') == ["x"]


def test_store_embeds_and_returns_id():
    with running_server() as (channel, store):
        stub = memory_pb2_grpc.MemoryServiceStub(channel)
        resp = stub.Store(
            memory_pb2.StoreRequest(
                content="The user lives in Cairo",
                user_id=OWNER,
                metadata={"kind": "location"},
            )
        )
    assert resp.id
    stored = store.points[resp.id]
    assert stored["payload"]["owner_id"] == OWNER
    assert stored["payload"]["content"] == "The user lives in Cairo"
    assert stored["payload"]["metadata"] == {"kind": "location"}


def test_store_requires_valid_user_and_content():
    with running_server() as (channel, _):
        stub = memory_pb2_grpc.MemoryServiceStub(channel)
        with pytest.raises(grpc.RpcError) as e1:
            stub.Store(memory_pb2.StoreRequest(content="x", user_id=""))
        assert e1.value.code() == grpc.StatusCode.INVALID_ARGUMENT
        with pytest.raises(grpc.RpcError) as e2:
            stub.Store(memory_pb2.StoreRequest(content="x", user_id="nope"))
        assert e2.value.code() == grpc.StatusCode.INVALID_ARGUMENT
        with pytest.raises(grpc.RpcError) as e3:
            stub.Store(memory_pb2.StoreRequest(content="  ", user_id=OWNER))
        assert e3.value.code() == grpc.StatusCode.INVALID_ARGUMENT


def test_search_only_returns_owner_memories():
    with running_server() as (channel, store):
        stub = memory_pb2_grpc.MemoryServiceStub(channel)
        stub.Store(memory_pb2.StoreRequest(content="mine", user_id=OWNER))
        stub.Store(memory_pb2.StoreRequest(content="theirs", user_id=OTHER))
        resp = stub.Search(
            memory_pb2.SearchRequest(query="anything", limit=5, user_id=OWNER)
        )
    assert len(resp.results) == 1
    assert resp.results[0].content == "mine"


def test_extract_stores_facts_from_user_messages():
    extractor = FakeExtractor(["The user is learning Go", "The user likes tea"])
    with running_server(extractor=extractor) as (channel, store):
        stub = memory_pb2_grpc.MemoryServiceStub(channel)
        resp = stub.Extract(
            memory_pb2.ExtractRequest(
                user_id=OWNER,
                conversation_id="c1",
                messages=[
                    common_pb2.Message(role="user", content="hi"),
                    common_pb2.Message(role="assistant", content="ignore me"),
                    common_pb2.Message(role="user", content="I am learning Go and like tea"),
                ],
            )
        )
    assert len(resp.ids) == 2
    assert extractor.seen == ["hi", "I am learning Go and like tea"]
    assert set(p["payload"]["content"] for p in store.points.values()) == {
        "The user is learning Go",
        "The user likes tea",
    }
    assert all(
        p["payload"]["metadata"]["conversation_id"] == "c1"
        for p in store.points.values()
    )


def test_extract_without_user_messages_is_noop():
    extractor = FakeExtractor(["should not be used"])
    with running_server(extractor=extractor) as (channel, _):
        stub = memory_pb2_grpc.MemoryServiceStub(channel)
        resp = stub.Extract(
            memory_pb2.ExtractRequest(
                user_id=OWNER,
                messages=[common_pb2.Message(role="assistant", content="hi")],
            )
        )
    assert list(resp.ids) == []
    assert extractor.seen is None
