"""Local retrieval and study index for the 450 DSA Questions library."""

from __future__ import annotations

from functools import lru_cache
from hashlib import sha256
import json
from pathlib import Path
import random
import re
from urllib.parse import unquote

from core.local_data import GIVEN_DATA

DSA_DIR = GIVEN_DATA / "Programming" / "450-DSA-Questions"
CATALOG_FILE = "dsa_catalog.json"
SOURCE_FILE = "source.json"
REFERENCE_MD = "DSA_450_Reference.md"

_CODE_EXTS = {
    ".java": "java",
    ".cpp": "cpp",
    ".c++": "cpp",
    ".cc": "cpp",
    ".cxx": "cpp",
    ".py": "python",
}

_LANGUAGE_ALIASES = {
    "java": "java",
    "c++": "cpp",
    "cpp": "cpp",
    "cxx": "cpp",
    "py": "python",
    "python": "python",
}

_TOPIC_BY_FOLDER = {
    "array": "Arrays",
    "strings": "Strings",
    "string": "Strings",
    "mattrix": "Matrix",
    "matrix": "Matrix",
    "linkedlist": "Linked List",
    "binnarytree": "Binary Tree",
    "binary tree": "Binary Tree",
    "binarysearchtree": "Binary Search Tree",
    "bst": "Binary Search Tree",
    "dp": "Dynamic Programming",
    "dynamic programming": "Dynamic Programming",
    "graphs": "Graphs",
    "graph": "Graphs",
    "greedy": "Greedy",
    "backtracking": "Backtracking",
    "heap": "Heap",
    "bitmasking": "Bit Manipulation",
    "bit manipulation": "Bit Manipulation",
    "searchingandsorting": "Searching & Sorting",
    "searching & sorting": "Searching & Sorting",
    "stackandqueue": "Stacks & Queues",
    "stacks&queues": "Stacks & Queues",
    "recusrion": "Recursion",
    "recursion_examples": "Recursion",
    "maths": "Maths",
    "misclaneous": "Miscellaneous",
}

_TOPIC_ALIASES = {
    "arr": "Arrays",
    "array": "Arrays",
    "arrays": "Arrays",
    "str": "Strings",
    "string": "Strings",
    "strings": "Strings",
    "matrix": "Matrix",
    "2d array": "Matrix",
    "ll": "Linked List",
    "linked list": "Linked List",
    "linkedlist": "Linked List",
    "bt": "Binary Tree",
    "binary tree": "Binary Tree",
    "tree": "Binary Tree",
    "trees": "Binary Tree",
    "bst": "Binary Search Tree",
    "binary search tree": "Binary Search Tree",
    "dp": "Dynamic Programming",
    "dynamic programming": "Dynamic Programming",
    "graph": "Graphs",
    "graphs": "Graphs",
    "greedy": "Greedy",
    "backtrack": "Backtracking",
    "backtracking": "Backtracking",
    "heap": "Heap",
    "priority queue": "Heap",
    "bit": "Bit Manipulation",
    "bits": "Bit Manipulation",
    "bitmask": "Bit Manipulation",
    "bitmasking": "Bit Manipulation",
    "bit manipulation": "Bit Manipulation",
    "xor": "Bit Manipulation",
    "search": "Searching & Sorting",
    "sort": "Searching & Sorting",
    "searching": "Searching & Sorting",
    "sorting": "Searching & Sorting",
    "searching and sorting": "Searching & Sorting",
    "searching & sorting": "Searching & Sorting",
    "stack": "Stacks & Queues",
    "queue": "Stacks & Queues",
    "stacks": "Stacks & Queues",
    "queues": "Stacks & Queues",
    "stack and queue": "Stacks & Queues",
    "stacks & queues": "Stacks & Queues",
    "recursion": "Recursion",
    "math": "Maths",
    "maths": "Maths",
    "misc": "Miscellaneous",
    "miscellaneous": "Miscellaneous",
}

