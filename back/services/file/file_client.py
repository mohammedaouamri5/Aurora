"""Smoke client for the file service.

Uploads a file, re-uploads it to prove dedupe, then lists the owner's files.

Usage:
    python file_client.py [path/to/file] [--user-id UUID] [--target localhost:50056]
"""

import argparse
import pathlib
import uuid

import grpc

from aurora.file.v1 import file_pb2, file_pb2_grpc

DEFAULT_USER = "18d1b57a-d4cd-4d50-879d-b9a3a6754bdc"


def main() -> None:
    parser = argparse.ArgumentParser(description="Upload/list files via gRPC")
    parser.add_argument("path", nargs="?", type=pathlib.Path, default=None,
                        help="file to upload (default: a small in-memory sample)")
    parser.add_argument("--target", default="localhost:50056")
    parser.add_argument("--user-id", default=DEFAULT_USER)
    args = parser.parse_args()

    if args.path is not None:
        content = args.path.read_bytes()
        name = args.path.name
    else:
        content = b"hello aurora\n"
        name = "sample.txt"
    if not content:
        raise SystemExit("error: refusing to upload empty file")

    channel = grpc.insecure_channel(args.target)
    stub = file_pb2_grpc.FileServiceStub(channel)

    first = stub.Upload(
        file_pb2.UploadRequest(
            file_name=name,
            content=content,
            user_id=args.user_id,
            content_type="text/plain",
        ),
        timeout=30,
    )
    print(f"upload #1: file_id={first.file_id.value} name={first.file_name}")

    second = stub.Upload(
        file_pb2.UploadRequest(
            file_name=name,
            content=content,
            user_id=args.user_id,
            content_type="text/plain",
        ),
        timeout=30,
    )
    print(f"upload #2: file_id={second.file_id.value} name={second.file_name}")
    if first.file_id.value != second.file_id.value:
        raise SystemExit("error: dedupe failed, ids differ")

    listed = stub.List(file_pb2.ListFilesRequest(user_id=args.user_id), timeout=30)
    print(f"list: {len(listed.files)} file(s)")
    for info in listed.files:
        print(f"  {info.file_id.value}  {info.owner_id}  {info.file_name}")

    if not any(i.file_id.value == first.file_id.value for i in listed.files):
        raise SystemExit("error: uploaded file missing from list")

    assert uuid.UUID(first.file_id.value)


if __name__ == "__main__":
    main()
