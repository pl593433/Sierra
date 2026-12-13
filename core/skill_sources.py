"""Bounded, read-only SDIE source ingestion."""

from __future__ import annotations

import base64
import hashlib
import io
import os
import re
import stat
import unicodedata
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from urllib.parse import quote, unquote, urlsplit
from zipfile import BadZipFile, ZipFile

from core.background_tasks import checkpoint

MAX_UPLOAD = 24 * 1024 * 1024
MAX_EXPANDED = 64 * 1024 * 1024
MAX_TEXT = 128 * 1024
MAX_MEMBERS = 2500
MAX_SOURCES = 200
_MAX_URLS = 24
_IGNORED = {".git", "node_modules", "__macosx", ".venv", ".aws", ".ssh", ".gnupg", "vendor", "__pycache__"}
_EXTENSIONS = {".md", ".txt", ".rst", ".yaml", ".yml", ".json", ".toml", ".py", ".js",
               ".jsx", ".ts", ".tsx", ".html", ".css", ".sh", ".bash", ".go", ".rs", ".java", ".sql"}
_PRIVATE = re.compile(r"(?i)^(?:\.env(?:[.-].*)?|\.npmrc|\.netrc|id_(?:rsa|ed25519).*|(?:secret|credential|token|api[_-]?key)s?(?:[._-].*)?)$")
_URL = re.compile(r"https?://[^\s<>\[\]{}\"']+", re.I)
_SHA = re.compile(r"[0-9a-f]{40}", re.I)


class SourceError(ValueError):
    pass


@dataclass(frozen=True)
class Target:
    owner: str
    repo: str
    mode: str = ""
    parts: tuple[str, ...] = ()

    @property
    def url(self):
        tail = "/".join(quote(part, safe="") for part in self.parts)
        return f"https://github.com/{self.owner}/{self.repo}" + (f"/{self.mode}/{tail}" if tail else "")


@dataclass(frozen=True)
class Repository:
    identifier: str
    version: str
    files: dict[str, str]
    url: str = ""
    license: str = ""
    author: str = ""
    scope: str = ""


