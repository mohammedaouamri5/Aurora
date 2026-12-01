"""Thin gRPC client for the LLM service.

Skill discovery embeds a natural-language capability query. The agent never
calls an embedding provider directly: provider and model selection stay behind
the LLM gateway (goal §25). Only ``Embed`` is used.
"""

from __future__ import annotations

import logging

import grpc

from aurora.llm.v1 import llm_pb2, llm_pb2_grpc

log = logging.getLogger("aurora-agent.llmclient")


class EmbedError(RuntimeError):
    """The LLM gateway could not produce embeddings."""


class LLMClient:
    """Embed through aurora.llm.v1.LLMService."""

    def __init__(self, addr: str, timeout: float = 60.0):
        self.addr = addr
        self.timeout = timeout
        self._channel: grpc.Channel | None = None

    def _stub(self):
        if self._channel is None:
            self._channel = grpc.insecure_channel(self.addr)
        return llm_pb2_grpc.LLMServiceStub(self._channel)

    def embed(self, texts: list[str]) -> list[list[float]]:
        """Return one vector per text.

        The embedding model is chosen by the LLM service, so the dimension is
        whatever it reports -- callers must not assume a fixed size.
        """
        if not texts:
            return []
        try:
            resp = self._stub().Embed(
                llm_pb2.EmbedRequest(texts=list(texts)), timeout=self.timeout
            )
        except Exception as exc:  # gRPC raises a wide family of errors
            raise EmbedError(f"embed request failed: {exc}") from exc
        vectors = [list(v.values) for v in resp.vectors]
        if len(vectors) != len(texts):
            raise EmbedError(
                f"expected {len(texts)} vectors, gateway returned {len(vectors)}"
            )
        return vectors
