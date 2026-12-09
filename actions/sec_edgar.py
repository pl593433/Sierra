"""Look up SEC EDGAR company filings from public SEC endpoints."""

import json
import math
import re
from threading import Lock
import time

import requests

_SEC = "https://www.sec.gov"
_DATA = "https://data.sec.gov"
_HEADERS = {"User-Agent": "SierraDesktop/1.0 (SEC EDGAR filings viewer)", "Accept": "application/json"}
_REQUEST_LOCK = Lock()
_CACHE_LOCK = Lock()
_next_request = 0.0
_tickers = {}
_tickers_at = 0.0


class EdgarError(Exception):
    pass


def _get(url, *, max_bytes=None):
    global _next_request
    with _REQUEST_LOCK:
        time.sleep(max(0.0, _next_request - time.monotonic()))
        _next_request = time.monotonic() + 0.2
    with requests.get(url, headers=_HEADERS, timeout=(5, 15),
                      allow_redirects=False, stream=max_bytes is not None) as response:
        if response.status_code == 429:
            raise EdgarError("SEC EDGAR is rate limiting requests. Try again later.")
        if response.status_code == 403:
            raise EdgarError("SEC EDGAR denied automated access from this connection.")
        if response.status_code != 200:
            raise EdgarError(f"SEC EDGAR returned HTTP {response.status_code}.")
        if max_bytes is None:
            return response.json()
        data = bytearray()
        for chunk in response.iter_content(65_536):
            if len(data)+len(chunk) > max_bytes:
                raise EdgarError("SEC concept response exceeded the local size limit.")
            data.extend(chunk)
        return json.loads(data)


def _resolve(query):
    if re.fullmatch(r"(?:CIK)?[0-9]{1,10}", query):
        cik = int(query.removeprefix("CIK"))
        if cik:
            return cik
    if not re.fullmatch(r"[A-Z][A-Z0-9.-]{0,11}", query):
        raise EdgarError("Enter a US stock ticker or SEC CIK.")
    global _tickers, _tickers_at
    with _CACHE_LOCK:
        if not _tickers or time.monotonic() - _tickers_at > 86400:
            rows = _get(f"{_SEC}/files/company_tickers.json")
            _tickers = {item["ticker"].upper(): int(item["cik_str"]) for item in rows.values()}
            _tickers_at = time.monotonic()
        cik = _tickers.get(query) or _tickers.get(query.replace(".", "-"))
    if not cik:
        raise EdgarError("Ticker not found in the SEC mapping. Use the company's CIK if available.")
    return cik


def filings(parameters):
    if parameters.get("operation") == "concept":
        return company_concept(parameters)
    if parameters.get("operation", "filings") != "filings":
        return {"status":"error","message":"Choose filings or concept."}
    query = parameters.get("query", "")
    form = parameters.get("form", "")
    count = parameters.get("count", 8)
    search_url = f"{_SEC}/edgar/search/"
    if not isinstance(query, str) or not query.strip():
        return {"status": "error", "message": "Enter a US stock ticker or SEC CIK.", "source_url": search_url}
    if not isinstance(form, str) or (form and not re.fullmatch(r"[A-Za-z0-9 /-]{1,25}", form.strip())):
        return {"status": "error", "message": "Use a form code such as 10-K, 10-Q or 8-K."}
    if type(count) is not int or not 1 <= count <= 25:
        return {"status": "error", "message": "Choose between 1 and 25 filings."}
    try:
        cik = _resolve(query.strip().upper())
        search_url = f"{_SEC}/edgar/browse/?CIK={cik}"
        data = _get(f"{_DATA}/submissions/CIK{cik:010d}.json")
        recent = data["filings"]["recent"]
        forms = recent["form"]
        results = []
        for index, form_type in enumerate(forms):
            if form and form_type != form.strip().upper():
                continue
            accession = recent["accessionNumber"][index]
            if not re.fullmatch(r"[0-9]{10}-[0-9]{2}-[0-9]{6}", accession):
                continue
            directory = f"{_SEC}/Archives/edgar/data/{cik}/{accession.replace('-', '')}"
            document = recent["primaryDocument"][index]
            if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", document or ""):
                document = None
            results.append({
                "form": form_type, "filing_date": recent["filingDate"][index],
                "report_date": recent["reportDate"][index] or None, "accession": accession,
                "filing_url": f"{directory}/{accession}-index.htm",
                "document_url": f"{directory}/{document}" if document else None,
            })
            if len(results) == count:
                break
        return {"status": "ok", "company": data["name"], "cik": str(cik), "filings": results,
                "source_url": search_url, "external_data_untrusted": True}
    except EdgarError as error:
        return {"status": "error", "message": str(error), "source_url": search_url}
    except (requests.RequestException, TypeError, ValueError, KeyError, AttributeError, IndexError):
        return {"status": "error", "message": "Could not retrieve SEC EDGAR filings. Try again shortly.",
                "source_url": search_url}


_TAXONOMIES = {"us-gaap", "ifrs-full"}
_FACT_FORMS = {"10-K","10-K/A","10-Q","10-Q/A","20-F","20-F/A","40-F","40-F/A"}


