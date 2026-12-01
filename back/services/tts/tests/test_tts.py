import base64
import json
from concurrent import futures
from pathlib import Path
from unittest import mock

import grpc
import httpx
import pytest

from aurora.tts.v1 import tts_pb2, tts_pb2_grpc

import tts_service.kokoro as kokoro
from tts_service import cache as tts_cache
from tts_service.server import TTSService


class MemoryCache:
    """In-memory stand-in for the S3 cache used in tests."""

    def __init__(self):
        self.store = {}
        self.enabled = True

    def get(self, key):
        return self.store.get(key)

    def put(self, key, data):
        self.store[key] = data
        return True


@pytest.fixture(autouse=True)
def _hermetic_cache():
    """Each test gets a fresh in-memory cache so nothing touches S3 and a
    cached read in one test never leaks into the next."""
    with mock.patch.object(tts_cache, "AUDIO_CACHE", MemoryCache()):
        yield


class FakeKokoroTransport(httpx.MockTransport):
    """Mock the kokoro HTTP backend's POST /tts endpoint."""

    def __init__(self, audio: bytes = b"RIFFWAVE", status: int = 200):
        self._audio = audio
        self._status = status
        self.requests: list[httpx.Request] = []
        super().__init__(self._handler)

    def _handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if str(request.url).endswith("/tts") and request.method == "POST":
            if self._status != 200:
                return httpx.Response(self._status, text="kokoro error")
            return httpx.Response(
                200,
                json={
                    "audio": base64.b64encode(self._audio).decode("ascii"),
                    "sample_rate": 24000,
                    "format": "wav",
                    "voice": "af_sarah",
                },
            )
        return httpx.Response(404, text="unexpected")


def patch_kokoro(transport: FakeKokoroTransport):
    client = httpx.Client(transport=transport)

    def fake_post(url, files=None, data=None, timeout=None, **kw):
        json_data = kw.get("json") if "json" in kw else data
        return client.post(url, json=json_data, timeout=timeout)

    return mock.patch.multiple(kokoro.httpx, post=fake_post)


@pytest.fixture
def fake_audio(tmp_path: Path):
    wav = tmp_path / "mock.wav"
    wav.write_bytes(b"RIFF\x00\x00\x00\x00WAVEfmt \x10\x00\x00\x00")
    return str(wav)


@pytest.fixture
def grpc_channel():
    server = grpc.server(futures.ThreadPoolExecutor(max_workers=2))
    tts_pb2_grpc.add_TTSServiceServicer_to_server(TTSService(), server)
    port = server.add_insecure_port("[::]:0")
    server.start()
    channel = grpc.insecure_channel(f"localhost:{port}")
    yield channel
    channel.close()
    server.stop(0)


def test_synthesize_round_trip(grpc_channel, fake_audio: str):
    expected_audio = open(fake_audio, "rb").read()
    transport = FakeKokoroTransport(audio=expected_audio)
    with patch_kokoro(transport):
        stub = tts_pb2_grpc.TTSServiceStub(grpc_channel)
        resp = stub.Synthesize(
            tts_pb2.SynthesizeRequest(text="Hello"),
            timeout=10,
        )
    assert resp.audio == expected_audio
    assert resp.audio_path.startswith("tts-cache/tts/")
    assert len(transport.requests) == 1
    assert transport.requests[0].method == "POST"
    assert str(transport.requests[0].url).endswith("/tts")


def test_synthesize_uses_default_voice(grpc_channel):
    transport = FakeKokoroTransport()
    with patch_kokoro(transport):
        stub = tts_pb2_grpc.TTSServiceStub(grpc_channel)
        stub.Synthesize(tts_pb2.SynthesizeRequest(text="Hello"), timeout=10)
    payload = json.loads(transport.requests[0].content)
    assert payload == {"text": "Hello", "voice": "af_sarah"}


def test_synthesize_empty_text_invalid_argument(grpc_channel):
    stub = tts_pb2_grpc.TTSServiceStub(grpc_channel)
    with pytest.raises(grpc.RpcError) as excinfo:
        stub.Synthesize(tts_pb2.SynthesizeRequest(text=""), timeout=5)
    assert excinfo.value.code() == grpc.StatusCode.INVALID_ARGUMENT


def test_synthesize_kokoro_down_unavailable(grpc_channel):
    def boom(*a, **kw):
        raise httpx.ConnectError("connection refused")

    with mock.patch.multiple(kokoro.httpx, post=boom):
        stub = tts_pb2_grpc.TTSServiceStub(grpc_channel)
        with pytest.raises(grpc.RpcError) as excinfo:
            stub.Synthesize(tts_pb2.SynthesizeRequest(text="Hi"), timeout=5)
    assert excinfo.value.code() == grpc.StatusCode.UNAVAILABLE


def test_synthesize_kokoro_non200_unavailable(grpc_channel):
    transport = FakeKokoroTransport(status=502)
    with patch_kokoro(transport):
        stub = tts_pb2_grpc.TTSServiceStub(grpc_channel)
        with pytest.raises(grpc.RpcError) as excinfo:
            stub.Synthesize(tts_pb2.SynthesizeRequest(text="x"), timeout=5)
    assert excinfo.value.code() == grpc.StatusCode.UNAVAILABLE
    assert len(transport.requests) == 1


def test_bucket_path_reports_object_location():
    assert kokoro.bucket_path("tts/abc.wav") == "tts-cache/tts/abc.wav"


def test_cache_miss_stores_audio(grpc_channel, fake_audio: str):
    expected_audio = open(fake_audio, "rb").read()
    transport = FakeKokoroTransport(audio=expected_audio)
    with patch_kokoro(transport):
        stub = tts_pb2_grpc.TTSServiceStub(grpc_channel)
        resp = stub.Synthesize(tts_pb2.SynthesizeRequest(text="cache me"), timeout=10)
    key = tts_cache.cache_key("cache me", "af_sarah")
    assert resp.audio == expected_audio
    assert resp.audio_path == f"tts-cache/{key}"
    assert tts_cache.AUDIO_CACHE.store[key] == expected_audio
    assert tts_cache.AUDIO_CACHE.store[key] == resp.audio


def test_cache_hit_skips_kokoro(grpc_channel, fake_audio: str):
    expected_audio = open(fake_audio, "rb").read()
    key = tts_cache.cache_key("again", "af_sarah")
    tts_cache.AUDIO_CACHE.store[key] = expected_audio
    transport = FakeKokoroTransport(audio=b"neverbaked")
    with patch_kokoro(transport):
        stub = tts_pb2_grpc.TTSServiceStub(grpc_channel)
        resp = stub.Synthesize(tts_pb2.SynthesizeRequest(text="again"), timeout=10)
    assert resp.audio == expected_audio
    assert resp.audio_path == f"tts-cache/{key}"
    assert len(transport.requests) == 0  # kokoro never called


def test_cache_key_distinguishes_voice():
    base = tts_cache.cache_key("hello", "af_sarah")
    other = tts_cache.cache_key("hello", "af_bella")
    assert base != other
    assert tts_cache.cache_key("hello", "af_sarah") == base