"""Thin gRPC client for the LLM service.

The memory service never talks to Ollama directly: provider selection,
model configuration and connection management stay behind the LLM gateway
(goal §25). Only ``Embed`` and ``Chat`` are used.
"""

from __future__ import annotations

import grpc

from aurora.common.v1 import common_pb2
from aurora.llm.v1 import llm_pb2, llm_pb2_grpc


class LLMClient:
    """Embed/Chat through aurora.llm.v1.LLMService."""

    def __init__(self, addr: str = "localhost:50053", timeout: float = 60.0):
        self.channel = grpc.insecure_channel(addr)
        self.stub = llm_pb2_grpc.LLMServiceStub(self.channel)
        self.timeout = timeout

    def embed(self, texts: list[str]) -> list[list[float]]:
        """Return one vector per text (embedding model chosen by the LLM service)."""
        resp = self.stub.Embed(
            llm_pb2.EmbedRequest(texts=list(texts)), timeout=self.timeout
        )
        return [list(v.values) for v in resp.vectors]

    def chat(self, messages: list[tuple[str, str]]) -> str:
        """Run a chat completion and return the content text."""
        req = llm_pb2.ChatRequest(
            messages=[
                common_pb2.Message(role=role, content=content)
                for role, content in messages
            ]
        )
        resp = self.stub.Chat(req, timeout=self.timeout)
        return resp.content

    def close(self) -> None:
        self.channel.close()
