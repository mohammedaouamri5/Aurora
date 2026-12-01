import os

import httpx

WHISPER_URL = os.environ.get("WHISPER_URL", "http://localhost:8888")
MODEL = os.environ.get("WHISPER_MODEL", "ggml-tiny")
DEFAULT_LANGUAGE = os.environ.get("WHISPER_LANGUAGE", "en")

_TRANSCRIBE_PATH = "/api/whisper/transcribe"


class TranscribeError(Exception):
    """Raised when the whisper server fails to transcribe audio."""


def transcribe(audio: bytes, filename: str = "audio", language: str | None = None) -> dict:
    """POST audio to the go-whisper server for transcription.

    go-whisper's REST API (base ``/api/whisper``) takes a multipart form
    with an ``audio`` file part and a required ``model`` field, and
    returns ``{object, language, segments:[{start, end, text, speaker}]}``.
    The top-level ``text`` is assembled from the segments when absent.
    """
    files = {"audio": (filename, audio)}
    data = {
        "model": MODEL,
        "filename": filename,
        "language": language or DEFAULT_LANGUAGE,
    }

    try:
        resp = httpx.post(
            f"{WHISPER_URL}{_TRANSCRIBE_PATH}",
            files=files,
            data=data,
            headers={"Accept": "application/json"},
            timeout=60.0,
        )
    except httpx.HTTPError as exc:
        raise TranscribeError(f"whisper server unreachable: {exc}") from exc

    if resp.status_code != 200:
        raise TranscribeError(f"whisper returned HTTP {resp.status_code}: {resp.text}")

    try:
        payload = resp.json()
    except ValueError as exc:
        raise TranscribeError(f"whisper returned non-JSON body: {resp.text[:200]}") from exc

    segments = payload.get("segments") or []
    text = payload.get("text")
    if not text:
        text = "".join(seg.get("text", "") for seg in segments).strip()

    return {
        "task": payload.get("task", "transcribe"),
        "language": payload.get("language") or language or DEFAULT_LANGUAGE,
        "text": text,
        "segments": segments,
    }
