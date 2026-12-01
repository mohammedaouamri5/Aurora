import contextlib
from concurrent import futures
from datetime import datetime, timezone

import grpc
import pytest

from aurora.file.v1 import file_pb2, file_pb2_grpc

from file_service.ingest import Ingestor, chunk_text, extract_text
from file_service.repo import DuplicateFile, FileRow
from file_service.server import FileService
from file_service.storage import file_md5_uuid
from file_service.vectors import point_id

OWNER = "18d1b57a-d4cd-4d50-879d-b9a3a6754bdc"
OTHER = "f47ac10b-58cc-4372-a567-0e02b2c3d479"


class FakeStorage:
    def __init__(self):
        self.objects = {}

    def ensure_bucket(self):
        pass

    def put(self, object_name, data, content_type=""):
        self.objects[object_name] = (data, content_type)


class FakeRepo:
    def __init__(self):
        self.rows = {}

    def file_exists(self, file_id):
        return file_id in self.rows

    def created_at(self, file_id):
        return self.rows[file_id].created_at

    def insert_file(self, file_id, owner_id, file_name):
        if file_id in self.rows:
            raise DuplicateFile(file_id)
        created = datetime.now(timezone.utc)
        self.rows[file_id] = FileRow(
            file_id=file_id,
            owner_id=owner_id,
            file_name=file_name,
            metadata="",
            created_at=created,
        )
        return created

    def list_files(self, owner_id):
        return [r for r in self.rows.values() if r.owner_id == owner_id]


@contextlib.contextmanager
def running_server(storage, repo, ingestor=None):
    server = grpc.server(futures.ThreadPoolExecutor(max_workers=2))
    file_pb2_grpc.add_FileServiceServicer_to_server(
        FileService(storage=storage, repo=repo, ingestor=ingestor), server
    )
    port = server.add_insecure_port("[::]:0")
    server.start()
    channel = grpc.insecure_channel(f"localhost:{port}")
    try:
        yield channel
    finally:
        channel.close()
        server.stop(0)


def test_file_md5_uuid_is_byte_exact():
    assert file_md5_uuid(b"Hello World") == "b10a8db1-64e0-4541-a5b7-a99be72e3fe5"
    assert file_md5_uuid(b"") == "d41d8cd9-8f00-4204-a980-0998ecf8427e"


def test_file_md5_uuid_salts_with_owner():
    assert file_md5_uuid(b"Hello World", OWNER) != file_md5_uuid(b"Hello World")
    assert file_md5_uuid(b"a", OWNER) != file_md5_uuid(b"a", OTHER)


def test_upload_puts_object_and_returns_deterministic_id():
    storage, repo = FakeStorage(), FakeRepo()
    with running_server(storage, repo) as channel:
        stub = file_pb2_grpc.FileServiceStub(channel)
        resp = stub.Upload(
            file_pb2.UploadRequest(
                file_name="notes.txt",
                content=b"Hello World",
                user_id=OWNER,
                content_type="text/plain",
            )
        )

    assert resp.file_id.value == file_md5_uuid(b"Hello World", OWNER)
    assert resp.file_name == "notes.txt"
    assert resp.created_at.seconds > 0
    assert storage.objects[resp.file_id.value] == (b"Hello World", "text/plain")
    assert list(repo.rows) == [resp.file_id.value]
    assert repo.rows[resp.file_id.value].owner_id == OWNER


def test_upload_is_deduplicated():
    storage, repo = FakeStorage(), FakeRepo()
    with running_server(storage, repo) as channel:
        stub = file_pb2_grpc.FileServiceStub(channel)
        first = stub.Upload(
            file_pb2.UploadRequest(
                file_name="notes.txt", content=b"Hello World", user_id=OWNER
            )
        )
        second = stub.Upload(
            file_pb2.UploadRequest(
                file_name="notes.txt", content=b"Hello World", user_id=OWNER
            )
        )

    assert first.file_id.value == second.file_id.value
    assert len(storage.objects) == 1
    assert len(repo.rows) == 1


