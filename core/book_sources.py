"""Read and rank local book text for in-conversation answers."""

import re
from functools import lru_cache
from pathlib import Path
from threading import Lock


BOOK_EXTENSIONS = {".pdf", ".rtf", ".docx", ".doc", ".txt", ".md", ".rst", ".log"}
_PDFIUM_LOCK = Lock()
_WORDS = re.compile(r"[^\W_]+")
_STOP = set("a an and are about as at be by for from how in is it of on or that the their to was what when which who why with you your".split())


def _pdf_pages(path: Path) -> tuple[str, ...]:
    try:
        import pypdfium2
    except ImportError:
        import pdfplumber

        with pdfplumber.open(path) as document:
            pages = []
            for page in document.pages:
                try:
                    pages.append(page.extract_text() or "")
                finally:
                    page.close()
            return tuple(pages)

    # PDFium calls across documents must be serialized across worker threads.
    with _PDFIUM_LOCK, pypdfium2.PdfDocument(path) as document:
        pages = []
        for page in document:
            try:
                text_page = page.get_textpage()
                try:
                    pages.append(text_page.get_text_bounded())
                finally:
                    text_page.close()
            finally:
                page.close()
        return tuple(pages)


def _read_sections(path: Path) -> tuple[tuple[str, str], ...]:
    if path.suffix.casefold() == ".pdf":
        raw = ((f"Page {number}", text) for number, text in enumerate(_pdf_pages(path), 1))
    else:
        from actions.file_processor import _detect_type, read_document_text

        text = read_document_text(path, _detect_type(path))
        raw = ((f"Section {index}", text[offset:offset + 4500])
               for index, offset in enumerate(range(0, len(text), 4500), 1))
    clean = []
    for label, text in raw:
        text = re.sub(r"(\w)[\u00ad\x02-]\s*\r?\n\s*(\w)", r"\1\2", text)
        text = "".join(character for character in text if character.isprintable() or character.isspace())
        if text.strip():
            clean.append((label, text.strip()))
    return tuple(clean)


@lru_cache(maxsize=32)
def _sections(path: Path, fingerprint: tuple[int, int, int]) -> tuple[tuple[str, str], ...]:
    return _read_sections(path)


def book_sections(path: Path, *, cache: bool = True) -> tuple[tuple[str, str], ...]:
    if not cache:
        return _read_sections(path)
    stat = path.stat()
    return _sections(path, (stat.st_ino, stat.st_size, stat.st_mtime_ns))


def overview(sections: tuple[tuple[str, str], ...]) -> str:
    if not sections:
        return ""
    # Include adjacent early sections for the contents or introduction and
    # later sections so a long book's front matter cannot dominate the result.
    indices = set(range(min(6, len(sections))))
    indices.update(round((len(sections) - 1) * step / 8) for step in range(1, 9))
    samples = "\n\n".join(f"[{sections[i][0]}]\n{sections[i][1][:1400]}" for i in sorted(indices))
    return f"Overview samples from {len(sections)} readable pages or sections.\n\n{samples}"


def ranked_passages(sections: tuple[tuple[str, str], ...], topic: str) -> list[tuple[int, str]]:
    words = _WORDS.findall(topic.casefold())
    keywords = set(words) - _STOP or set(words)
    if not keywords:
        return []
    phrase = " ".join(words) if len(words) > 1 else ""
    passages = []
    for label, content in sections:
        tokens = content.split()
        best_score, best = 0, ""
        for start in range(0, len(tokens), 120):
            excerpt = " ".join(tokens[start:start + 200])
            normalized = _WORDS.findall(excerpt.casefold())
            matches = keywords.intersection(normalized)
            if not matches:
                continue
            score = 10 * len(matches) + (5 if phrase and phrase in " ".join(normalized) else 0)
            score += min(4, sum(normalized.count(term) for term in matches))
            if score > best_score:
                best_score, best = score, excerpt
        if best_score:
            passages.append((best_score, f"[{label}] {best}"))
    return sorted(passages, key=lambda item: -item[0])


def read_book(path: Path, topic: str = "", pages: str = "") -> str:
    sections = book_sections(path)
    if not sections:
        return "No readable text found. The document may need OCR."
    if pages:
        match = re.fullmatch(r"\s*(\d{1,6})(?:\s*-\s*(\d{1,6}))?\s*", pages)
        if path.suffix.casefold() != ".pdf" or not match:
            return "Use a PDF page or range such as 18 or 18-23."
        start, end = int(match[1]), int(match[2] or match[1])
        if start < 1 or not 0 <= end - start < 8:
            return "Choose up to eight PDF pages in increasing order."
        sections = tuple((label, text) for label, text in sections if start <= int(label.split()[-1]) <= end)
        return "\n\n".join(f"[{label}]\n{text[:2100]}" for label, text in sections) or "No readable text on those pages."
    if topic:
        passages = ranked_passages(sections, topic)[:8]
        return "\n\n".join(excerpt for _, excerpt in passages) or "No matching passages. Try related terms."
    return overview(sections)
