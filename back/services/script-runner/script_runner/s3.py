"""S3/MinIO helper for downloading scripts."""
from __future__ import annotations

import logging
import os
from typing import Optional

from minio import Minio
from minio.error import S3Error

log = logging.getLogger("aurora-script-runner.s3")

DEFAULT_ENDPOINT = "localhost:3900"
DEFAULT_BUCKET = "scripts"
DEFAULT_ACCESS_KEY = "GKauroradevaccesskey00001"
DEFAULT_SECRET_KEY = "auroradevsecretkey00000000000000000000000000000000000000000000000000001"


def _client() -> Minio:
    endpoint = os.environ.get("S3_ENDPOINT", DEFAULT_ENDPOINT)
    access_key = os.environ.get("S3_ACCESS_KEY", DEFAULT_ACCESS_KEY)
    secret_key = os.environ.get("S3_SECRET_KEY", DEFAULT_SECRET_KEY)
    secure = os.environ.get("S3_API_USE_SSL", "0") == "1"
    return Minio(endpoint, access_key=access_key, secret_key=secret_key, secure=secure)


def ensure_bucket(bucket: str = DEFAULT_BUCKET) -> None:
    try:
        client = _client()
        if not client.bucket_exists(bucket):
            client.make_bucket(bucket)
    except Exception as exc:
        log.warning("s3 ensure_bucket failed for %s: %s", bucket, exc)


def download_script(s3_key: str, bucket: str = DEFAULT_BUCKET, dest_path: str = "") -> str:
    """Download script from S3 to a local file. Returns the destination path."""
    if not s3_key:
        raise ValueError("s3_key is required")

    client = _client()
    # If no dest specified, put in /tmp with safe name
    import tempfile
    if not dest_path:
        fd, dest_path = tempfile.mkstemp(prefix="script_", suffix=".tmp")
        os.close(fd)

    try:
        client.fget_object(bucket, s3_key, dest_path)
    except S3Error as exc:
        raise RuntimeError(f"failed to download s3://{bucket}/{s3_key}: {exc}") from exc

    return dest_path


def upload_script(local_path: str, s3_key: str, bucket: str = DEFAULT_BUCKET, content_type: str = "text/plain") -> str:
    """Upload a script to S3. Returns the s3 key."""
    client = _client()
    ensure_bucket(bucket)
    with open(local_path, "rb") as f:
        stat = os.stat(local_path)
        client.put_object(bucket, s3_key, f, length=stat.st_size, content_type=content_type)
    return s3_key
