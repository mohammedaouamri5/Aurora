"""Minimal gRPC client for the LLM service's Embed RPC.

Provider selection/connection management stay behind the LLM gateway
(goal §25); the file service only asks for vectors.
"""

from __future__ import annotations

import grpc

from aurora.llm.v1 import llm_pb2, llm_pb2_grpc


class LLMClient:
    def __init__(self, addr: str = "localhost:50053", timeout: float = 120.0):
        self.channel = grpc.insecure_channel(addr)
        self.stub = llm_pb2_grpc.LLMServiceStub(self.channel)
        self.timeout = timeout

    def embed(self, texts: list[str]) -> list[list[float]]:
        resp = self.stub.Embed(
            llm_pb2.EmbedRequest(texts=list(texts)), timeout=self.timeout
        )
        return [list(v.values) for v in resp.vectors]

    def close(self) -> None:
        self.channel.close()
