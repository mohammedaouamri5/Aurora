"""Smoke client for the STT service.

Sends a wav file to the running service and prints the transcription.

Usage:
    python stt_client.py [path/to/audio.wav] [--language en] [--target localhost:50054]
"""

import argparse
import pathlib

import grpc

from aurora.stt.v1 import stt_pb2, stt_pb2_grpc


def main() -> None:
    parser = argparse.ArgumentParser(description="Transcribe an audio file via gRPC")
    parser.add_argument("audio", nargs="?", type=pathlib.Path, default=None,
                        help="path to a wav file (default: tests/samples/sample.wav)")
    parser.add_argument("--target", default="localhost:50054")
    parser.add_argument("--language", default=None, help="overrides default language (en)")
    args = parser.parse_args()

    audio_path = args.audio or pathlib.Path(__file__).parent / "tests" / "samples" / "sample.wav"
    if not audio_path.exists():
        print(f"error: audio file not found: {audio_path}", file=__import__("sys").stderr)
        raise SystemExit(1)

    with open(audio_path, "rb") as f:
        audio = f.read()

    channel = grpc.insecure_channel(args.target)
    try:
        stub = stt_pb2_grpc.STTServiceStub(channel)
        resp = stub.Transcribe(
            stt_pb2.TranscribeRequest(
                audio=audio,
                filename=audio_path.name,
                language=args.language or "",
            ),
            timeout=60,
        )
    except grpc.RpcError as exc:
        print(f"gRPC error: code={exc.code().name} details={exc.details()}", file=__import__("sys").stderr)
        raise SystemExit(1)

    print(f"task:     {resp.task}")
    print(f"language: {resp.language}")
    print(f"text:     {resp.text}")
    if resp.segments:
        print(f"segments: {len(resp.segments)}")
        for seg in resp.segments:
            print(f"  [{seg.start:.2f}-{seg.end:.2f}] {seg.text}")

    if not resp.text:
        print("warning: empty transcription returned", file=__import__("sys").stderr)
        raise SystemExit(1)


if __name__ == "__main__":
    main()