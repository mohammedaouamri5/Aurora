import logging
import os

from qdrant_client import QdrantClient

from .ingest import Ingestor
from .llm_client import LLMClient
from .repo import Repo
from .server import serve
from .storage import Storage
from .vectors import QdrantFileStore


def database_url() -> str:
    """DSN for the files table. Mirrors the monolith's app.env values; the
    gateway keeps using `POSTGRES_*` and this service reads the same names."""
    if os.environ.get("DATABASE_URL"):
        return os.environ["DATABASE_URL"]
    host = os.environ.get("POSTGRES_HOST", "localhost")
    port = os.environ.get("POSTGRES_PORT", "6500")
    user = os.environ.get("POSTGRES_USER", "postgres")
    password = os.environ.get("POSTGRES_PASSWORD", "password1234")
    name = os.environ.get("POSTGRES_DB", "Aurora")
    return f"postgresql+psycopg2://{user}:{password}@{host}:{port}/{name}"


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(name)s %(levelname)s %(message)s",
    )
    storage = Storage(
        endpoint=os.environ.get("S3_ENDPOINT", "localhost:3900"),
        access_key=os.environ.get("S3_ACCESS_KEY", "GKauroradevaccesskey00001"),
        secret_key=os.environ.get(
            "S3_SECRET_KEY",
            "auroradevsecretkey00000000000000000000000000000000000000000000000000001",
        ),
        bucket=os.environ.get("FILE_BUCKET", os.environ.get("S3_DEFAULT_BUCKET", "data")),
        secure=os.environ.get("S3_API_USE_SSL", "").lower() in ("1", "true", "yes"),
    )
    storage.ensure_bucket()

    repo = Repo(database_url())

    llm = LLMClient(os.environ.get("LLM_ADDR", "localhost:50053"))
    qdrant = QdrantClient(url=os.environ.get("QDRANT_URL", "http://localhost:6333"))
    ingestor = Ingestor(embedder=llm, store=QdrantFileStore(qdrant))

    server = serve(storage, repo, ingestor)
    server.start()
    logging.getLogger("aurora-file").info("File service listening on :%s", os.environ.get("FILE_PORT", "50056"))
    server.wait_for_termination()


if __name__ == "__main__":
    main()
