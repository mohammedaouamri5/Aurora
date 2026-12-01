"""Object storage port of the monolith's UpdateFiles S3 path + FileMD5UUID."""

from __future__ import annotations

import hashlib
import io

from minio import Minio


def file_md5_uuid(content: bytes, owner_id: str = "") -> str:
    """Byte-exact port of utile.FileMD5UUID, salted with the owner id so file
    deduplication is per owner: MD5(content + user_id) formatted as a UUID with
    the version nibble forced to 4 (offset 14) and the variant nibble forced to
    'a' (offset 19)."""
    digest = hashlib.md5(content + owner_id.encode()).hexdigest()
    value = f"{digest[0:8]}-{digest[8:12]}-{digest[12:16]}-{digest[16:20]}-{digest[20:32]}"
    return value[:14] + "4" + value[15:19] + "a" + value[20:]


DEFAULT_CONTENT_TYPE = "application/octet-stream"


class Storage:
    """S3 wrapper for the `data` bucket (port of interconnections.go)."""

    def __init__(
        self,
        endpoint: str = "localhost:3900",
        access_key: str = "GKauroradevaccesskey00001",
        secret_key: str = (
            "auroradevsecretkey00000000000000000000000000000000000000000000000000001"
        ),
        bucket: str = "data",
        secure: bool = False,
    ):
        self.bucket = bucket
        self.client = Minio(endpoint, access_key=access_key, secret_key=secret_key, secure=secure)

    def ensure_bucket(self) -> None:
        if not self.client.bucket_exists(self.bucket):
            self.client.make_bucket(self.bucket)

    def put(self, object_name: str, data: bytes, content_type: str = "") -> None:
        data = io.BytesIO(data)
        self.client.put_object(
            self.bucket,
            object_name,
            data,
            data.getbuffer().nbytes,
            content_type=content_type or DEFAULT_CONTENT_TYPE,
        )