def digest(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def directories(*, create_source=True):
    from core.local_data import DATA_DIR

    source = Path(os.getenv("SIERRA_SKILL_SOURCE") or DATA_DIR / "skillrepo").expanduser()
    state = Path(os.getenv("SIERRA_SKILL_STATE") or DATA_DIR / "SkillEngine").expanduser()
    if not source.is_absolute() or not state.is_absolute() or source.is_symlink() or state.is_symlink():
        raise SourceError("Use absolute, unlinked skill storage paths.")
    source, state = source.resolve(), state.resolve()
    if source == state or source.is_relative_to(state) or state.is_relative_to(source):
        raise SourceError("Skill sources and processed storage must use separate directories.")
    if create_source:
        source.mkdir(mode=0o700, parents=True, exist_ok=True)
    return source, state


def paths(root):
    count = 0
    for visited, (folder, dirs, names) in enumerate(os.walk(root, followlinks=False), start=1):
        if visited > 1000:
            raise SourceError("Skill source directory limit exceeded.")
        current = Path(folder)
        dirs[:] = sorted(name for name in dirs if not name.startswith(".") and name.casefold() not in _IGNORED
                         and not (current / name).is_symlink())
        if len(current.relative_to(root).parts) >= 6:
            dirs[:] = []
        for name in sorted(names):
            path = current / name
            if path.suffix.casefold() not in {".docx", ".zip"} or name.startswith("~$"):
                continue
            count += 1
            if count > MAX_SOURCES:
                raise SourceError(f"Skill source limit exceeded ({MAX_SOURCES} files).")
            yield path


def snapshot(path):
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > MAX_UPLOAD:
            raise SourceError("Use a regular DOCX or ZIP file no larger than 24 MiB.")
        payload = stream.read(MAX_UPLOAD + 1)
        final = os.fstat(stream.fileno())
    if len(payload) != info.st_size or stamp(info) != stamp(final):
        raise SourceError("The source changed while it was being read. Retry synchronization.")
    return payload, stamp(info)


def stamp(info):
    return f"{info.st_dev}:{info.st_ino}:{info.st_size}:{info.st_mtime_ns}:{info.st_ctime_ns}"


def safe_parts(name):
    parts = name.rstrip("/").split("/")
    if any(not part or part in {".", ".."} or ":" in part or "\\" in part
           or len(part) > 180 or part.endswith((" ", "."))
           or any(unicodedata.category(char).startswith("C") for char in part) for part in parts):
        raise SourceError("An archive or repository contains an unsafe path.")
    if len(parts) > 20:
        raise SourceError("A repository entry is nested too deeply.")
    return tuple(parts)


def relevant(path):
    parts = path.parts
    if any(part.casefold() in _IGNORED or _PRIVATE.fullmatch(part) for part in parts):
        return False
    return (path.suffix.casefold() in _EXTENSIONS or
            path.name.casefold() in {"license", "copying", "notice", "readme"})


def _members(archive):
    files = archive.infolist()
    if len(files) > MAX_MEMBERS:
        raise SourceError("Archive exceeds the entry limit.")
    expanded = 0
    seen = {}
    for entry in files:
        parts = safe_parts(entry.orig_filename)
        identity = "/".join(unicodedata.normalize("NFC", part).casefold() for part in parts)
        if identity in seen:
            raise SourceError("Archive has duplicate or colliding entry names.")
        seen[identity] = entry.is_dir()
        mode = (entry.external_attr >> 16) & 0xFFFF
        if stat.S_IFMT(mode) not in {0, stat.S_IFREG, stat.S_IFDIR} or entry.flag_bits & 1:
            raise SourceError("Archive contains linked, special, or encrypted entries.")
        expanded += entry.file_size
        if expanded > MAX_EXPANDED or (entry.file_size > 256 * 1024 and
                                       entry.file_size > max(entry.compress_size, 1) * 180):
            raise SourceError("Archive exceeds decompression limits.")
    for identity in seen:
        if any(seen.get(str(parent)) is False for parent in PurePosixPath(identity).parents):
            raise SourceError("Archive has a file and directory path collision.")
    return files


def _file_text(raw):
    if len(raw) > MAX_TEXT or b"\0" in raw:
        return None
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return None


def zip_repository(payload):
    entries = {}
    try:
        with ZipFile(io.BytesIO(payload)) as archive:
            for entry in _members(archive):
                checkpoint("Validating skill archive")
                path = PurePosixPath(entry.filename)
                if not entry.is_dir() and entry.file_size <= MAX_TEXT and relevant(path):
                    text = _file_text(archive.read(entry))
                    if text:
                        entries[path] = text
    except (BadZipFile, RuntimeError, NotImplementedError, OSError) as exc:
        raise SourceError("The ZIP could not be read safely.") from exc
    if not entries:
        raise SourceError("No supported reference files were found in the ZIP.")
    wrappers = {path.parts[0] for path in entries}
    wrapper = next(iter(wrappers)) if len(wrappers) == 1 and all(len(path.parts) > 1 for path in entries) else ""
    files = {"/".join(path.parts[bool(wrapper):]): text for path, text in entries.items()}
    links = set()
    for path, text in files.items():
        if "/" in path or PurePosixPath(path).stem.casefold() != "readme":
            continue
        for url in _URL.findall(text[:8192]):
            try:
                target = github_target(url)
            except SourceError:
                continue
            if not target.mode:
                links.add(f"{target.owner}/{target.repo}")
    # README links are attribution claims. They do not establish a trusted GitHub identity.
    identifier = f"zip:{wrapper or 'repository'}"
    attributed = "https://github.com/" + next(iter(links)) if len(links) == 1 else ""
    return Repository(identifier, digest(payload), files, url=attributed)


def github_target(url):
    try:
        url = url.rstrip(".,;:!?)")
        parsed = urlsplit(url)
        if (parsed.scheme != "https" or parsed.netloc.casefold() not in {"github.com", "www.github.com"}
                or parsed.query or not parsed.path.startswith("/")):
            raise SourceError("Use an HTTPS GitHub repository URL without query parameters.")
        raw = parsed.path.strip("/").split("/")
        if len(raw) < 2:
            raise SourceError("The GitHub URL is missing a repository name.")
        owner, repo = raw[:2]
        repo = repo.removesuffix(".git")
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]{0,38}", owner) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,100}", repo):
            raise SourceError("Invalid GitHub owner or repository name.")
        if repo in {".", ".."} or (owner.casefold() in {"topics", "orgs", "sponsors", "collections", "marketplace", "features"}):
            raise SourceError("Unsupported GitHub page.")
        if len(raw) == 2 or raw[2:] == ["releases"]:
            return Target(owner.lower(), repo.lower())
        mode = raw[2]
        ref_parts = tuple(unquote(part, errors="strict") for part in raw[3:])
        checked = safe_parts("/".join(ref_parts))
        if mode == "releases" and checked[0] == "tag" and len(checked) > 1:
            return Target(owner.lower(), repo.lower(), "releases/tag", checked[1:])
        if mode == "commit" and len(checked) == 1 and re.fullmatch(r"[0-9a-fA-F]{7,40}", checked[0]):
            return Target(owner.lower(), repo.lower(), mode, checked)
        if mode in {"blob", "tree"} and len(checked) <= 14:
            return Target(owner.lower(), repo.lower(), mode, ref_parts)
    except (UnicodeError, ValueError) as exc:
        if isinstance(exc, SourceError):
            raise
        raise SourceError("Malformed GitHub link.") from exc
    raise SourceError("Unsupported GitHub repository link.")