_TYPO_CORRECTIONS = {
    "pallindrome": "palindrome",
    "pallindromic": "palindromic",
    "paranthesis": "parenthesis",
    "parentheses": "parenthesis",
    "choclate": "chocolate",
    "diagnol": "diagonal",
    "binnary": "binary",
    "recusrion": "recursion",
    "recurssion": "recursion",
    "fibbonacci": "fibonacci",
    "greter": "greater",
    "infinte": "infinite",
    "chechk": "check",
    "cheeck": "check",
    "misclaneous": "miscellaneous",
    "mattrix": "matrix",
    "coinsecutive": "consecutive",
    "subarry": "subarray",
}

# Known compound DSA tokens used to split unseparated lowercase filenames.
_COMPOUND_WORDS = (
    "subsequence", "subarray", "substring", "permutations", "permutation",
    "combinations", "combination", "parenthesis", "palindrome", "palindromic",
    "intersection", "partitioning", "partition", "consecutive", "distribution",
    "chocolate", "histogram", "rectangle", "duplicate", "duplicates",
    "difference", "operations", "optimization", "manipulation", "successor",
    "predecessor", "traversal", "balanced", "ancestor", "isomorphic",
    "diagonal", "boundary", "adjacent", "fibonacci", "factorial",
    "searching", "sorting", "separate", "segregate", "negatives",
    "negative", "positive", "positive", "alternate", "rearrange",
    "clockwise", "rotated", "rotate", "reverse", "reversed", "flattened",
    "flatten", "multiply", "smallest", "largest", "greatest", "minimise",
    "minimize", "maximize", "maximum", "minimum", "inversion", "intervals",
    "interval", "diameter", "mirror", "bottom", "binary", "search",
    "sorted", "unsorted", "linked", "doubly", "matrix", "string",
    "strings", "arrays", "array", "subset", "another", "common",
    "elements", "element", "appear", "times", "knapsack", "kadane",
    "triplet", "triplets", "sliding", "window", "median", "merge",
    "merged", "jumps", "swaps", "together", "cyclic", "stock",
    "stocks", "profit", "valid", "invalid", "queen", "queens",
    "knight", "sudoku", "colouring", "coloring", "maze", "path",
    "paths", "length", "range", "nodes", "node", "leaf", "level",
    "order", "inorder", "preorder", "postorder", "morris", "count",
    "check", "delete", "detect", "remove", "removed", "insert",
    "update", "clone", "random", "pointers", "pointer", "point",
    "graph", "graphs", "dijkstra", "kruskal", "prim", "bellman",
    "floyd", "topological", "bipartite", "cycle", "bridge", "bridges",
    "articulation", "island", "islands", "rotten", "oranges", "word",
    "ladder", "break", "edit", "distance", "coin", "change", "climb",
    "stairs", "stair", "house", "robber", "stone", "game", "paint",
    "fence", "egg", "drop", "rod", "cutting", "palindromic", "prefix",
    "suffix", "trie", "stack", "queue", "deque", "circular", "celebrity",
    "next", "greater", "smaller", "nearest", "rain", "water", "trapping",
    "buy", "sell", "fees", "tran", "trans", "one", "two", "three",
    "four", "zero", "sum", "pair", "pairs", "half", "same", "size",
    "with", "without", "extra", "space", "using", "from", "last",
    "first", "into", "less", "than", "equal", "equals", "only",
    "side", "ways", "way", "all", "and", "the", "for", "not",
    "non", "kth", "nth", "lca", "bst", "ll", "dp", "bfs", "dfs",
    "xor", "set", "bit", "bits", "power", "two", "ugly", "number",
    "numbers", "swap", "activity", "selection", "alien", "dict",
    "dictionary", "longest", "unbounded", "bounded", "brackets", "bracket",
    "contiguous", "insertion", "insertions", "front", "back", "middle",
    "detect", "remove", "unsorted", "segregate", "even", "odd", "doubly",
    "flattened", "nth", "chocolate", "factorial", "big", "no", "max", "min",
    "diff", "alt", "way", "para", "split", "seq", "tug", "war", "bst",
    "dead", "end", "replace", "least", "target", "top", "left", "right",
    "leaf", "bw", "height", "iteration", "iterative", "make", "tree", "mask",
    "masking", "greedy", "012",
)
_WORD_COST = {word: idx for idx, word in enumerate(_COMPOUND_WORDS)}
_QUERY_ALIASES = {
    "kadane": ("largest", "sum", "subarray", "contiguous"),
    "kadanes": ("largest", "sum", "subarray", "contiguous"),
    "dutch": ("sort", "012", "0", "1", "2"),
    "floyd": ("detect", "loop", "cycle", "linked", "list"),
    "tortoise": ("detect", "loop", "middle", "linked", "list"),
    "lca": ("lowest", "common", "ancestor", "lca"),
    "lis": ("longest", "increasing", "subsequence"),
    "lcs": ("longest", "common", "subsequence"),
    "knapsack": ("knapsack", "01", "dp"),
    "nqueen": ("nqueens", "queens", "backtracking"),
    "nqueens": ("nqueens", "queens", "backtracking"),
    "kmp": ("kmp", "pattern", "string", "matching"),
    "lru": ("lru", "cache"),
    "topo": ("topological", "sort", "dag"),
    "bfs": ("bfs", "breadth", "level", "traversal"),
    "dfs": ("dfs", "depth", "traversal"),
    "bst": ("binary", "search", "tree", "bst"),
    "ll": ("linked", "list"),
    "dp": ("dynamic", "programming"),
}


