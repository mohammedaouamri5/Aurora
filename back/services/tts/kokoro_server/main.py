"""Aurora kokoro TTS backend: the 4 HTTP endpoints the app talks to.

POST /tts          synthesize the whole text -> base64 wav (JSON)
POST /tts/stream   synthesize streaming -> SSE events
GET  /voices       list available voices
POST /voices       add a voice from an uploaded .npz
GET  /health       infra health check (not part of the app contract)
"""

import base64
import io
import json
import logging

import numpy as np
import soundfile as sf
from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

try:
    from . import model
except ImportError:
    import model

log = logging.getLogger("kokoro-server")

app = FastAPI(title="Aurora kokoro TTS", docs_url=None, redoc_url=None)

MAX_TEXT_LEN = 5000


class TTSRequest(BaseModel):
    text: str = Field(..., description="text to synthesize")
    voice: str | None = Field(None, description="voice id, defaults to the server default")
    speed: float = Field(1.0, ge=0.5, le=2.0)


def _wav_bytes(samples: np.ndarray, sample_rate: int) -> bytes:
    buf = io.BytesIO()
    sf.write(buf, samples, sample_rate, format="WAV")
    return buf.getvalue()


def _check(request: TTSRequest) -> None:
    if not request.text or not request.text.strip():
        raise HTTPException(status_code=400, detail="text must not be empty")
    if len(request.text) > MAX_TEXT_LEN:
        raise HTTPException(status_code=400, detail=f"text too long (max {MAX_TEXT_LEN} chars)")


@app.get("/health")
def health() -> dict:
    return {"status": "ok", "voice": model.DEFAULT_VOICE}


@app.get("/voices")
def list_voices() -> dict:
    registry = model.voice_registry()
    return {
        "voices": [
            {
                "id": name,
                "language": "en-us",
                "default": name == model.DEFAULT_VOICE,
                "added": not info["is_base"],
            }
            for name, info in sorted(registry.items())
        ],
        "default_voice": model.DEFAULT_VOICE,
    }


@app.post("/voices")
async def add_voice(file: UploadFile = File(...), voice_id: str | None = Form(None)) -> dict:
    try:
        added = model.add_voices(await file.read(), voice_id=voice_id)
    except model.VoiceError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        log.exception("failed to add voices")
        raise HTTPException(status_code=500, detail=f"failed to load voices: {exc}") from exc
    return {"added": added, "total": len(model.voice_registry())}


@app.post("/tts")
def synthesize(request: TTSRequest) -> dict:
    _check(request)
    voice = request.voice or model.DEFAULT_VOICE
    try:
        samples, sample_rate = model.synthesize(request.text, voice=voice, speed=request.speed)
    except model.VoiceError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        log.exception("tts failed for text_len=%d voice=%s", len(request.text), voice)
        raise HTTPException(status_code=500, detail=f"synthesis failed: {exc}") from exc
    wav = _wav_bytes(samples, sample_rate)
    return {
        "audio": base64.b64encode(wav).decode("ascii"),
        "sample_rate": sample_rate,
        "format": "wav",
        "voice": voice,
    }


@app.post("/tts/stream")
async def synthesize_stream(request: TTSRequest) -> StreamingResponse:
    _check(request)
    voice = request.voice or model.DEFAULT_VOICE

    async def events():
        count = 0
        try:
            async for samples, sample_rate in model.stream(
                request.text, voice=voice, speed=request.speed
            ):
                wav = _wav_bytes(samples, sample_rate)
                payload = json.dumps(
                    {
                        "index": count,
                        "audio": base64.b64encode(wav).decode("ascii"),
                        "sample_rate": sample_rate,
                        "format": "wav",
                    }
                )
                yield f"event: audio\ndata: {payload}\n\n"
                count += 1
            yield f"event: done\ndata: {json.dumps({'chunks': count})}\n\n"
        except model.VoiceError as exc:
            yield f"event: error\ndata: {json.dumps({'error': str(exc)})}\n\n"
        except Exception as exc:
            log.exception("tts stream failed for text_len=%d voice=%s", len(request.text), voice)
            yield f"event: error\ndata: {json.dumps({'error': f'synthesis failed: {exc}'})}\n\n"

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.middleware("http")
async def log_requests(request, call_next):
    if request.url.path not in ("/health",):
        log.info("%s %s", request.method, request.url.path)
    return await call_next(request)