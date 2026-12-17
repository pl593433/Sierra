"""Multi-source research planning, credibility/recency evaluation, contradiction detection, and citation verification."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime, timezone
import re
from typing import Any
from urllib.parse import urlsplit

from core.runtime_events import Event, EventKind
from core.security_policy import public_source_key, scan_prompt_injection

_URL_RE = re.compile(r"https?://[^\s<>\"\]})]+", re.I)
_YEAR_RE = re.compile(r"\b(19\d{2}|20[0-3]\d)\b")
_STOP_WORDS = frozenset({
    "the", "and", "for", "with", "that", "this", "from", "into", "about", "what", "when", "where",
    "which", "their", "there", "have", "been", "were", "will", "would", "could", "should", "also",
    "more", "than", "such", "some", "other", "http", "https", "www",
})

_DOMAIN_SCORES: tuple[tuple[str, float, str], ...] = (
    (".gov", 0.95, "primary_official"),
    (".edu", 0.90, "academic_institutional"),
    ("arxiv.org", 0.90, "academic_preprint"),
    ("sec.gov", 0.95, "primary_official"),
    ("fred.stlouisfed.org", 0.95, "primary_official"),
    ("data.worldbank.org", 0.92, "primary_official"),
    ("docs.python.org", 0.92, "official_documentation"),
    ("en.wikipedia.org", 0.78, "established_reference"),
    ("openlibrary.org", 0.76, "established_reference"),
)


@dataclass(frozen=True, slots=True)
class ResearchSubquery:
    query: str
    source_tool: str
    priority: int = 1


@dataclass(frozen=True, slots=True)
class ResearchPlan:
    topic: str
    domain: str
    subqueries: tuple[ResearchSubquery, ...]


def classify_domain(query: str) -> str:
    q = str(query or "").casefold()
    if any(k in q for k in ("arxiv", "paper", "study", "theorem", "neural", "quantum", "biology", "physics", "journal")):
        return "scientific"
    if any(k in q for k in ("gdp", "inflation", "sec", "10-k", "10-q", "fed", "interest rate", "cpi", "macro", "earnings")):
        return "financial_economic"
    if any(k in q for k in ("python", "api", "library", "framework", "compiler", "rust", "typescript", "sql", "code")):
        return "programming"
    return "general"


def plan_research(query: str) -> ResearchPlan:
    """Decompose a topic into domain-aligned subqueries prioritizing primary sources."""
    topic = " ".join(str(query or "").split()).strip()
    if not topic:
        raise ValueError("Research query cannot be empty.")
    domain = classify_domain(topic)
    subs: list[ResearchSubquery] = []
    if domain == "scientific":
        subs.append(ResearchSubquery(topic, "arxiv_search", priority=1))
        subs.append(ResearchSubquery(topic, "wikipedia", priority=2))
        subs.append(ResearchSubquery(f"{topic} primary paper", "open_library", priority=3))
    elif domain == "financial_economic":
        subs.append(ResearchSubquery(topic, "sec_edgar", priority=1))
        subs.append(ResearchSubquery(topic, "fred", priority=1))
        subs.append(ResearchSubquery(topic, "world_bank", priority=2))
        subs.append(ResearchSubquery(topic, "wikipedia", priority=3))
    elif domain == "programming":
        subs.append(ResearchSubquery(topic, "wikipedia", priority=1))
        subs.append(ResearchSubquery(topic, "arxiv_search", priority=2))
        subs.append(ResearchSubquery(topic, "open_library", priority=2))
    else:
        subs.append(ResearchSubquery(topic, "wikipedia", priority=1))
        subs.append(ResearchSubquery(topic, "open_library", priority=2))
    return ResearchPlan(topic=topic, domain=domain, subqueries=tuple(subs))


def evaluate_credibility(url: str, source_type: str = "") -> dict[str, Any]:
    """Score public source credibility deterministically from domain provenance."""
    key = public_source_key(url)
    if key is None:
        return {"score": 0.0, "tier": "rejected", "host": ""}
    host = key[1]
    for pattern, score, tier in _DOMAIN_SCORES:
        if host == pattern or host.endswith(pattern):
            return {"score": score, "tier": tier, "host": host}
    if source_type in {"official", "academic"}:
        return {"score": 0.85, "tier": "verified_source", "host": host}
    return {"score": 0.55, "tier": "general_web", "host": host}


def evaluate_recency(published: str | int | None, *, current_year: int | None = None) -> dict[str, Any]:
    """Classify source recency from year or ISO date metadata."""
    ref_year = current_year or datetime.now(timezone.utc).year
    year = None
    if isinstance(published, int) and 1800 <= published <= 2100:
        year = published
    elif isinstance(published, str):
        match = _YEAR_RE.search(published)
        if match:
            year = int(match.group(1))
    if year is None:
        return {"year": None, "freshness": "undated", "age_years": None}
    age = max(0, ref_year - year)
    freshness = "recent" if age <= 2 else "aging" if age <= 5 else "historical"
    return {"year": year, "freshness": freshness, "age_years": age}


def deduplicate_sources(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Deduplicate retrieved source records by canonical public URL key and summary fingerprint."""
    deduped: list[dict[str, Any]] = []
    seen_keys: set[tuple[str, str, str, str]] = set()
    seen_summaries: set[str] = set()
    for item in records:
        if not isinstance(item, dict):
            continue
        url = str(item.get("url") or "").strip()
        key = public_source_key(url)
        if key is None or key in seen_keys:
            continue
        summary = " ".join(str(item.get("summary") or item.get("abstract") or "").casefold().split())[:200]
        if summary and summary in seen_summaries:
            continue
        seen_keys.add(key)
        if summary:
            seen_summaries.add(summary)
        enriched = dict(item)
        enriched["credibility"] = evaluate_credibility(url, str(item.get("source_type") or ""))
        enriched["recency"] = evaluate_recency(item.get("published") or item.get("first_published") or item.get("year"))
        deduped.append(enriched)
    deduped.sort(key=lambda r: -r["credibility"]["score"])
    return deduped