def normalize_language(language: str) -> str:
    return _LANGUAGE_ALIASES.get(language.strip().casefold(), "")


def normalize_topic(topic: str) -> str:
    key = re.sub(r"\s+", " ", topic.strip().casefold())
    if key in _TOPIC_ALIASES:
        return _TOPIC_ALIASES[key]
    for canonical in set(_TOPIC_BY_FOLDER.values()):
        if key == canonical.casefold():
            return canonical
    return ""


def _topic_for_path(relative: Path) -> str:
    parts = [part.casefold() for part in relative.parts[:-1]]
    for part in parts[1:]:
        if part in _TOPIC_BY_FOLDER:
            return _TOPIC_BY_FOLDER[part]
    if parts and parts[0] == "recursion_examples":
        return "Recursion"
    return "Miscellaneous"


def _split_run_together(token: str) -> list[str]:
    lower = _TYPO_CORRECTIONS.get(token.casefold(), token.casefold())
    if len(lower) <= 3 or lower in _WORD_COST:
        return [lower]
    n = len(lower)
    dp: list[tuple[int, int, list[str]]] = [(10**9, 0, [])] * (n + 1)
    dp[0] = (0, 0, [])
    for i in range(n):
        if dp[i][0] >= 10**9:
            continue
        for j in range(i + 1, n + 1):
            piece = lower[i:j]
            piece = _TYPO_CORRECTIONS.get(piece, piece)
            if piece in _WORD_COST and len(piece) >= 2:
                cost = (dp[i][0] + 1, dp[i][1], dp[i][2] + [piece])
                if cost < dp[j]:
                    dp[j] = cost
            elif j - i == 1:
                cost = (dp[i][0] + 20, dp[i][1] + 5, dp[i][2] + [piece])
                if cost < dp[j]:
                    dp[j] = cost
    words = dp[n][2]
    # Merge consecutive unmatched fragments and avoid 1-letter splits inside words.
    merged: list[str] = []
    buf = ""
    for w in words:
        if len(w) == 1:
            buf += w
        else:
            if buf:
                if len(buf) == 1 and buf not in {"k", "n"} and merged:
                    merged[-1] = merged[-1] + buf
                else:
                    merged.append(_TYPO_CORRECTIONS.get(buf, buf))
                buf = ""
            merged.append(w)
    if buf:
        if len(buf) == 1 and buf not in {"k", "n"} and merged:
            merged[-1] = merged[-1] + buf
        else:
            merged.append(_TYPO_CORRECTIONS.get(buf, buf))
    return merged or [lower]