def test_upload_tolerates_insert_race():
    class RacingRepo(FakeRepo):
        def file_exists(self, file_id):
            return False

        def insert_file(self, file_id, owner_id, file_name):
            raise DuplicateFile(file_id)

    storage, repo = FakeStorage(), RacingRepo()
    rid = file_md5_uuid(b"Hello World", OWNER)
    repo.rows[rid] = FileRow(
        file_id=rid,
        owner_id=OWNER,
        file_name="notes.txt",
        metadata="",
        created_at=datetime.now(timezone.utc),
    )
    with running_server(storage, repo) as channel:
        stub = file_pb2_grpc.FileServiceStub(channel)
        resp = stub.Upload(
            file_pb2.UploadRequest(
                file_name="notes.txt", content=b"Hello World", user_id=OWNER
            )
        )

    assert resp.file_id.value == rid
    assert resp.created_at.seconds > 0


def test_upload_empty_user_id_invalid_argument():
    with running_server(FakeStorage(), FakeRepo()) as channel:
        stub = file_pb2_grpc.FileServiceStub(channel)
        with pytest.raises(grpc.RpcError) as excinfo:
            stub.Upload(file_pb2.UploadRequest(file_name="a.txt", content=b"x"))
    assert excinfo.value.code() == grpc.StatusCode.INVALID_ARGUMENT


def test_upload_bad_user_id_invalid_argument():
    with running_server(FakeStorage(), FakeRepo()) as channel:
        stub = file_pb2_grpc.FileServiceStub(channel)
        with pytest.raises(grpc.RpcError) as excinfo:
            stub.Upload(
                file_pb2.UploadRequest(
                    file_name="a.txt", content=b"x", user_id="not-a-uuid"
                )
            )
    assert excinfo.value.code() == grpc.StatusCode.INVALID_ARGUMENT


def test_upload_missing_file_name_invalid_argument():
    with running_server(FakeStorage(), FakeRepo()) as channel:
        stub = file_pb2_grpc.FileServiceStub(channel)
        with pytest.raises(grpc.RpcError) as excinfo:
            stub.Upload(file_pb2.UploadRequest(content=b"x", user_id=OWNER))
    assert excinfo.value.code() == grpc.StatusCode.INVALID_ARGUMENT


def test_list_returns_only_owner_rows():
    storage, repo = FakeStorage(), FakeRepo()
    with running_server(storage, repo) as channel:
        stub = file_pb2_grpc.FileServiceStub(channel)
        stub.Upload(
            file_pb2.UploadRequest(file_name="a.txt", content=b"a", user_id=OWNER)
        )
        stub.Upload(
            file_pb2.UploadRequest(file_name="b.txt", content=b"b", user_id=OTHER)
        )
        resp = stub.List(file_pb2.ListFilesRequest(user_id=OWNER))

    assert len(resp.files) == 1
    info = resp.files[0]
    assert info.file_name == "a.txt"
    assert info.owner_id == OWNER
    assert info.file_id.value == file_md5_uuid(b"a", OWNER)
    assert info.created_at.seconds > 0


def test_list_empty_user_id_invalid_argument():
    with running_server(FakeStorage(), FakeRepo()) as channel:
        stub = file_pb2_grpc.FileServiceStub(channel)
        with pytest.raises(grpc.RpcError) as excinfo:
            stub.List(file_pb2.ListFilesRequest(user_id=""))
    assert excinfo.value.code() == grpc.StatusCode.INVALID_ARGUMENT


class FakeStore:
    def __init__(self):
        self.points = {}

    def upsert_many(self, file_id, owner_id, chunks, vectors):
        for i, (chunk, vector) in enumerate(zip(chunks, vectors)):
            self.points[point_id(file_id, i)] = {
                "file_id": file_id,
                "owner_id": owner_id,
                "text": chunk,
            }


