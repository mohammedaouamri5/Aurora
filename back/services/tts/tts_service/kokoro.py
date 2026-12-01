import base64
import os

import httpx

from . import cache as tts_cache

KOKORO_TTS_URL = os.environ.get("KOKORO_TTS_URL", "http://localhost:8006")
DEFAULT_VOICE = os.environ.get("KOKORO_DEFAULT_VOICE", "af_sarah")


class KokoroError(Exception):
    """Raised when the kokoro TTS backend fails."""


def synthesize(text: str, voice: str | None = None) -> tuple[bytes, str, str]:
    """Synthesize text via the kokoro HTTP backend.

    Audio lives in the S3 bucket (Garage in dev) only — never on the local
    filesystem. It is stored under a stable key derived from the input, so a
    request for the same text + voice returns the stored object without
    re-synthesizing.

    Returns (wav bytes, phonetics, audio path). Phonetics are not exposed by
    the backend, so an empty string is returned (kept for the gRPC contract).
    The audio path is always the S3 object name (bucket/key).
    """
    effective_voice = voice or DEFAULT_VOICE
    key = tts_cache.cache_key(text, effective_voice)

    hit = tts_cache.AUDIO_CACHE.get(key)
    if hit is not None:
        return hit, "", bucket_path(key)

    payload = {"text": text, "voice": effective_voice}
    try:
        resp = httpx.post(f"{KOKORO_TTS_URL}/tts", json=payload, timeout=300.0)
    except httpx.HTTPError as exc:
        raise KokoroError(f"kokoro unreachable: {exc}") from exc
    if resp.status_code != 200:
        raise KokoroError(f"kokoro returned HTTP {resp.status_code}: {resp.text[:200]}")
    try:
        body = resp.json()
    except ValueError as exc:
        raise KokoroError(f"kokoro returned non-JSON: {resp.text[:200]}") from exc
    audio_b64 = body.get("audio", "")
    if not audio_b64:
        raise KokoroError("kokoro returned no audio")
    try:
        audio = base64.b64decode(audio_b64)
    except ValueError as exc:
        raise KokoroError("kokoro returned invalid base64 audio") from exc

    tts_cache.AUDIO_CACHE.put(key, audio)
    return audio, "", bucket_path(key)


def bucket_path(key: str) -> str:
    """Object location reported in audio_path: <bucket>/<key>."""
    return f"{tts_cache.TTS_CACHE_BUCKET}/{key}"