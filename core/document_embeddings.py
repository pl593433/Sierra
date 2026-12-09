"""Load and embed passages for Sierra’s local document indexes."""

from pathlib import Path
from threading import Lock

from core.local_data import DOWNLOADS_DIR

_MODEL_DIR = DOWNLOADS_DIR / "ChromaDB"
_MAX_TEXT = 250_000
_CHUNK_SIZE = 800
_LOCK = Lock()
_embed = None


class DocumentIndexError(Exception):
    pass


def _embedding():
    global _embed
    if _embed is None:
        from chromadb.utils.embedding_functions import ONNXMiniLM_L6_V2

        _embed = ONNXMiniLM_L6_V2(preferred_providers=["CPUExecutionProvider"])
        _embed.DOWNLOAD_PATH = _MODEL_DIR / _embed.MODEL_NAME
    return _embed


def _read(path):
    if not path.is_file():
        raise DocumentIndexError("Choose an existing file.")
    if path.suffix.lower() in {".txt", ".md"}:
        with path.open(encoding="utf-8-sig") as file:
            text = file.read(_MAX_TEXT + 1)
    elif path.suffix.lower() == ".pdf":
        import pdfplumber

        if path.stat().st_size > 50 * 1024 * 1024:
            raise DocumentIndexError("Choose a PDF smaller than 50 MB.")
        parts, length = [], 0
        with pdfplumber.open(path) as pdf:
            for page in pdf.pages:
                content = page.extract_text() or ""
                length += len(content) + 1
                if length > _MAX_TEXT:
                    raise DocumentIndexError("This document exceeds Sierra’s 250,000-character indexing limit.")
                parts.append(content)
        text = "\n".join(parts)
    else:
        raise DocumentIndexError("Choose a TXT, Markdown, or text-based PDF document.")
    if len(text) > _MAX_TEXT:
        raise DocumentIndexError("This document exceeds Sierra’s 250,000-character indexing limit.")
    if not text.strip():
        raise DocumentIndexError("No text found. Scanned PDFs need OCR before indexing.")
    return text


def _chunks(text):
    start = 0
    while start < len(text):
        end = min(start + _CHUNK_SIZE, len(text))
        if end < len(text):
            split = max(text.rfind(" ", start + 400, end), text.rfind("\n", start + 400, end))
            if split != -1:
                end = split
        chunk = text[start:end].strip()
        if chunk:
            yield chunk
        if end == len(text):
            break
        start = end - 100


def read_passages(path):
    return list(_chunks(_read(path)))


def embed_passages(passages):
    with _LOCK:
        return _embedding()(passages)