def docx_links(payload):
    from docx import Document
    from docx.opc.exceptions import OpcError
    from docx.oxml.ns import qn
    from lxml.etree import XMLSyntaxError

    try:
        with ZipFile(io.BytesIO(payload)) as archive:
            entries = _members(archive)
            for entry in entries:
                if entry.filename.endswith((".xml", ".rels")):
                    if entry.file_size > 2 * 1024 * 1024:
                        raise SourceError("A DOCX XML member exceeds the safety limit.")
                    xml = archive.read(entry)
                    if re.search(br"<!\s*(?:DOCTYPE|ENTITY)", xml.replace(b"\0", b""), re.I):
                        raise SourceError("DOCX XML declarations are unsupported.")
            document = Document(io.BytesIO(payload))
    except (BadZipFile, KeyError, OSError, ValueError, OpcError, XMLSyntaxError) as exc:
        if isinstance(exc, SourceError):
            raise
        raise SourceError("The DOCX could not be read.") from exc

    entries = {}
    warnings = []
    parts = [part for part in document.part.package.parts
             if part.partname == "/word/document.xml" or
             re.fullmatch(r"/word/(?:header|footer)[0-9]+\.xml", str(part.partname))]
    for part in parts:
        used = set()
        for paragraph in part.element.iter(qn("w:p")):
            text = "".join(node.text or "" for node in paragraph.iter(qn("w:t")))
            context = text[:400]
            urls = _URL.findall(text)
            urls.extend(_URL.findall("".join(node.text or "" for node in paragraph.iter(qn("w:instrText")))))
            for node in paragraph.iter(qn("w:hyperlink")):
                relation_id = node.get(qn("r:id"))
                relation = part.rels.get(relation_id)
                if relation is not None and relation.is_external:
                    used.add(relation_id)
                    urls.append(relation.target_ref)
            _collect_links(urls, context, entries, warnings)
        _collect_links([relation.target_ref for rel_id, relation in part.rels.items()
                        if rel_id not in used and relation.is_external and relation.reltype.endswith("/hyperlink")],
                       "", entries, warnings)
    return entries, warnings


