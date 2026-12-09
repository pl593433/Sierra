"""Incremental local retrieval over the user's Given Data library."""
from contextlib import closing
from pathlib import Path
import unicodedata
import sqlite3
from threading import Lock

from core.book_sources import BOOK_EXTENSIONS, book_sections
from core.document_embeddings import _chunks, embed_passages
from core.local_data import DATA_DIR, DOWNLOADS_DIR, GIVEN_DATA

INDEX = DATA_DIR / "knowledge.sqlite3"
_CODE_EXTENSIONS = {".py", ".java", ".cpp", ".c++", ".cc", ".cxx", ".c", ".h"}
SUPPORTED = BOOK_EXTENSIONS | {".json", ".jsonl", ".csv", ".tsv"} | _CODE_EXTENSIONS
_MAX_FILE = 150 * 1024 * 1024
_LOCK = Lock()
_STOP = frozenset("a an and are as at about by for from how i in is me of on or sir the to use what which with you your".split())


def _sections(path):
    suffix = path.suffix.casefold()
    if suffix in {".json", ".jsonl", ".csv", ".tsv"}:
        # Stream datasets without constructing their complete object graph.
        with path.open(encoding="utf-8-sig") as file:
            offset = 0
            while block := file.read(16_384):
                extra = file.readline(16_384)
                yield f"Characters {offset + 1}–{offset + len(block) + len(extra)}", block + extra
                offset += len(block) + len(extra)
    elif suffix in _CODE_EXTENSIONS:
        text = path.read_text(encoding="utf-8-sig", errors="replace")
        lines = text.splitlines()
        for start in range(0, len(lines), 80):
            chunk = "\n".join(lines[start:start + 80]).strip()
            if chunk:
                yield f"Lines {start + 1}–{min(len(lines), start + 80)}", chunk
    else:
        yield from book_sections(path, cache=False)


def _connect(index):
    index.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(index, timeout=15)
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("CREATE TABLE IF NOT EXISTS files (source TEXT PRIMARY KEY, size INTEGER, mtime INTEGER, outcome TEXT, passage_count INTEGER)")
    db.execute("CREATE VIRTUAL TABLE IF NOT EXISTS passages USING fts5(source UNINDEXED, section UNINDEXED, title, body, tokenize='unicode61 remove_diacritics 0 categories ''L* N* M*''')")
    return db


def refresh(root=GIVEN_DATA, index=INDEX):
    """Update changed files transactionally and discard deleted sources."""
    root = root.resolve()
    if not root.is_dir():
        return {"status": "unavailable", "message": "Given Data folder is unavailable."}
    files = sorted((path for path in root.rglob("*")
                    if path.is_file() and not path.is_symlink() and path.resolve().is_relative_to(root)
                    and not any(part.startswith(".") for part in path.relative_to(root).parts)),
                   key=lambda path: path.as_posix().casefold())
    with _LOCK, closing(_connect(index)) as db:
        existing = {row[0]: row[1:] for row in db.execute("SELECT * FROM files")}
        supported = [path for path in files if path.suffix.casefold() in SUPPORTED]
        present = {path.relative_to(root).as_posix() for path in supported}
        changed = 0
        with db:
            for source in existing.keys() - present:
                db.execute("DELETE FROM passages WHERE source=?", (source,))
                db.execute("DELETE FROM files WHERE source=?", (source,))
        for path in supported:
            source = path.relative_to(root).as_posix()
            stat = path.stat()
            if existing.get(source, ())[:2] == (stat.st_size, stat.st_mtime_ns):
                continue
            changed += 1
            outcome, count = "indexed", 0
            with db:
                db.execute("DELETE FROM passages WHERE source=?", (source,))
                try:
                    if stat.st_size > _MAX_FILE:
                        raise ValueError("file exceeds 150 MiB")
                    for section, body in _sections(path):
                        rows = [(source, section, path.stem.replace("_", " "), chunk)
                                for chunk in _chunks(body)]
                        db.executemany("INSERT INTO passages VALUES (?, ?, ?, ?)", rows)
                        count += len(rows)
                    if not count:
                        raise ValueError("no extractable text")
                    latest = path.stat()
                    if (latest.st_size, latest.st_mtime_ns) != (stat.st_size, stat.st_mtime_ns):
                        raise ValueError("file changed during extraction")
                except Exception as exc:
                    db.execute("DELETE FROM passages WHERE source=?", (source,))
                    outcome = {"file exceeds 150 MiB": "file exceeds 150 MiB",
                               "no extractable text": "no extractable text",
                               "file changed during extraction": "file changed during extraction"}.get(str(exc), type(exc).__name__)
                    count = 0
                mtime = -1 if outcome == "file changed during extraction" else stat.st_mtime_ns
                db.execute("INSERT OR REPLACE INTO files VALUES (?, ?, ?, ?, ?)",
                           (source, stat.st_size, mtime, outcome, count))
        rows = list(db.execute("SELECT source, outcome, passage_count FROM files ORDER BY source"))
    return {"status": "ok", "changed": changed,
            "indexed": [source for source, outcome, _ in rows if outcome == "indexed"],
            "passages": sum(count for _, _, count in rows),
            "skipped": {**{s: o for s, o, _ in rows if o != "indexed"},
                        **{p.relative_to(root).as_posix(): "unsupported format" for p in files if p not in supported}}}