def _tokenize_identifier(text: str) -> list[str]:
    has_separators = bool(re.search(r"[\s_-]|[a-z][A-Z]", text))
    text = re.sub(r"([a-z])([A-Z])", r"\1 \2", text)
    text = re.sub(r"([A-Z]+)([A-Z][a-z])", r"\1 \2", text)
    text = re.sub(r"([a-zA-Z])(\d)", r"\1 \2", text)
    text = re.sub(r"(\d)([a-zA-Z])", r"\1 \2", text)
    raw = re.findall(r"[a-zA-Z0-9]+", text)
    tokens: list[str] = []
    for part in raw:
        corrected = _TYPO_CORRECTIONS.get(part.casefold(), part.casefold())
        if not has_separators and len(corrected) > 6 and corrected.isalpha() and corrected not in _WORD_COST:
            tokens.extend(_split_run_together(corrected))
        elif len(corrected) > 10 and corrected.isalpha() and corrected not in _WORD_COST:
            tokens.extend(_split_run_together(corrected))
        else:
            tokens.append(corrected)
    return tokens


def _format_title(stem: str, readme_title: str = "") -> str:
    if readme_title:
        return readme_title.strip()
    cleaned = re.sub(r"^\d+[_-]+", "", stem)
    tokens = _tokenize_identifier(cleaned)
    acronyms = {"ll": "Linked List", "bst": "BST", "lca": "LCA", "dp": "DP",
                "bfs": "BFS", "dfs": "DFS", "xor": "XOR", "ip": "IP", "kmp": "KMP",
                "lru": "LRU", "n": "N", "k": "K"}
    words = []
    for tok in tokens:
        if tok in acronyms:
            words.append(acronyms[tok])
        elif tok == "012":
            words.append("0, 1, 2")
        else:
            words.append(tok.capitalize())
    return " ".join(words) or stem


def _parse_readme_descriptions(root: Path) -> dict[str, str]:
    descriptions: dict[str, str] = {}
    link_re = re.compile(r"^\s*\d+\s*\|\s*([^|]+?)\s*\|\s*\[[^\]]*\]\(([^)]+)\)")
    for readme_path in (root / "c++" / "README.md", root / "python" / "readme.md"):
        if not readme_path.is_file():
            continue
        for line in readme_path.read_text(encoding="utf-8", errors="replace").splitlines():
            match = link_re.match(line)
            if not match:
                continue
            desc = match.group(1).strip()
            url = unquote(match.group(2).strip())
            if "/blob/main/" in url:
                rel = url.split("/blob/main/", 1)[1].lstrip("/")
                descriptions[rel.casefold()] = desc
    return descriptions


def _extract_symbols_and_summary(text: str, language: str) -> tuple[list[str], str]:
    symbols: list[str] = []
    summary_lines: list[str] = []
    lines = text.splitlines()

    if language == "python":
        for line in lines:
            m = re.match(r"^\s*(?:def|class)\s+([A-Za-z_][A-Za-z0-9_]*)", line)
            if m and m.group(1) not in symbols:
                symbols.append(m.group(1))
            stripped = line.strip()
            if stripped.startswith("#") and len(summary_lines) < 3:
                comment = stripped.lstrip("# ").strip()
                if comment and "-->" not in comment:
                    summary_lines.append(comment)
    elif language == "java":
        for line in lines:
            m_cls = re.match(r"^\s*(?:public\s+)?(?:static\s+)?class\s+([A-Za-z_][A-Za-z0-9_]*)", line)
            if m_cls and m_cls.group(1) not in symbols:
                symbols.append(m_cls.group(1))
            m_fn = re.match(
                r"^\s*(?:public|private|protected)?\s*(?:static\s+)?[\w<>\[\]]+\s+([A-Za-z_][A-Za-z0-9_]*)\s*\(",
                line,
            )
            if m_fn and m_fn.group(1) not in {"main", "if", "for", "while", "switch"} and m_fn.group(1) not in symbols:
                symbols.append(m_fn.group(1))
            stripped = line.strip()
            if stripped.startswith("//") and len(summary_lines) < 3:
                comment = stripped.lstrip("/ ").strip()
                if comment and "TODO Auto-generated" not in comment:
                    summary_lines.append(comment)
    else:
        for line in lines:
            m_cls = re.match(r"^\s*(?:class|struct)\s+([A-Za-z_][A-Za-z0-9_]*)", line)
            if m_cls and m_cls.group(1) not in symbols:
                symbols.append(m_cls.group(1))
            m_fn = re.match(
                r"^\s*(?:inline\s+|static\s+)?[\w:<>*&\s]+\s+([A-Za-z_][A-Za-z0-9_]*)\s*\([^;]*\)\s*\{?\s*$",
                line,
            )
            if m_fn and m_fn.group(1) not in {"main", "if", "for", "while", "switch"} and m_fn.group(1) not in symbols:
                symbols.append(m_fn.group(1))
            stripped = line.strip()
            if stripped.startswith("//") and len(summary_lines) < 3:
                comment = stripped.lstrip("/ ").strip()
                if comment and "Contributed by" not in comment:
                    summary_lines.append(comment)

    summary = " ".join(summary_lines)[:220]
    return symbols[:12], summary