def _collect_links(urls, context, entries, warnings):
    from core.vscode_bridge import redact

    for url in urls:
        if len(entries) >= _MAX_URLS:
            if "The DOCX link limit was reached." not in warnings:
                warnings.append("The DOCX link limit was reached.")
            return
        try:
            target = github_target(url)
        except SourceError as exc:
            if len(warnings) < 30:
                warnings.append(str(exc))
            continue
        if target in entries:
            if len(warnings) < 30:
                warnings.append(f"Duplicate repository link: {target.url}")
            continue
        # Store a bounded note, with hyperlinks omitted so accidentally supplied tokens cannot persist.
        entries[target] = redact(_URL.sub("[link]", context))[:300]


def remote_repository(target, fetch, unchanged=None):
    tree_base = f"/repos/{target.owner}/{target.repo}"
    details = fetch(tree_base)
    if target.mode in {"commit", "releases/tag"}:
        options = [("".join(target.parts) if target.mode == "commit" else "/".join(target.parts), ())]
    elif target.mode:
        splits = range(min(6, len(target.parts) - (target.mode == "blob")), 0, -1)
        options = [("/".join(target.parts[:count]), target.parts[count:]) for count in splits]
    else:
        options = [(details["default_branch"], ())]
    for ref, scope in options:
        checkpoint("Resolving GitHub revision")
        try:
            commit = fetch(f"{tree_base}/commits/{quote(ref, safe='')}")
            break
        except SourceError as exc:
            if str(exc) != "GitHub repository or revision unavailable.":
                raise
    else:
        raise SourceError("GitHub repository or revision unavailable.")
    revision = commit["sha"]
    tree_id = commit["commit"]["tree"]["sha"]
    if not _SHA.fullmatch(revision) or not _SHA.fullmatch(tree_id):
        raise SourceError("Invalid revision returned by GitHub.")
    prefix = "/".join(scope)
    if unchanged and (key := unchanged(revision, prefix)):
        return key
    result = fetch(f"{tree_base}/git/trees/{tree_id}", params={"recursive": "1"})
    if result.get("truncated") or len(result.get("tree", [])) > 20_000:
        raise SourceError("GitHub repository tree exceeds the selective ingestion limit.")
    selected = []
    for item in result["tree"]:
        if item.get("type") != "blob" or item.get("mode") not in {"100644", "100755"}:
            continue
        path = PurePosixPath(*safe_parts(item["path"]))
        if not relevant(path) or item.get("size", MAX_TEXT + 1) > MAX_TEXT:
            continue
        relative = path.as_posix()
        if prefix and relative != prefix and not relative.startswith(prefix + "/"):
            continue
        if target.mode == "blob" and relative != prefix:
            continue
        basename = path.name.casefold()
        priority = {"skill.md": 0, "agents.md": 1, "readme.md": 2, "license": 3}.get(basename, 4)
        selected.append((priority, relative, item["sha"]))
    files = {}
    for _, path, blob in sorted(selected)[:14]:
        checkpoint("Downloading selected GitHub references")
        if not _SHA.fullmatch(blob):
            raise SourceError("GitHub returned an invalid file identifier.")
        row = fetch(f"{tree_base}/git/blobs/{blob}")
        if row.get("encoding") != "base64":
            continue
        raw = base64.b64decode(row["content"].replace("\n", ""), validate=True)
        if text := _file_text(raw):
            files[path] = text
    if not files:
        raise SourceError("The GitHub scope has no supported skill or reference files.")
    license_data = details.get("license") or {}
    license_name = license_data.get("spdx_id", "") if isinstance(license_data, dict) else ""
    return Repository(f"github:{target.owner}/{target.repo}", revision, files,
                      url=f"https://github.com/{target.owner}/{target.repo}",
                      license=license_name, author=target.owner, scope=prefix)
