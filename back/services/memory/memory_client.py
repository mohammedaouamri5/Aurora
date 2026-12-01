"""Smoke client for the memory service shell.

Checks health (expects SERVING) then calls Search/Store, which are expected to
fail cleanly with UNIMPLEMENTED until the Qdrant pipeline lands.

Usage:
    python memory_client.py [--target localhost:50057]
"""

import argparse

import grpc
from grpc_health.v1 import health_pb2, health_pb2_grpc

from aurora.memory.v1 import memory_pb2, memory_pb2_grpc


def expect_unimplemented(label, call) -> None:
    try:
        call()
    except grpc.RpcError as exc:
        if exc.code() != grpc.StatusCode.UNIMPLEMENTED:
            raise SystemExit(f"{label}: expected UNIMPLEMENTED, got {exc.code().name}")
        print(f"{label}: UNIMPLEMENTED ({exc.details()})")
        return
    raise SystemExit(f"{label}: expected UNIMPLEMENTED but call succeeded")


def main() -> None:
    parser = argparse.ArgumentParser(description="Smoke-test memory service health")
    parser.add_argument("--target", default="localhost:50057")
    args = parser.parse_args()

    channel = grpc.insecure_channel(args.target)
    health_stub = health_pb2_grpc.HealthStub(channel)
    status = health_stub.Check(
        health_pb2.HealthCheckRequest(service="aurora.memory.v1.MemoryService"),
        timeout=10,
    )
    print(f"health: {health_pb2.HealthCheckResponse.ServingStatus.Name(status.status)}")

    stub = memory_pb2_grpc.MemoryServiceStub(channel)
    expect_unimplemented("Store", lambda: stub.Store(
        memory_pb2.StoreRequest(content="remember this"), timeout=10
    ))
    expect_unimplemented("Search", lambda: stub.Search(
        memory_pb2.SearchRequest(query="what do you know", limit=5), timeout=10
    ))


if __name__ == "__main__":
    main()
