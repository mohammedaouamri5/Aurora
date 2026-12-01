import logging
import os

from qdrant_client import QdrantClient

from .extract import Extractor
from .llm_client import LLMClient
from .qdrant_store import QdrantMemoryStore
from .server import serve


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(name)s %(levelname)s %(message)s",
    )
    llm = LLMClient(os.environ.get("LLM_ADDR", "localhost:50053"))
    qdrant = QdrantClient(url=os.environ.get("QDRANT_URL", "http://localhost:6333"))
    store = QdrantMemoryStore(qdrant)
    server = serve(llm, store, Extractor(llm))
    server.start()
    logging.getLogger("aurora-memory").info(
        "Memory service listening on :%s", os.environ.get("MEMORY_PORT", "50057")
    )
    server.wait_for_termination()


if __name__ == "__main__":
    main()