def _concept_observations(payload, cik, taxonomy, tag, unit, start, end, cutoff):
    from core.financial_calendar import iso_day

    if int(payload["cik"]) != cik or payload["taxonomy"] != taxonomy or payload["tag"] != tag:
        raise EdgarError("SEC returned a concept for a different identity.")
    units = payload["units"]
    if not isinstance(units.get(unit),list):
        return []
    eligible = {}
    for item in units[unit]:
        if item.get("start") != start or item.get("end") != end:
            continue
        form = item.get("form")
        accession, filed = item.get("accn",""), item.get("filed")
        if form not in _FACT_FORMS or not re.fullmatch(r"[0-9]{10}-[0-9]{2}-[0-9]{6}",accession):
            continue
        try:
            filed_date = iso_day(filed)
            value = item["val"]
            if not iso_day(end) <= filed_date <= cutoff or type(value) not in (int,float) or not math.isfinite(value):
                continue
        except (TypeError,ValueError,KeyError,OverflowError):
            continue
        key = (filed,accession,value)
        eligible[key] = {"filed":filed,"accession":accession,"form":form,"value":value,
                         "filing_url":f"{_SEC}/Archives/edgar/data/{cik}/{accession.replace('-', '')}/{accession}-index.htm"}
    if not eligible:
        return []
    latest_date = max(row[0] for row in eligible)
    return sorted((row for key,row in eligible.items() if key[0]==latest_date),key=lambda row:row["accession"])


def company_concept(parameters):
    from core.financial_calendar import iso_day

    query, taxonomy, tag, unit = (parameters.get(k) for k in ("query","taxonomy","tag","unit"))
    start, end, as_of = (parameters.get(k) for k in ("period_start","period_end","as_of"))
    try:
        if not isinstance(query,str) or not 0 < len(query.strip()) <= 40 or taxonomy not in _TAXONOMIES:
            raise ValueError("Specify a ticker or CIK and one of us-gaap or ifrs-full.")
        if not isinstance(tag,str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,149}",tag):
            raise ValueError("Specify an exact XBRL concept tag.")
        if not isinstance(unit,str) or not re.fullmatch(r"[A-Za-z0-9/_-]{1,40}",unit):
            raise ValueError("Specify the exact XBRL unit, for example USD or USD/shares.")
        end_date, cutoff = iso_day(end),iso_day(as_of)
        if end_date > cutoff or (start is not None and iso_day(start) >= end_date):
            raise ValueError("Use consistent period dates ending at or before the as-of date.")
        cik = _resolve(query.upper().strip())
        url = f"{_DATA}/api/xbrl/companyconcept/CIK{cik:010d}/{taxonomy}/{tag}.json"
        payload = _get(url,max_bytes=8_000_000)
        selected = _concept_observations(payload,cik,taxonomy,tag,unit,start,end,cutoff)
        if not selected:
            return {"status":"data_unavailable","source_url":url,
                    "message":"No matching XBRL value was filed by that date. Verify exact concept, unit and period."}
        distinct = {row["value"] for row in selected}
        if len(selected)>25:
            return {"status":"ambiguous","source_url":url,"message":"Too many same-date candidates to verify this observation."}
        return {"status":"ok" if len(distinct)==1 else "ambiguous", "cik":str(cik),
                "taxonomy":taxonomy,"concept":tag,"unit":unit,"period_start":start,"period_end":end,
                "as_of":as_of,"value":selected[0]["value"] if len(distinct)==1 else None,
                "same_day_filings":selected,"source_url":url,"external_data_untrusted":True,
                "limitation":"Filing date precision only. Conflicting same-day versions are not ranked. Exact standard-tag match; custom, segment and alternate tags are not inferred."}
    except (EdgarError, ValueError) as exc:
        return {"status":"error","message":str(exc)}
    except (requests.RequestException, KeyError, TypeError, AttributeError, OverflowError):
        return {"status":"error","message":"SEC concept data was unavailable or invalid."}


TOOL = {
    "name": "sec_edgar",
    "description": (
        "Look up recent SEC EDGAR company filings by US ticker or SEC CIK. Filter by form such as 10-K, 10-Q or 8-K. "
        "Choose operation concept to retrieve a point-in-time exact standard XBRL tag and unit; provide exact fiscal period and as_of cutoff. Cite the official filing link."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "operation": {"type":"STRING","enum":["filings","concept"]},
            "taxonomy": {"type":"STRING","enum":["us-gaap","ifrs-full"]},
            "tag": {"type":"STRING","description":"Exact XBRL tag for concept lookup."},
            "unit": {"type":"STRING","description":"Exact unit, e.g. USD or USD/shares."},
            "period_start": {"type":"STRING","description":"ISO fiscal start for duration facts; omit for an instant balance."},
            "period_end": {"type":"STRING","description":"Exact ISO fiscal period end."},
            "as_of": {"type":"STRING","description":"ISO filing date cutoff, inclusive."},
            "query": {"type": "STRING", "description": "US ticker or SEC Central Index Key (CIK)."},
            "form": {"type": "STRING", "description": "Optional exact form code such as 10-K."},
            "count": {"type": "INTEGER", "description": "Number of recent filings, up to 25."},
        },
        "required": ["query"],
    },
    "handler": filings,
}
