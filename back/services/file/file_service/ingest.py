"""File ingestion + retrieval.

Ingestion pipeline (goal §12): detect/parse -> OCR if necessary -> chunk ->
embed (through the LLM gateway) -> Qdrant ``files`` collection. Retrieval
embeds the query and returns the most relevant chunks owned by the caller.

OCR is optional: Pillow + pytesseract (and the tesseract binary) are only
imported when an image is encountered, so the service runs without them.
"""

from __future__ import annotations

import io
import logging
import os
from typing import Optional

logger = logging.getLogger("aurora-file")

TEXT_EXTENSIONS = {
    ".txt", ".md", ".markdown", ".csv", ".tsv", ".json", ".log", ".yaml", ".yml",
    ".ini", ".cfg", ".conf", ".rtf", ".py", ".go", ".js", ".jsx", ".ts", ".tsx",
    ".java", ".c", ".h", ".cpp", ".rs", ".rb", ".php", ".sh", ".html", ".xml",
    ".sql", ".toml",
}
IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".tiff", ".tif", ".bmp", ".webp", ".gif"}
MIN_USEFUL_PDF_TEXT = 20


def _decode_text(content: bytes) -> str:
    for encoding in ("utf-8", "utf-16", "latin-1"):
        try:
            return content.decode(encoding)
        except (UnicodeDecodeError, LookupError):
            continue
    return content.decode("utf-8", errors="replace")


def _parse_pdf(content: bytes) -> str:
    try:
        from pypdf import PdfReader
    except ImportError:  # pragma: no cover - dependency is declared
        logger.warning("pypdf unavailable, skipping PDF parsing")
        return ""
    try:
        reader = PdfReader(io.BytesIO(content))
        return "\n".join((page.extract_text() or "") for page in reader.pages)
    except Exception as err:  # noqa: BLE001
        logger.warning("pdf parse failed: %s", err)
        return ""


def _parse_docx(content: bytes) -> str:
    try:
        import docx
    except ImportError:  # pragma: no cover - dependency is declared
        logger.warning("python-docx unavailable, skipping DOCX parsing")
        return ""
    try:
        document = docx.Document(io.BytesIO(content))
        return "\n".join(p.text for p in document.paragraphs)
    except Exception as err:  # noqa: BLE001
        logger.warning("docx parse failed: %s", err)
        return ""


def _ocr(content: bytes) -> str:
    """Best-effort OCR; returns "" when OCR dependencies are absent."""
    try:
        import pytesseract
        from PIL import Image
    except ImportError:
        logger.info("OCR dependencies absent, skipping image text extraction")
        return ""
    try:
        return pytesseract.image_to_string(Image.open(io.BytesIO(content)))
    except Exception as err:  # noqa: BLE001
        logger.warning("OCR failed: %s", err)
        return ""


def extract_text(file_name: str, content_type: str, content: bytes) -> str:
    """Detect the file kind and return its plain text (empty when unsupported)."""
    ext = os.path.splitext(file_name)[1].lower()
    ctype = (content_type or "").lower()

    if ext in IMAGE_EXTENSIONS or ctype.startswith("image/"):
        return _ocr(content)
    if ext == ".pdf" or ctype == "application/pdf":
        text = _parse_pdf(content)
        if len(text.strip()) < MIN_USEFUL_PDF_TEXT:
            ocr = _ocr(content)
            if ocr.strip():
                return ocr
        return text
    if ext == ".docx" or "wordprocessingml" in ctype:
        return _parse_docx(content)
    return _decode_text(content)


def chunk_text(text: str, size: int = 1000, overlap: int = 150) -> list[str]:
    """Split text into overlapping character windows."""
    text = text.strip()
    if not text:
        return []
    if len(text) <= size:
        return [text]

    chunks: list[str] = []
    start = 0
    while start < len(text):
        end = start + size
        piece = text[start:end].strip()
        if piece:
            chunks.append(piece)
        if end >= len(text):
            break
        start = max(end - overlap, start + 1)
    return chunks


BATCH_SIZE = 24


class Ingestor:
    """Owns the embed -> chunk-store pipeline and query retrieval."""

    def __init__(self, embedder, store, chunk_size: int = 1000, overlap: int = 150):
        self.embedder = embedder
        self.store = store
        self.chunk_size = chunk_size
        self.overlap = overlap

    def ingest(
        self,
        file_id: str,
        owner_id: str,
        file_name: str,
        content_type: str,
        content: bytes,
    ) -> int:
        """Ingest by batches so a large file (or one bad batch) never blocks or
        destroys the pipeline; returns the number of successfully ingested chunks
        (failed/skipped batches are exposed on self.last_failed)."""
        text = extract_text(file_name, content_type, content)
        chunks = chunk_text(text, self.chunk_size, self.overlap)
        if not chunks:
            return 0

        ingested, failed = 0, 0
        for start in range(0, len(chunks), BATCH_SIZE):
            batch = chunks[start : start + BATCH_SIZE]
            try:
                vectors = self.embedder.embed(batch)
                self.store.upsert_many(file_id, owner_id, batch, vectors)
                ingested += len(batch)
            except Exception as err:  # noqa: BLE001 - embed/upsert is per-batch tolerant
                failed += len(batch)
                logger.warning(
                    "embed/upsert failed for %s chunks %d..%d: %s",
                    file_id,
                    start,
                    start + len(batch),
                    err,
                )
        self.last_ingested, self.last_failed = ingested, failed
        return ingested

    def search(
        self, query: str, owner_id: str, file_ids: Optional[list[str]], limit: int
    ):
        vector = self.embedder.embed([query])[0]
        return self.store.search(vector, owner_id, file_ids, limit)
