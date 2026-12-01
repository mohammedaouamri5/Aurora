"""Kokoro ONNX synthesis backend.

Lazy Kokoro singleton plus a small voice registry so new voices can be
added at runtime by uploading a voices .npz (same format as `voices-v1.0.bin`).
"""

import io
import logging
import os
import threading
from pathlib import Path

import numpy as np

try:
    from kokoro_onnx import Kokoro
except ImportError:  # pragma: no cover - import guard for lint/test tooling
    Kokoro = None

log = logging.getLogger("kokoro-server")

MODEL_PATH = os.environ.get("KOKORO_MODEL_PATH", "/data/kokoro-v1.0.onnx")
VOICES_PATH = os.environ.get("KOKORO_VOICES_PATH", "/data/voices-v1.0.bin")
DATA_DIR = os.environ.get("KOKORO_DATA_DIR", "/data")
DEFAULT_VOICE = os.environ.get("DEFAULT_VOICE", "af_sarah")

_EXTRA_VOICES_FILE = Path(DATA_DIR) / "voices-extra.npz"

_EMBED_SHAPES = None
_API = None
_EXTRA = {}
_LOCK = threading.Lock()


class VoiceError(ValueError):
    """Raised when a requested voice is not in the registry."""


def _ensure_model() -> None:
    if Kokoro is None:
        raise RuntimeError("kokoro-onnx is not installed")
    if not Path(MODEL_PATH).exists():
        raise RuntimeError(f"kokoro model not found at {MODEL_PATH}")
    if not Path(VOICES_PATH).exists():
        raise RuntimeError(f"kokoro voices not found at {VOICES_PATH}")


def _embed_shapes() -> set[tuple[int, ...]]:
    """Shapes the base voices use, so only compatible extras are accepted."""
    global _EMBED_SHAPES
    if _EMBED_SHAPES is None:
        with np.load(VOICES_PATH) as base:
            _EMBED_SHAPES = {
                tuple(np.asarray(base[k]).shape)
                for k in base.files
                if np.asarray(base[k]).ndim >= 1
            }
    return _EMBED_SHAPES


def get_api() -> Kokoro:
    _ensure_model()
    global _API
    if _API is None:
        with _LOCK:
            if _API is None:
                _API = Kokoro(MODEL_PATH, VOICES_PATH)
    return _API


def _load_extras() -> None:
    global _EXTRA
    if _EXTRA_VOICES_FILE.exists():
        with np.load(_EXTRA_VOICES_FILE) as extra:
            _EXTRA = {k: np.asarray(extra[k]) for k in extra.files}


def _save_extras() -> None:
    _EXTRA_VOICES_FILE.parent.mkdir(parents=True, exist_ok=True)
    np.savez(_EXTRA_VOICES_FILE, **{k: v for k, v in _EXTRA.items()})


def voice_registry() -> dict[str, dict]:
    """All known voices: base + runtime additions.

    Returns {name: {"is_base": bool, "style": np.ndarray | None}}. Base
    voices are synthesised by name; additions are synthesised by embedding.
    """
    api = get_api()
    if not _EXTRA:
        _load_extras()
    out: dict[str, dict] = {}
    for name in api.get_voices():
        out[name] = {"is_base": True, "style": None}
    for name, style in _EXTRA.items():
        out[name] = {"is_base": False, "style": style}
    return out


def resolve_voice(api: Kokoro, voice: str):
    """Return a value safe to pass to create(): a base name or an embedding."""
    add = _EXTRA.get(voice)
    if add is not None:
        return add
    if voice in api.voices:
        return voice
    raise VoiceError(
        f"voice '{voice}' not found (available: {', '.join(sorted(api.get_voices()))})"
    )


def synthesize(text: str, voice: str = DEFAULT_VOICE, speed: float = 1.0) -> tuple[np.ndarray, int]:
    if not text or not text.strip():
        raise VoiceError("text must not be empty")
    api = get_api()
    return api.create(text, voice=resolve_voice(api, voice), speed=speed, lang="en-us")


async def stream(text: str, voice: str = DEFAULT_VOICE, speed: float = 1.0):
    """Yield (samples, sample_rate) per synthesized chunk."""
    if not text or not text.strip():
        raise VoiceError("text must not be empty")
    api = get_api()
    style = resolve_voice(api, voice)
    create_stream = getattr(api, "create_stream", None)
    if create_stream is not None:
        async for samples, sr in create_stream(text, voice=style, speed=speed, lang="en-us"):
            yield samples, sr
    else:
        samples, sr = api.create(text, voice=style, speed=speed, lang="en-us")
        yield samples, sr


def add_voices(npz_bytes: bytes, voice_id: str | None = None) -> list[str]:
    """Merge voices from an uploaded .npz into the registry and persist."""
    try:
        data = np.load(io.BytesIO(npz_bytes), allow_pickle=False)
    except Exception as exc:
        raise VoiceError(f"not a valid voices .npz file: {exc}") from exc
    allowed = _embed_shapes()
    api = get_api()
    added: list[str] = []
    for name in data.files:
        if voice_id and name != voice_id:
            continue
        style = np.asarray(data[name])
        if style.ndim < 1 or tuple(style.shape) not in allowed:
            raise VoiceError(
                f"voice '{name}' shape {style.shape} is not compatible "
                f"with the base voices {sorted(allowed)}"
            )
        if name in api.voices or name in _EXTRA:
            continue
        _EXTRA[name] = style
        added.append(name)
    if not added:
        raise VoiceError("no new voices found in the uploaded file")
    _save_extras()
    return added


def reset_extra() -> None:
    """Drop runtime-added voices (used by tests)."""
    _EXTRA.clear()
    if _EXTRA_VOICES_FILE.exists():
        _EXTRA_VOICES_FILE.unlink()