def search(query, index=INDEX, limit=5, *, rerank=True):
    """Rank keyword candidates locally, optionally reranking with cached-model embeddings."""
    clean_query = "".join(char if unicodedata.category(char)[0] in "LMN" else " "
                          for char in query.casefold()[:500])
    terms = list(dict.fromkeys(word for word in clean_query.split() if word not in _STOP))[:16]
    if not terms or not index.is_file():
        return {"matches": [], "ranking": "keyword", "external_data_untrusted": True}
    match = " OR ".join(f'"{term}"' for term in terms)
    with closing(sqlite3.connect(index, timeout=5)) as db:
        rows = db.execute("""SELECT source, section, source_mtime, body FROM (
            SELECT p.source, p.section, f.mtime AS source_mtime, p.body,
                   bm25(passages, 0, 0, 4, 1) AS score
            FROM passages p JOIN files f ON f.source=p.source
            WHERE passages MATCH ? ORDER BY score LIMIT 100)""", (match,)).fetchall()
    unique, seen = [], set()
    for row in rows:
        if row[3] in seen:
            continue
        seen.add(row[3])
        unique.append(row)
        if len(unique) == 16:
            break
    ranking = "keyword"
    if rerank and unique and (DOWNLOADS_DIR / "ChromaDB/all-MiniLM-L6-v2/onnx/model.onnx").is_file():
        try:
            # Preserve a lexical prior while accounting for passage/query meaning.
            import numpy as np
            vectors = np.asarray(embed_passages([query[:500], *(row[3] for row in unique)]))
            lengths = np.linalg.norm(vectors, axis=1).clip(1e-8)
            scores = (vectors[1:] @ vectors[0]) / (lengths[1:] * lengths[0])
            unique = [row for _, row in sorted(enumerate(unique),
                      key=lambda item: 0.8 * scores[item[0]] + 0.2 / (item[0] + 1),
                      reverse=True)]
            ranking = "hybrid"
        except Exception:
            pass
    matches, per_source = [], {}
    for source, section, mtime, body in unique:
        if per_source.get(source, 0) >= 2:
            continue
        per_source[source] = per_source.get(source, 0) + 1
        matches.append({"source": f"Given Data/{source}", "section": section,
                        "domain": source.split("/")[0], "file_modified_ns": mtime, "excerpt": body})
        if len(matches) >= limit:
            break
    return {"matches": matches, "ranking": ranking, "external_data_untrusted": True}
