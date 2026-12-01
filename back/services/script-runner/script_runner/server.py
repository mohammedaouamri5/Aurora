"""HTTP API for script execution."""
from __future__ import annotations

import logging
import os
import tempfile
import uuid
from typing import List, Optional

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from . import runner, s3

log = logging.getLogger("aurora-script-runner")
app = FastAPI(title="Aurora script runner", docs_url=None, redoc_url=None)


class RunScriptRequest(BaseModel):
    s3_key: Optional[str] = Field(None, description="S3 object key for script")
    s3_url: Optional[str] = Field(None, description="S3 URL (alternative to s3_key)")
    script_content: Optional[str] = Field(None, description="Inline script content (alternative to s3)")
    runtime: str = Field("auto", description="python|go|bash|binary|auto")
    args: List[str] = Field(default_factory=list)
    stdin: Optional[str] = None
    timeout_seconds: int = Field(30, ge=1, le=120)
    env: Optional[dict] = None
    bucket: str = Field(default="scripts")


class RunScriptResponse(BaseModel):
    stdout: str
    stderr: str
    exit_code: int
    duration_ms: int
    killed: bool
    script_path: Optional[str] = None


@app.get("/health")
def health() -> dict:
    return {"status": "ok"}


@app.post("/run", response_model=RunScriptResponse)
def run_script(req: RunScriptRequest) -> RunScriptResponse:
    script_path = None
    try:
        # Get script content
        if req.script_content:
            # Write inline content to temp file
            fd, script_path = tempfile.mkstemp(prefix="script_", suffix=".tmp")
            os.write(fd, req.script_content.encode("utf-8"))
            os.close(fd)
        elif req.s3_key:
            script_path = s3.download_script(req.s3_key, bucket=req.bucket)
        elif req.s3_url:
            # Try to extract key from URL - simple parsing
            # Format might be s3://bucket/key or http://endpoint/bucket/key
            url = req.s3_url
            # For MinIO URLs like http://localhost:3900/bucket/key
            if "/" in url:
                parts = url.split("/")
                if len(parts) >= 2:
                    # Assume last parts are key; bucket might be second-to-last
                    req.s3_key = "/".join(parts[4:]) if len(parts) > 4 else parts[-1]
                    if len(parts) > 4:
                        req.bucket = parts[-2]
                    script_path = s3.download_script(req.s3_key, bucket=req.bucket)
        else:
            raise HTTPException(status_code=400, detail="must provide s3_key, s3_url, or script_content")

        # Run it
        res = runner.run_script(
            script_path=script_path,
            runtime=req.runtime,
            args=req.args,
            stdin=req.stdin,
            timeout_seconds=req.timeout_seconds,
            env=req.env,
        )

        return RunScriptResponse(
            stdout=res.stdout,
            stderr=res.stderr,
            exit_code=res.exit_code,
            duration_ms=res.duration_ms,
            killed=res.killed,
            script_path=script_path,
        )
    except HTTPException:
        raise
    except Exception as exc:
        log.exception("script run failed")
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    finally:
        # Cleanup script file if we created it
        if script_path and os.path.exists(script_path):
            try:
                os.unlink(script_path)
            except Exception:
                pass