class FakeIngestor:
    def __init__(self):
        self.calls = []

    def ingest(self, file_id, owner_id, file_name, content_type, content):
        self.calls.append((file_id, owner_id, file_name, content))
        return 1

    def search(self, query, owner_id, file_ids, limit):
        class Point:
            def __init__(self, pid, score, payload):
                self.id = pid
                self.score = score
                self.payload = payload

        hits = [
            Point("c1", 0.8, {"file_id": "f1", "owner_id": owner_id, "text": "hello"})
        ]
        if file_ids:
            hits = [h for h in hits if h.payload["file_id"] in file_ids]
        return hits[:limit]


def test_upload_runs_ingestion_once():
    storage, repo, ingestor = FakeStorage(), FakeRepo(), FakeIngestor()
    with running_server(storage, repo, ingestor) as channel:
        stub = file_pb2_grpc.FileServiceStub(channel)
        stub.Upload(
            file_pb2.UploadRequest(
                file_name="notes.txt", content=b"hello world", user_id=OWNER
            )
        )
        # Re-upload is deduplicated and must not re-ingest.
        stub.Upload(
            file_pb2.UploadRequest(
                file_name="notes.txt", content=b"hello world", user_id=OWNER
            )
        )
    assert len(ingestor.calls) == 1
    _, owner, name, content = ingestor.calls[0]
    assert owner == OWNER and name == "notes.txt" and content == b"hello world"


def test_upload_survives_ingestion_failure():
    class BoomIngestor(FakeIngestor):
        def ingest(self, *args, **kwargs):
            raise RuntimeError("embedding down")

    storage, repo = FakeStorage(), FakeRepo()
    with running_server(storage, repo, BoomIngestor()) as channel:
        stub = file_pb2_grpc.FileServiceStub(channel)
        resp = stub.Upload(
            file_pb2.UploadRequest(
                file_name="notes.txt", content=b"hello", user_id=OWNER
            )
        )
    assert resp.file_id.value == file_md5_uuid(b"hello", OWNER)


def test_retrieve_returns_chunks_and_validates():
    with running_server(FakeStorage(), FakeRepo(), FakeIngestor()) as channel:
        stub = file_pb2_grpc.FileServiceStub(channel)
        resp = stub.Retrieve(
            file_pb2.RetrieveRequest(user_id=OWNER, query="what is this?")
        )
        assert len(resp.chunks) == 1
        assert resp.chunks[0].text == "hello"
        assert resp.chunks[0].file_id == "f1"

        with pytest.raises(grpc.RpcError) as e1:
            stub.Retrieve(file_pb2.RetrieveRequest(user_id="", query="x"))
        assert e1.value.code() == grpc.StatusCode.INVALID_ARGUMENT

        with pytest.raises(grpc.RpcError) as e2:
            stub.Retrieve(file_pb2.RetrieveRequest(user_id=OWNER, query="  "))
        assert e2.value.code() == grpc.StatusCode.INVALID_ARGUMENT


def test_retrieve_without_ingestor_is_unimplemented():
    with running_server(FakeStorage(), FakeRepo()) as channel:
        stub = file_pb2_grpc.FileServiceStub(channel)
        with pytest.raises(grpc.RpcError) as excinfo:
            stub.Retrieve(file_pb2.RetrieveRequest(user_id=OWNER, query="x"))
    assert excinfo.value.code() == grpc.StatusCode.UNIMPLEMENTED


def test_chunk_text_overlaps_and_covers():
    text = "a" * 2500
    chunks = chunk_text(text, size=1000, overlap=100)
    assert len(chunks) == 3
    assert all(len(c) <= 1000 for c in chunks)


def test_extract_text_plain_and_unknown():
    assert extract_text("a.txt", "text/plain", b"hello") == "hello"
    assert extract_text("a.bin", "", b"\x00\x01") != ""


def test_ingestor_end_to_end_with_fakes():
    class Embedder:
        def embed(self, texts):
            return [[float(len(t))] * 3 for t in texts]

    store = FakeStore()
    ingestor = Ingestor(embedder=Embedder(), store=store, chunk_size=5, overlap=0)
    count = ingestor.ingest("f1", OWNER, "a.txt", "text/plain", b"abcdefghij")
    assert count == 2
    assert len(store.points) == 2
    assert all(p["owner_id"] == OWNER for p in store.points.values())

