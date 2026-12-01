"""Smoke client for the TTS service.

Synthesizes a short sentence via gRPC and saves the resulting wav.

Usage:
    python tts_client.py "Hello from Aurora" [--target localhost:50055] [--out hello.wav]
"""

import argparse

import grpc

from aurora.tts.v1 import tts_pb2, tts_pb2_grpc


def main() -> None:
    parser = argparse.ArgumentParser(description="Synthesize speech via gRPC")
    parser.add_argument("text", help="text to synthesize")
    parser.add_argument("--target", default="localhost:50055")
    parser.add_argument("--out", default="out.wav", help="path to write the wav")
    args = parser.parse_args()

    channel = grpc.insecure_channel(args.target)
    try:
        stub = tts_pb2_grpc.TTSServiceStub(channel)
        resp = stub.Synthesize(
            tts_pb2.SynthesizeRequest(text=args.text),
            timeout=120,
        )
    except grpc.RpcError as exc:
        print(f"gRPC error: code={exc.code().name} details={exc.details()}", file=__import__("sys").stderr)
        raise SystemExit(1)

    with open(args.out, "wb") as f:
        f.write(resp.audio)

    print(f"phonetics: {resp.phonetics}")
    print(f"path:      {resp.audio_path}")
    print(f"wrote:     {args.out} ({len(resp.audio)} bytes)")

    if not resp.audio:
        print("warning: empty audio returned", file=__import__("sys").stderr)
        raise SystemExit(1)


if __name__ == "__main__":
    main()