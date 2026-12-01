import json
from concurrent import futures
from unittest import mock

import grpc
import httpx
import pytest

from aurora.stt.v1 import stt_pb2, stt_pb2_grpc

import stt_service.transcribe as transcribe_mod
from stt_service.server import STTService


class FakeWhisperTransport(httpx.MockTransport):
    """Mock whisper /api/whisper/transcribe endpoint."""

    def __init__(self, *, status: int = 200, payload: dict | None = None):
        self._status = status
        self._payload = payload
        self.requests: list[httpx.Request] = []
        super().__init__(self._handler)

    def _handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self._status != 200:
            return httpx.Response(self._status, text="whisper error")
        return httpx.Response(200, json=self._payload or {
            "object": "transcription",
            "language": "en",
            "segments": [
                {"start": 0.0, "end": 1.2, "text": "Hello world from the mock whisper server"},
            ],
        })


def patch_whisper(transport: FakeWhisperTransport):
    """Replaces transcribe_mod.httpx.post with one backed by the MockTransport."""

    client = httpx.Client(transport=transport)

    def fake_post(url, files=None, data=None, headers=None, timeout=None):
        return client.post(url, files=files, data=data, headers=headers, timeout=timeout)

    return mock.patch.object(transcribe_mod.httpx, "post", fake_post)


@pytest.fixture
def grpc_channel():
    server = grpc.server(futures.ThreadPoolExecutor(max_workers=2))
    stt_pb2_grpc.add_STTServiceServicer_to_server(STTService(), server)
    port = server.add_insecure_port("[::]:0")
    server.start()
    channel = grpc.insecure_channel(f"localhost:{port}")
    yield channel
    channel.close()
    server.stop(0)


def test_transcribe_round_trip(grpc_channel):
    transport = FakeWhisperTransport()
    with patch_whisper(transport):
        stub = stt_pb2_grpc.STTServiceStub(grpc_channel)
        resp = stub.Transcribe(stt_pb2.TranscribeRequest(
            audio=b"RIFF....WAVE....",
            filename="sample.wav",
            language="en",
        ))

    assert resp.text == "Hello world from the mock whisper server"
    assert resp.language == "en"
    assert resp.task == "transcribe"
    assert len(resp.segments) == 1
    assert resp.segments[0].start == pytest.approx(0.0)
    assert resp.segments[0].end == pytest.approx(1.2)

    assert len(transport.requests) == 1
    req = transport.requests[0]
    assert req.method == "POST"
    assert "/api/whisper/transcribe" in str(req.url)
    body = req.content.decode("utf-8", errors="ignore")
    assert "ggml-tiny" in body
    assert 'name="audio"' in body
    assert 'name="language"' in body and 'en' in body


def test_transcribe_default_language(grpc_channel):
    transport = FakeWhisperTransport()
    with patch_whisper(transport):
        stub = stt_pb2_grpc.STTServiceStub(grpc_channel)
        stub.Transcribe(stt_pb2.TranscribeRequest(
            audio=b"RIFF",
            filename="a.wav",
        ))
    req = transport.requests[0]
    body = req.content.decode("utf-8", errors="ignore")
    assert 'name="language"' in body and "en" in body


def test_transcribe_empty_audio_invalid_argument(grpc_channel):
    stub = stt_pb2_grpc.STTServiceStub(grpc_channel)
    with pytest.raises(grpc.RpcError) as excinfo:
        stub.Transcribe(stt_pb2.TranscribeRequest(audio=b""))
    assert excinfo.value.code() == grpc.StatusCode.INVALID_ARGUMENT


def test_transcribe_whisper_down_unavailable(grpc_channel):
    def boom(url, files=None, data=None, headers=None, timeout=None):
        raise httpx.TransportError("connection refused")

    with mock.patch.object(transcribe_mod.httpx, "post", boom):
        stub = stt_pb2_grpc.STTServiceStub(grpc_channel)
        with pytest.raises(grpc.RpcError) as excinfo:
            stub.Transcribe(stt_pb2.TranscribeRequest(audio=b"RIFF", language="en"))
    assert excinfo.value.code() == grpc.StatusCode.UNAVAILABLE


def test_transcribe_whisper_http_error_unavailable(grpc_channel):
    transport = FakeWhisperTransport(status=400)
    with patch_whisper(transport):
        stub = stt_pb2_grpc.STTServiceStub(grpc_channel)
        with pytest.raises(grpc.RpcError) as excinfo:
            stub.Transcribe(stt_pb2.TranscribeRequest(audio=b"RIFF", language="en"))
    assert excinfo.value.code() == grpc.StatusCode.UNAVAILABLE