"""User-initiated market-source research without X account access."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import re
import sqlite3
from urllib.parse import urlsplit

from core.background_tasks import checkpoint
from core.local_data import RESEARCH_DIR

DATABASE = RESEARCH_DIR / "x-watchlists.sqlite3"
SOURCES = {
    "India": ("nseindia.com", "bseindia.com", "sebi.gov.in", "rbi.org.in"),
    "Global": ("federalreserve.gov", "bls.gov", "bea.gov", "eia.gov", "imf.org"),
}
AUTHORITIES = {
    "India": {
        "rbi|reserve bank of india": "rbi.org.in", "sebi": "sebi.gov.in",
        "nse": "nseindia.com", "bse": "bseindia.com",
    },
    "Global": {
        "fed|federal reserve|fomc": "federalreserve.gov", "bls": "bls.gov",
        "bea": "bea.gov", "eia": "eia.gov", "imf": "imf.org",
    },
}


def watchlist(action, name="", topic="", market="India"):
    DATABASE.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(DATABASE)) as db, db:
        db.execute("CREATE TABLE IF NOT EXISTS watchlists (name TEXT PRIMARY KEY COLLATE NOCASE, topic TEXT, market TEXT)")
        if action == "save":
            if not name or len(name) > 75 or not topic or len(topic) > 220 or market not in SOURCES:
                raise ValueError("Give a watchlist name, public research topic, and India or Global source set.")
            db.execute("INSERT OR REPLACE INTO watchlists VALUES (?, ?, ?)", (name, topic, market))
            return "Research watchlist saved. Run it whenever you want a fresh check."
        if action == "delete":
            return bool(db.execute("DELETE FROM watchlists WHERE name = ?", (name,)).rowcount)
        if action == "get":
            return db.execute("SELECT topic,market FROM watchlists WHERE name = ?", (name,)).fetchone()
        return db.execute("SELECT name,topic,market FROM watchlists ORDER BY name").fetchall()


def research(topic, market, *, save=False):
    from actions.web_search import _ddg_search, _run_bounded, _save_research_note

    if market not in SOURCES or not topic or len(topic) > 220:
        raise ValueError("Give a public market topic and an India or Global source set.")
    if re.search(r"(?i)\bsite\s*:|https?://", topic):
        raise ValueError("Give a plain topic. Sierra selects the official source domains.")
    sources = {}
    lines = []
    explicit = [host for names, host in AUTHORITIES[market].items()
                if re.search(rf"\b(?:{names})\b", topic, re.IGNORECASE)]
    hosts = explicit or SOURCES[market]
    checkpoint("Searching official market sources")

    def find(domain):
        return _run_bounded(lambda: _ddg_search(f"{topic} site:{domain}", max_results=3),
                            timeout=7, label="Official market sources")

    with ThreadPoolExecutor(max_workers=len(hosts)) as workers:
        matches = list(workers.map(find, hosts))
    for domain, items in zip(hosts, matches):
        checkpoint(f"Checking links from {domain}")
        for entry in items or []:
            url = entry.get("url") or ""
            try:
                parsed = urlsplit(url)
                host = parsed.hostname or ""
                trusted = (parsed.scheme == "https" and parsed.username is None
                           and (host == domain or host.endswith("." + domain)))
            except ValueError:
                continue
            if not trusted or url in sources:
                continue
            title = " ".join(str(entry.get("title") or domain).split())[:200]
            snippet = " ".join(str(entry.get("snippet") or "").split())[:300]
            sources[url] = title
            lines.append(f"- Official-source candidate · {title}\n  {url}\n  {snippet}")
    if not sources:
        return "No results: No official-source matches. A broader query may help."
    checkpoint("Preparing source links")
    body = ("Partial official-source search results. The excerpts are search-index snippets. "
            "Open the sources to confirm the claim, date, instrument and context.\n\n" + "\n".join(lines))
    return _save_research_note(topic, body, sources) if save else body