def build_catalog(root: Path = DSA_DIR) -> list[dict]:
    """Scan a 450-DSA-Questions directory and build structured problem entries."""
    root = root.resolve()
    if not root.is_dir():
        return []
    readme_descriptions = _parse_readme_descriptions(root)
    entries: list[dict] = []
    for path in sorted(root.rglob("*"), key=lambda p: p.as_posix().casefold()):
        if not path.is_file() or path.is_symlink() or not path.resolve().is_relative_to(root):
            continue
        rel = path.relative_to(root)
        if any(part.startswith(".") for part in rel.parts):
            continue
        language = _CODE_EXTS.get(path.suffix.casefold(), "")
        if not language:
            continue
        rel_posix = rel.as_posix()
        raw_bytes = path.read_bytes()
        text = raw_bytes.decode("utf-8", errors="replace")
        topic = _topic_for_path(rel)
        readme_desc = readme_descriptions.get(rel_posix.casefold(), "")
        title = _format_title(path.stem, readme_desc)
        symbols, summary = _extract_symbols_and_summary(text, language)
        keywords = sorted(set(
            _tokenize_identifier(title)
            + _tokenize_identifier(path.stem)
            + _tokenize_identifier(topic)
            + [language]
        ))
        entries.append({
            "id": rel.with_suffix("").as_posix().lower(),
            "title": title,
            "topic": topic,
            "language": language,
            "relative_path": rel_posix,
            "lines": len(text.splitlines()),
            "bytes": len(raw_bytes),
            "sha256": sha256(raw_bytes).hexdigest(),
            "symbols": symbols,
            "summary": summary,
            "keywords": keywords,
        })
    return entries