def detect_contradictions(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Detect conflicting numeric assertions or polarity differences across independent sources."""
    contradictions: list[dict[str, Any]] = []
    claims: list[tuple[str, set[str], set[str], bool]] = []
    for rec in records:
        url = str(rec.get("url") or "")
        text = f"{rec.get('title', '')} {rec.get('summary', '') or rec.get('abstract', '')}".casefold()
        scan = scan_prompt_injection(text)
        if not scan.is_clean and scan.threat_level.value in {"high", "critical"}:
            continue
        words = {w for w in re.findall(r"[a-z]{4,}", text) if w not in _STOP_WORDS}
        nums = set(re.findall(r"\b\d+(?:\.\d+)?%?\b", text))
        negated = bool(re.search(r"\b(?:not|never|no|false|disproven|refuted|contradicted)\b", text))
        claims.append((url, words, nums, negated))

    for i in range(len(claims)):
        url_a, words_a, nums_a, neg_a = claims[i]
        for j in range(i + 1, len(claims)):
            url_b, words_b, nums_b, neg_b = claims[j]
            overlap = words_a & words_b
            if len(overlap) < 2:
                continue
            if nums_a and nums_b and nums_a != nums_b and not (nums_a <= nums_b or nums_b <= nums_a):
                contradictions.append({
                    "kind": "numeric_mismatch",
                    "shared_terms": sorted(overlap)[:6],
                    "sources": [url_a, url_b],
                    "values": [sorted(nums_a)[:4], sorted(nums_b)[:4]],
                })
            elif neg_a != neg_b:
                contradictions.append({
                    "kind": "polarity_mismatch",
                    "shared_terms": sorted(overlap)[:6],
                    "sources": [url_a, url_b],
                })
    return contradictions


def verify_claim_citations(report_text: str, evidence_records: list[dict[str, Any]]) -> dict[str, Any]:
    """Verify cited URLs exist in retrieved evidence AND cited sentences overlap source text."""
    by_key: dict[tuple[str, str, str, str], str] = {}
    for rec in evidence_records:
        if not isinstance(rec, dict):
            continue
        url = str(rec.get("url") or "")
        key = public_source_key(url)
        if key is not None:
            excerpt = f"{rec.get('title', '')} {rec.get('summary', '') or rec.get('abstract', '')}"
            by_key[key] = excerpt.casefold()

    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+|\n+", str(report_text or "")) if s.strip()]
    unsupported_urls: list[str] = []
    supported_claims = 0
    unverified_claims = 0
    total_cited_sentences = 0

    for sentence in sentences:
        urls = [u.rstrip(".,;:") for u in _URL_RE.findall(sentence)]
        if not urls:
            continue
        total_cited_sentences += 1
        sent_tokens = {w for w in re.findall(r"[a-z0-9]{3,}", _URL_RE.sub("", sentence).casefold()) if w not in _STOP_WORDS}
        matched_any = False
        for u in urls:
            key = public_source_key(u)
            if key is None or key not in by_key:
                unsupported_urls.append(u)
                continue
            src_tokens = {w for w in re.findall(r"[a-z0-9]{3,}", by_key[key]) if w not in _STOP_WORDS}
            if not sent_tokens or len(sent_tokens & src_tokens) >= 1:
                matched_any = True
        if matched_any:
            supported_claims += 1
        else:
            unverified_claims += 1

    return {
        "total_cited_sentences": total_cited_sentences,
        "supported_claims": supported_claims,
        "unverified_claims": unverified_claims,
        "unsupported_urls": unsupported_urls,
        "verified": total_cited_sentences > 0 and not unsupported_urls and unverified_claims == 0,
    }


def _extract_records(tool: str, payload: Any) -> list[dict[str, Any]]:
    if not isinstance(payload, dict) or payload.get("status") in {"error", "failed", "denied", "unavailable"}:
        return []
    for field in ("articles", "books", "papers", "results", "records"):
        rows = payload.get(field)
        if isinstance(rows, list):
            out = []
            for row in rows[:4]:
                if isinstance(row, dict):
                    out.append({
                        "url": str(row.get("url") or ""),
                        "title": str(row.get("title") or ""),
                        "summary": str(row.get("summary") or row.get("abstract") or ""),
                        "published": row.get("first_published") or row.get("published") or row.get("year"),
                        "source_type": "academic" if tool == "arxiv_search" else "official" if tool in {"sec_edgar", "fred", "world_bank"} else "reference",
                    })
            return out
    return []


def execute_research(
    query: str,
    actions,
    *,
    events=None,
    correlation: str = "research",
) -> dict[str, Any]:
    """Run parallel query decomposition, deduplication, credibility/recency evaluation, and contradiction checks."""
    plan = plan_research(query)
    if events is not None:
        events.publish(Event(EventKind.RESEARCH, correlation, "running", plan.domain, provenance="research_engine"))

    raw_records: list[dict[str, Any]] = []

    def fetch_sub(sub: ResearchSubquery) -> list[dict[str, Any]]:
        if not actions.has(sub.source_tool):
            return []
        res = actions.run(sub.source_tool, {"query": sub.query})
        return _extract_records(sub.source_tool, res)

    with ThreadPoolExecutor(max_workers=3, thread_name_prefix="sierra-research") as pool:
        for batch in pool.map(fetch_sub, plan.subqueries):
            raw_records.extend(batch)

    sources = deduplicate_sources(raw_records)
    contradictions = detect_contradictions(sources)

    if events is not None:
        events.publish(Event(EventKind.RESEARCH, correlation, "done", plan.domain, provenance="research_engine"))

    return {
        "status": "ok",
        "topic": plan.topic,
        "domain": plan.domain,
        "subqueries": [{"tool": s.source_tool, "query": s.query} for s in plan.subqueries],
        "sources": sources,
        "contradictions": contradictions,
    }


__all__ = [
    "ResearchPlan",
    "ResearchSubquery",
    "classify_domain",
    "deduplicate_sources",
    "detect_contradictions",
    "evaluate_credibility",
    "evaluate_recency",
    "execute_research",
    "plan_research",
    "verify_claim_citations",
]
