"""S3-backed TTS audio cache (served by Garage in dev).

Synthesized audio is stored in the bucket keyed by a stable hash of the
synthesis input (text + voice + speed), so requesting the same text twice
returns the stored object instead of re-running kokoro.
"""

from __future__ import annotations

import hashlib
import io
import logging
import os

from minio import Minio
from minio.error import S3Error

log = logging.getLogger("aurora-tts-cache")

S3_ENDPOINT = os.environ.get("S3_ENDPOINT", "localhost:3900")
S3_ACCESS_KEY = os.environ.get("S3_ACCESS_KEY", "GKauroradevaccesskey00001")
S3_SECRET_KEY = os.environ.get(
    "S3_SECRET_KEY",
    "auroradevsecretkey00000000000000000000000000000000000000000000000000001",
)
S3_API_USE_SSL = os.environ.get("S3_API_USE_SSL", "0").lower() in ("1", "true", "yes")
TTS_CACHE_BUCKET = os.environ.get("TTS_CACHE_BUCKET", "tts-cache")
TTS_CACHE_ENABLED = os.environ.get("TTS_CACHE_ENABLED", "1").lower() not in (
    "0",
    "false",
    "no",
)

_object_prefix = "tts"
_content_type = "audio/wav"


def cache_key(text: str, voice: str, speed: float = 1.0) -> str:
    """Stable object name for a synthesis input: tts/<sha256>.<ext>."""
    digest = hashlib.sha256(f"{voice}\n{speed}\n{text}".encode("utf-8")).hexdigest()
    return f"{_object_prefix}/{digest}.wav"


class TTSAudioCache:
    """S3 wrapper for the TTS audio bucket (best-effort)."""

    def __init__(self, enabled: bool = TTS_CACHE_ENABLED):
        self.enabled = enabled
        self._s3: Minio | None = None
        self._ready = False

    def get(self, object_name: str) -> bytes | None:
        """Return cached audio bytes, or None when absent/unavailable."""
        if not self.enabled:
            return None
        try:
            resp = self._client().get_object(TTS_CACHE_BUCKET, object_name)
            data = resp.read()
            resp.close()
            resp.release_conn()
            return data or None
        except S3Error:
            return None
        except Exception as exc:  # cache must never break synthesis
            log.warning("cache get failed for %s: %s", object_name, exc)
            return None

    def put(self, object_name: str, data: bytes) -> bool:
        """Store audio in the bucket. Returns False when the cache is off or
        object storage is unreachable (synthesis continues regardless)."""
        if not self.enabled:
            return False
        try:
            self._client().put_object(
                TTS_CACHE_BUCKET,
                object_name,
                io.BytesIO(data),
                len(data),
                content_type=_content_type,
            )
            return True
        except Exception as exc:
            log.warning("cache put failed for %s: %s", object_name, exc)
            return False

    def _client(self) -> Minio:
        if self._s3 is None:
            self._s3 = Minio(
                S3_ENDPOINT,
                access_key=S3_ACCESS_KEY,
                secret_key=S3_SECRET_KEY,
                secure=S3_API_USE_SSL,
            )
            self._ensure_bucket()
        return self._s3

    def _ensure_bucket(self) -> None:
        if self._ready:
            return
        if not self._s3.bucket_exists(TTS_CACHE_BUCKET):
            self._s3.make_bucket(TTS_CACHE_BUCKET)
        self._ready = True


# Process-wide cache instance (lazy S3 client).
AUDIO_CACHE = TTSAudioCache()