def write_installed_metadata(
    root: Path = DSA_DIR,
    *,
    archive_sha256: str = "",
    excluded: dict | None = None,
) -> dict:
    """Write dsa_catalog.json, source.json, and DSA_450_Reference.md in root."""
    root = root.resolve()
    entries = build_catalog(root)
    topic_counts: dict[str, dict[str, int]] = {}
    lang_counts: dict[str, int] = {"java": 0, "cpp": 0, "python": 0}
    for entry in entries:
        lang = entry["language"]
        topic = entry["topic"]
        lang_counts[lang] = lang_counts.get(lang, 0) + 1
        bucket = topic_counts.setdefault(topic, {"total": 0, "java": 0, "cpp": 0, "python": 0})
        bucket["total"] += 1
        bucket[lang] = bucket.get(lang, 0) + 1

    catalog_payload = {
        "dataset": "450-DSA-Questions",
        "license": "MIT",
        "total_solutions": len(entries),
        "languages": lang_counts,
        "topics": dict(sorted(topic_counts.items())),
        "entries": entries,
    }
    (root / CATALOG_FILE).write_text(
        json.dumps(catalog_payload, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )

    source_payload = {
        "dataset": "450-DSA-Questions",
        "description": "Love Babbar 450 DSA sheet community solutions in Java, C++, and Python.",
        "source": "https://github.com/mrpkdeveloper/450-DSA-Questions",
        "license": "MIT",
        "total_solutions": len(entries),
        "languages": lang_counts,
        "topics": dict(sorted(topic_counts.items())),
        "archive_sha256": archive_sha256,
        "excluded_artifacts": excluded or {},
    }
    (root / SOURCE_FILE).write_text(
        json.dumps(source_payload, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )

    lines = [
        "# 450 DSA Questions Reference",
        "",
        f"Total indexed implementations: **{len(entries)}** "
        f"(Java: {lang_counts.get('java', 0)}, C++: {lang_counts.get('cpp', 0)}, Python: {lang_counts.get('python', 0)}).",
        "License: MIT (Copyright 2022 Prateek Bansal & contributors).",
        "",
    ]
    by_topic: dict[str, list[dict]] = {}
    for entry in entries:
        by_topic.setdefault(entry["topic"], []).append(entry)
    for topic in sorted(by_topic):
        lines.append(f"## {topic}")
        lines.append("")
        for item in sorted(by_topic[topic], key=lambda row: (row["title"].casefold(), row["language"])):
            sym = f" · symbols: `{', '.join(item['symbols'][:3])}`" if item["symbols"] else ""
            lines.append(f"- **{item['title']}** (`{item['language']}`) — `{item['relative_path']}`{sym}")
        lines.append("")
    (root / REFERENCE_MD).write_text("\n".join(lines), encoding="utf-8")
    _cached_catalog.cache_clear()
    return catalog_payload


@lru_cache(maxsize=4)
def _cached_catalog(root_str: str, fingerprint: tuple[int, int]) -> tuple[dict, ...]:
    root = Path(root_str)
    catalog_path = root / CATALOG_FILE
    if catalog_path.is_file():
        data = json.loads(catalog_path.read_text(encoding="utf-8"))
        entries = data.get("entries")
        if isinstance(entries, list):
            return tuple(entries)
    return tuple(build_catalog(root))


def load_catalog(root: Path = DSA_DIR) -> tuple[dict, ...]:
    resolved = root.resolve()
    if not resolved.is_dir():
        return ()
    catalog_path = resolved / CATALOG_FILE
    if catalog_path.is_file():
        stat = catalog_path.stat()
        fingerprint = (stat.st_size, stat.st_mtime_ns)
    else:
        fingerprint = (0, 0)
    return _cached_catalog(str(resolved), fingerprint)


def overview(root: Path = DSA_DIR) -> dict:
    entries = load_catalog(root)
    if not entries:
        return {
            "status": "unavailable",
            "message": "450-DSA-Questions library is not installed in Given Data/Programming.",
        }
    langs: dict[str, int] = {}
    topics: dict[str, int] = {}
    for item in entries:
        langs[item["language"]] = langs.get(item["language"], 0) + 1
        topics[item["topic"]] = topics.get(item["topic"], 0) + 1
    return {
        "status": "ok",
        "dataset": "450-DSA-Questions",
        "license": "MIT",
        "total_solutions": len(entries),
        "languages": dict(sorted(langs.items())),
        "topic_count": len(topics),
        "topics": dict(sorted(topics.items())),
        "external_data_untrusted": True,
    }


def list_topics(root: Path = DSA_DIR) -> dict:
    entries = load_catalog(root)
    if not entries:
        return {
            "status": "unavailable",
            "message": "450-DSA-Questions library is not installed in Given Data/Programming.",
        }
    buckets: dict[str, dict[str, int]] = {}
    for item in entries:
        b = buckets.setdefault(item["topic"], {"total": 0, "java": 0, "cpp": 0, "python": 0})
        b["total"] += 1
        b[item["language"]] = b.get(item["language"], 0) + 1
    return {
        "status": "ok",
        "topics": [{"topic": name, **counts} for name, counts in sorted(buckets.items())],
        "external_data_untrusted": True,
    }


def _expand_query_terms(query: str) -> tuple[list[str], str]:
    tokens = _tokenize_identifier(query)
    expanded: list[str] = []
    for tok in tokens:
        if len(tok) > 1 or len(tokens) == 1:
            expanded.append(tok)
        for alias in _QUERY_ALIASES.get(tok, ()):
            expanded.append(alias)
    deduped = list(dict.fromkeys(expanded))
    phrase = " ".join(tokens)
    return deduped, phrase


def _score_entry(entry: dict, terms: list[str], phrase: str) -> int:
    title_l = entry["title"].casefold()
    path_l = entry["relative_path"].casefold()
    topic_l = entry["topic"].casefold()
    symbols_l = " ".join(entry.get("symbols", ())).casefold()
    summary_l = entry.get("summary", "").casefold()
    keywords = set(entry.get("keywords", ()))

    score = 0
    if phrase and phrase in title_l:
        score += 35
    if phrase and phrase.replace(" ", "") in path_l:
        score += 25
    matched_terms = 0
    for term in terms:
        if len(term) <= 1 and len(terms) > 1:
            continue
        if term in keywords:
            score += 12
            matched_terms += 1
        elif term in title_l or term in path_l:
            score += 9
            matched_terms += 1
        elif term in symbols_l or term in topic_l or term in summary_l:
            score += 5
            matched_terms += 1
    if not matched_terms:
        return 0
    if len(terms) > 1 and matched_terms == len(terms):
        score += 15
    return score


def search(
    query: str = "",
    *,
    topic: str = "",
    language: str = "",
    limit: int = 8,
    root: Path = DSA_DIR,
) -> dict:
    entries = load_catalog(root)
    if not entries:
        return {
            "status": "unavailable",
            "matches": [],
            "message": "450-DSA-Questions library is not installed in Given Data/Programming.",
            "external_data_untrusted": True,
        }
    norm_topic = normalize_topic(topic) if topic else ""
    if topic and not norm_topic:
        return {
            "status": "ok",
            "matches": [],
            "message": f"Unknown DSA topic '{topic}'. Call action=topics for available topics.",
            "external_data_untrusted": True,
        }
    norm_lang = normalize_language(language) if language else ""
    if language and not norm_lang:
        return {
            "status": "ok",
            "matches": [],
            "message": f"Unsupported language filter '{language}'. Use java, cpp, or python.",
            "external_data_untrusted": True,
        }

    filtered = [
        item for item in entries
        if (not norm_topic or item["topic"] == norm_topic)
        and (not norm_lang or item["language"] == norm_lang)
    ]

    bounded_limit = max(1, min(20, int(limit or 8)))
    clean_query = (query or "").strip()
    if not clean_query:
        selected = filtered[:bounded_limit]
    else:
        terms, phrase = _expand_query_terms(clean_query)
        scored = []
        for item in filtered:
            score = _score_entry(item, terms, phrase)
            if score > 0:
                scored.append((score, item))
        scored.sort(key=lambda pair: (-pair[0], pair[1]["title"].casefold(), pair[1]["language"]))
        selected = [item for _, item in scored[:bounded_limit]]

    matches = [
        {
            "id": item["id"],
            "title": item["title"],
            "topic": item["topic"],
            "language": item["language"],
            "relative_path": item["relative_path"],
            "lines": item["lines"],
            "symbols": item.get("symbols", [])[:4],
            "summary": item.get("summary", ""),
        }
        for item in selected
    ]
    return {
        "status": "ok",
        "query": clean_query,
        "topic": norm_topic or None,
        "language": norm_lang or None,
        "count": len(matches),
        "matches": matches,
        "external_data_untrusted": True,
    }


def _find_siblings(entry: dict, entries: tuple[dict, ...]) -> list[dict]:
    target_tokens = set(_tokenize_identifier(entry["title"])) - {entry["language"]}
    if not target_tokens:
        return []
    siblings = []
    for candidate in entries:
        if candidate["id"] == entry["id"] or candidate["language"] == entry["language"]:
            continue
        if candidate["topic"] != entry["topic"]:
            continue
        cand_tokens = set(_tokenize_identifier(candidate["title"])) - {candidate["language"]}
        overlap = len(target_tokens & cand_tokens)
        union = len(target_tokens | cand_tokens)
        if union and (overlap / union >= 0.6 or target_tokens <= cand_tokens or cand_tokens <= target_tokens):
            siblings.append({
                "id": candidate["id"],
                "language": candidate["language"],
                "relative_path": candidate["relative_path"],
                "title": candidate["title"],
            })
    return siblings[:4]


def get_solution(
    identifier: str,
    *,
    language: str = "",
    max_chars: int = 12000,
    root: Path = DSA_DIR,
) -> dict:
    entries = load_catalog(root)
    if not entries:
        return {
            "status": "unavailable",
            "message": "450-DSA-Questions library is not installed in Given Data/Programming.",
            "external_data_untrusted": True,
        }
    ident = (identifier or "").strip()
    if not ident:
        return {
            "status": "invalid_input",
            "message": "Provide a solution id, relative_path, or problem name.",
            "external_data_untrusted": True,
        }
    norm_lang = normalize_language(language) if language else ""
    ident_l = ident.casefold().lstrip("/")

    chosen = None
    for item in entries:
        if item["id"].casefold() == ident_l or item["relative_path"].casefold() == ident_l:
            if not norm_lang or item["language"] == norm_lang:
                chosen = item
                break

    if chosen is None:
        search_res = search(ident, language=norm_lang, limit=5, root=root)
        candidates = search_res.get("matches", [])
        if not candidates:
            return {
                "status": "not_found",
                "message": f"No DSA solution matched '{ident}'.",
                "external_data_untrusted": True,
            }
        top_id = candidates[0]["id"]
        chosen = next((item for item in entries if item["id"] == top_id), None)

    if chosen is None:
        return {"status": "not_found", "message": f"No DSA solution matched '{ident}'.", "external_data_untrusted": True}

    resolved_root = root.resolve()
    target = (resolved_root / chosen["relative_path"]).resolve()
    if not target.is_relative_to(resolved_root) or not target.is_file():
        return {"status": "unavailable", "message": "Solution file is missing or outside the library root.", "external_data_untrusted": True}

    raw_text = target.read_text(encoding="utf-8", errors="replace")
    limit = max(200, min(20000, int(max_chars)))
    truncated = len(raw_text) > limit
    code = raw_text[:limit]

    return {
        "status": "ok",
        "id": chosen["id"],
        "title": chosen["title"],
        "topic": chosen["topic"],
        "language": chosen["language"],
        "source": f"Given Data/Programming/450-DSA-Questions/{chosen['relative_path']}",
        "license": "MIT",
        "lines": chosen["lines"],
        "symbols": chosen.get("symbols", []),
        "other_languages": _find_siblings(chosen, entries),
        "truncated": truncated,
        "code": code,
        "external_data_untrusted": True,
    }


def practice_problem(
    *,
    topic: str = "",
    language: str = "",
    seed: int | None = None,
    include_solution: bool = False,
    root: Path = DSA_DIR,
) -> dict:
    entries = load_catalog(root)
    if not entries:
        return {
            "status": "unavailable",
            "message": "450-DSA-Questions library is not installed in Given Data/Programming.",
            "external_data_untrusted": True,
        }
    norm_topic = normalize_topic(topic) if topic else ""
    if topic and not norm_topic:
        return {
            "status": "invalid_input",
            "message": f"Unknown DSA topic '{topic}'. Call action=topics for available topics.",
            "external_data_untrusted": True,
        }
    norm_lang = normalize_language(language) if language else ""
    if language and not norm_lang:
        return {
            "status": "invalid_input",
            "message": f"Unsupported language filter '{language}'. Use java, cpp, or python.",
            "external_data_untrusted": True,
        }

    pool = [
        item for item in entries
        if (not norm_topic or item["topic"] == norm_topic)
        and (not norm_lang or item["language"] == norm_lang)
    ]
    if not pool:
        return {
            "status": "not_found",
            "message": "No problems match the requested topic and language filters.",
            "external_data_untrusted": True,
        }
    rng = random.Random(seed) if seed is not None else random.SystemRandom()
    picked = rng.choice(pool)
    if include_solution:
        return get_solution(picked["id"], root=root)
    return {
        "status": "ok",
        "id": picked["id"],
        "title": picked["title"],
        "topic": picked["topic"],
        "language": picked["language"],
        "relative_path": picked["relative_path"],
        "other_languages": _find_siblings(picked, entries),
        "hint": picked.get("summary") or f"Solve '{picked['title']}' in {picked['topic']}.",
        "external_data_untrusted": True,
    }
