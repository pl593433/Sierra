"""Multi-chart screen segmentation, per-panel identity recognition, and persistent chart registry.

Additive visual intelligence layer over ``core.trading_chart_geometry`` and
``core.trading_screen``. Strictly read-only, privacy-gated (when a screen
ticket is supplied), and conservative: never infers an instrument solely from
candle shape or colour, and never assigns an option premium chart to an index.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import io
import math
import re
import shutil
import subprocess
from statistics import linear_regression, median
import threading
import time
from typing import Any

from core.screen_privacy import access as screen_access
from core.trading_chart_geometry import geometry as detect_candle_geometry
from core.trading_intelligence import TIMEFRAMES, number

# ── Instrument, Option, Timeframe & Indicator Parsing Patterns ───────────────

_EXCHANGE_SYMBOL_RE = re.compile(
    r"\b(?P<exchange>NSE|BSE|MCX|NFO|CDS|NCOM|NYSE|NASDAQ|CME|COMEX|FOREX|BINANCE|COINBASE)"
    r":(?P<ticker>[A-Z0-9][A-Z0-9_.&-]{1,48})\b",
    re.I,
)
_OPTION_HEADER_RE = re.compile(
    r"\b(?P<underlying>NIFTY\s*50|BANKNIFTY|BANK\s*NIFTY|FINNIFTY|MIDCPNIFTY|SENSEX|NIFTY|"
    r"[A-Z]{2,15})"
    r"(?:\s+(?P<expiry>\d{1,2}\s*[A-Z]{3}(?:\s*\d{2,4})?|\d{2}[A-Z]{3}\d{2}|\d{2}[A-Z]{3}))?"
    r"\s+(?P<strike>\d{3,6}(?:\.\d{1,2})?)\s*(?P<opt_type>CE|PE|CALL|PUT)\b",
    re.I,
)
_COMPACT_OPTION_RE = re.compile(
    r"\b(?:(?P<exchange>NSE|NFO|BSE):)?(?P<underlying>NIFTY|BANKNIFTY|FINNIFTY|MIDCPNIFTY|SENSEX|[A-Z]{2,12})"
    r"(?P<expiry>\d{2}[A-Z]{3}\d{0,2}|\d{4,6})?(?P<strike>\d{3,6})(?P<opt_type>CE|PE)\b",
    re.I,
)
_FUTURES_RE = re.compile(
    r"\b(?:(?P<exchange>NSE|NFO|BSE|MCX):)?(?P<underlying>NIFTY|BANKNIFTY|FINNIFTY|MIDCPNIFTY|SENSEX|[A-Z]{2,12})"
    r"(?:\s+|\d{2}[A-Z]{3}\d{0,2}|\d{2}[A-Z]{3})?(?:FUT|FUTURES?)\b",
    re.I,
)
_KNOWN_INDEX_ALIASES: dict[str, tuple[str, str]] = {
    "NIFTY 50": ("NSE:NIFTY50-INDEX", "NSE"),
    "NIFTY50": ("NSE:NIFTY50-INDEX", "NSE"),
    "NIFTY50-INDEX": ("NSE:NIFTY50-INDEX", "NSE"),
    "NIFTY": ("NSE:NIFTY50-INDEX", "NSE"),
    "NIFTY BANK": ("NSE:NIFTYBANK-INDEX", "NSE"),
    "BANKNIFTY": ("NSE:NIFTYBANK-INDEX", "NSE"),
    "NIFTYBANK-INDEX": ("NSE:NIFTYBANK-INDEX", "NSE"),
    "FINNIFTY": ("NSE:FINNIFTY-INDEX", "NSE"),
    "NIFTY FIN SERVICE": ("NSE:FINNIFTY-INDEX", "NSE"),
    "MIDCPNIFTY": ("NSE:MIDCPNIFTY-INDEX", "NSE"),
    "SENSEX": ("BSE:SENSEX-INDEX", "BSE"),
    "INDIA VIX": ("NSE:INDIAVIX-INDEX", "NSE"),
    "INDIAVIX": ("NSE:INDIAVIX-INDEX", "NSE"),
}
_INDEX_RE = re.compile(
    r"\b(NIFTY\s*50|NIFTY50(?:-INDEX)?|NIFTY\s*BANK|BANKNIFTY|NIFTYBANK(?:-INDEX)?|"
    r"NIFTY\s*FIN\s*SERVICE|FINNIFTY|MIDCPNIFTY|SENSEX|INDIA\s*VIX|INDIAVIX|NIFTY)\b",
    re.I,
)
_TIMEFRAME_RE = re.compile(
    r"(?:\b(?:Timeframe|Interval|TF)\s*[:=]?\s*|\b)(?P<num>1|2|3|5|10|15|30|45|60|120|240)\s*"
    r"(?P<unit>m|min|mins|minute|minutes|h|hr|hrs|hour|hours)\b"
    r"|\b(?P<day>1\s*D|D|1\s*W|W)\b",
    re.I,
)
_CHART_TYPE_RE = re.compile(r"\b(heikin\s*ashi|candlestick|candles|ohlc|line\s*chart|renko|area)\b", re.I)
_INDICATOR_RE = re.compile(
    r"\b(RSI|MACD|VWAP|EMA|SMA|ADX|ATR|Bollinger\s*Bands?|BB|Supertrend|Pivot|CPR|Stochastic|Volume|OI)\b",
    re.I,
)
_LTP_RE = re.compile(
    r"\b(?:LTP|LAST|CLOSE|CLOSED\s+(?:BAR\s+)?CLOSE|PRICE)\s*[:=]?\s*([0-9][0-9,]*(?:\.[0-9]{1,4})?)\b",
    re.I,
)
_AXIS_PRICE_RE = re.compile(r"[0-9][0-9,]{0,10}(?:\.[0-9]{1,6})?")
_AXIS_TIME_RE = re.compile(r"(?:[01]?\d|2[0-3]):[0-5]\d")
_TRADING_PANEL_RE = re.compile(
    r"\b(?:positions?|orders?|holdings?|orderbook|watchlist|p&l|pnl|mtm|avg\.?\s*price|"
    r"net\s*qty|buy\s*avg|sell\s*avg|unrealized|realized|margin)\b",
    re.I,
)

# Typical underlying price floors used only as a *conflict guard* (never as sole ID)
_TYPICAL_INDEX_FLOOR: dict[str, float] = {
    "NSE:NIFTY50-INDEX": 5000.0,
    "NSE:NIFTYBANK-INDEX": 10000.0,
    "NSE:FINNIFTY-INDEX": 5000.0,
    "NSE:MIDCPNIFTY-INDEX": 2500.0,
    "BSE:SENSEX-INDEX": 15000.0,
}


def _normalize_timeframe(raw_num: str | None, raw_unit: str | None, raw_day: str | None = None) -> str | None:
    if raw_day:
        d = raw_day.replace(" ", "").upper()
        return "1d" if d in {"1D", "D"} else "1w" if d in {"1W", "W"} else None
    if not raw_num or not raw_unit:
        return None
    u = raw_unit.lower()
    if u.startswith("h"):
        return f"{int(raw_num)}h"
    if u.startswith("m"):
        val = int(raw_num)
        if val == 60:
            return "1h"
        if val == 240:
            return "4h"
        return f"{val}m"
    return None


def normalize_instrument_text(text: str) -> dict[str, Any]:
    """Parse instrument identity from header/title text without guessing from candles."""
    sample = " ".join(str(text or "").split())
    if not sample:
        return {"identified": False, "instrument_type": "unknown", "evidence": []}

    # 1. Explicit option header (highest priority so 'NIFTY 24500 CE' never maps to index!)
    opt_match = _OPTION_HEADER_RE.search(sample) or _COMPACT_OPTION_RE.search(sample)
    if opt_match:
        groups = opt_match.groupdict()
        underlying_raw = re.sub(r"\s+", "", groups["underlying"].upper())
        if underlying_raw == "NIFTY50":
            underlying_raw = "NIFTY"
        elif underlying_raw == "BANKNIFTY":
            underlying_raw = "BANKNIFTY"
        opt_raw = groups["opt_type"].upper()
        opt_type = "CE" if opt_raw in {"CE", "CALL"} else "PE"
        strike_val = float(groups["strike"])
        strike_str = str(int(strike_val)) if strike_val.is_integer() else str(strike_val)
        expiry = (groups.get("expiry") or "").upper().replace(" ", "") or None
        exchange = (groups.get("exchange") or ("BSE" if underlying_raw == "SENSEX" else "NFO")).upper()
        canonical = f"{underlying_raw} {strike_str} {opt_type}"
        symbol_match = _EXCHANGE_SYMBOL_RE.search(sample)
        symbol = symbol_match.group(0).upper() if symbol_match else (
            f"{exchange}:{underlying_raw}{expiry or ''}{strike_str}{opt_type}"
        )
        return {
            "identified": True,
            "instrument": canonical,
            "canonical_key": f"OPT:{underlying_raw}:{strike_str}:{opt_type}",
            "symbol": symbol,
            "exchange": exchange,
            "asset_class": "option",
            "instrument_type": "call_option" if opt_type == "CE" else "put_option",
            "underlying": underlying_raw,
            "option_type": opt_type,
            "strike_price": strike_val,
            "expiry": expiry,
            "evidence": [f"Matched option label '{opt_match.group(0)}'"],
        }

    # 2. Explicit futures header
    fut_match = _FUTURES_RE.search(sample)
    if fut_match:
        groups = fut_match.groupdict()
        underlying_raw = re.sub(r"\s+", "", groups["underlying"].upper())
        exchange = (groups.get("exchange") or "NFO").upper()
        symbol_match = _EXCHANGE_SYMBOL_RE.search(sample)
        symbol = symbol_match.group(0).upper() if symbol_match else f"{exchange}:{underlying_raw}-FUT"
        return {
            "identified": True,
            "instrument": f"{underlying_raw} FUT",
            "canonical_key": f"FUT:{underlying_raw}",
            "symbol": symbol,
            "exchange": exchange,
            "asset_class": "futures",
            "instrument_type": "futures",
            "underlying": underlying_raw,
            "option_type": None,
            "strike_price": None,
            "expiry": None,
            "evidence": [f"Matched futures label '{fut_match.group(0)}'"],
        }

    # 3. Explicit Exchange:Symbol
    sym_match = _EXCHANGE_SYMBOL_RE.search(sample)
    if sym_match:
        exchange = sym_match.group("exchange").upper()
        ticker = sym_match.group("ticker").upper()
        full = f"{exchange}:{ticker}"
        if ticker.endswith(("CE", "PE")):
            # Fallback option extraction from exchange symbol
            sub = _COMPACT_OPTION_RE.search(full)
            if sub:
                return normalize_instrument_text(sub.group(0))
        if "-INDEX" in ticker or full in {v[0] for v in _KNOWN_INDEX_ALIASES.values()}:
            return {
                "identified": True,
                "instrument": full,
                "canonical_key": f"IDX:{full}",
                "symbol": full,
                "exchange": exchange,
                "asset_class": "index",
                "instrument_type": "index",
                "underlying": ticker.replace("-INDEX", ""),
                "option_type": None,
                "strike_price": None,
                "expiry": None,
                "evidence": [f"Matched exchange index symbol '{full}'"],
            }
        if ticker.endswith("FUT"):
            return {
                "identified": True,
                "instrument": full,
                "canonical_key": f"FUT:{full}",
                "symbol": full,
                "exchange": exchange,
                "asset_class": "futures",
                "instrument_type": "futures",
                "underlying": ticker,
                "option_type": None,
                "strike_price": None,
                "expiry": None,
                "evidence": [f"Matched exchange futures symbol '{full}'"],
            }
        asset_class = "crypto" if exchange in {"BINANCE", "COINBASE"} else (
            "forex" if exchange == "FOREX" else "commodity" if exchange in {"MCX", "COMEX"} else "equity"
        )
        return {
            "identified": True,
            "instrument": full,
            "canonical_key": f"{asset_class[:3].upper()}:{full}",
            "symbol": full,
            "exchange": exchange,
            "asset_class": asset_class,
            "instrument_type": asset_class,
            "underlying": ticker.removesuffix("-EQ"),
            "option_type": None,
            "strike_price": None,
            "expiry": None,
            "evidence": [f"Matched exchange symbol '{full}'"],
        }

    # 4. Known index alias (only when no option/futures cue was present)
    idx_match = _INDEX_RE.search(sample)
    if idx_match:
        key = re.sub(r"\s+", " ", idx_match.group(1).upper()).strip()
        canonical_sym, exch = _KNOWN_INDEX_ALIASES.get(key, _KNOWN_INDEX_ALIASES.get(key.replace(" ", ""), (key, "NSE")))
        return {
            "identified": True,
            "instrument": canonical_sym,
            "canonical_key": f"IDX:{canonical_sym}",
            "symbol": canonical_sym,
            "exchange": exch,
            "asset_class": "index",
            "instrument_type": "index",
            "underlying": canonical_sym.split(":")[-1].replace("-INDEX", ""),
            "option_type": None,
            "strike_price": None,
            "expiry": None,
            "evidence": [f"Matched index alias '{idx_match.group(0)}'"],
        }

    return {"identified": False, "instrument_type": "unknown", "evidence": []}


# ── OCR Token Extraction (Tesseract TSV, Pre-parsed Tokens, or macOS Vision) ─


@dataclass(frozen=True)
class OCRToken:
    text: str
    left: float
    top: float
    width: float
    height: float
    conf: float

    @property
    def cx(self) -> float:
        return self.left + self.width * 0.5

    @property
    def cy(self) -> float:
        return self.top + self.height * 0.5

    @property
    def right(self) -> float:
        return self.left + self.width

    @property
    def bottom(self) -> float:
        return self.top + self.height


def parse_tsv_tokens(tsv: str) -> list[OCRToken]:
    """Parse Tesseract TSV output into bounding-boxed OCRToken objects."""
    import csv

    tokens: list[OCRToken] = []
    if not tsv:
        return tokens
    for row in csv.DictReader(io.StringIO(tsv), delimiter="\t"):
        try:
            text = (row.get("text") or "").strip()
            conf = float(row.get("conf", -1))
            if not text or not (0 <= conf <= 100):
                continue
            left = float(row.get("left", 0))
            top = float(row.get("top", 0))
            width = max(1.0, float(row.get("width", 1)))
            height = max(1.0, float(row.get("height", 1)))
            tokens.append(OCRToken(text=text, left=left, top=top, width=width, height=height, conf=conf / 100.0))
        except (TypeError, ValueError, AttributeError):
            continue
    return tokens


def coerce_tokens(ocr_input: Any) -> list[OCRToken]:
    """Normalize TSV string or list of dict/OCRToken entries into OCRTokens."""
    if isinstance(ocr_input, str):
        return parse_tsv_tokens(ocr_input)
    if not isinstance(ocr_input, (list, tuple)):
        return []
    out: list[OCRToken] = []
    for item in ocr_input:
        if isinstance(item, OCRToken):
            out.append(item)
        elif isinstance(item, dict) and item.get("text"):
            conf = float(item.get("conf", 0.9))
            if conf > 1.0:
                conf /= 100.0
            out.append(
                OCRToken(
                    text=str(item["text"]).strip(),
                    left=float(item.get("left", item.get("x", 0))),
                    top=float(item.get("top", item.get("y", 0))),
                    width=max(1.0, float(item.get("width", item.get("w", 10)))),
                    height=max(1.0, float(item.get("height", item.get("h", 10)))),
                    conf=max(0.0, min(1.0, conf)),
                )
            )
    return out


def _group_tokens_to_lines(tokens: list[OCRToken]) -> list[tuple[str, float, list[OCRToken]]]:
    """Group bounding-boxed tokens into horizontal text lines sorted top-to-bottom."""
    if not tokens:
        return []
    ordered = sorted(tokens, key=lambda t: (t.cy, t.left))
    lines: list[list[OCRToken]] = []
    for tok in ordered:
        for line in lines:
            ref = line[0]
            tol = max(6.0, max(ref.height, tok.height) * 0.65)
            if abs(tok.cy - ref.cy) <= tol:
                line.append(tok)
                break
        else:
            lines.append([tok])
    result: list[tuple[str, float, list[OCRToken]]] = []
    for line in lines:
        line.sort(key=lambda t: t.left)
        text = " ".join(t.text for t in line)
        conf = min(t.conf for t in line)
        result.append((text, conf, line))
    return result


_VISION_LOCK = threading.Lock()
_VISION_CLASSES: tuple[Any, Any, Any] | None = None


def _get_vision_classes():
    global _VISION_CLASSES
    if _VISION_CLASSES is not None:
        return _VISION_CLASSES
    with _VISION_LOCK:
        if _VISION_CLASSES is not None:
            return _VISION_CLASSES
        import objc
        from Foundation import NSData

        ns: dict[str, Any] = {}
        objc.loadBundle("Vision", ns, bundle_path="/System/Library/Frameworks/Vision.framework")
        req_cls = ns.get("VNRecognizeTextRequest")
        handler_cls = ns.get("VNImageRequestHandler")
        if req_cls and handler_cls:
            _VISION_CLASSES = (req_cls, handler_cls, NSData)
        return _VISION_CLASSES


def _run_local_ocr(image_bytes: bytes, width: int, height: int) -> tuple[list[OCRToken], str]:
    """Run available local OCR (Tesseract first, optional macOS Vision fallback)."""
    tesseract = shutil.which("tesseract")
    if tesseract:
        try:
            proc = subprocess.run(
                [tesseract, "stdin", "stdout", "--psm", "11", "tsv"],
                input=image_bytes,
                capture_output=True,
                timeout=8,
                check=True,
            )
            return parse_tsv_tokens(proc.stdout.decode("utf-8", errors="replace")), "local OCR (tesseract)"
        except (OSError, ValueError, subprocess.SubprocessError):
            pass

    # Optional macOS Vision framework (offline, built-in; gracefully degrades if unavailable)
    try:
        import sys
        if sys.platform == "darwin":
            vision = _get_vision_classes()
            if vision:
                req_cls, handler_cls, NSData = vision
                nsdata = NSData.dataWithBytes_length_(image_bytes, len(image_bytes))
                handler = handler_cls.alloc().initWithData_options_(nsdata, None)
                req = req_cls.alloc().init()
                req.setRecognitionLevel_(0)
                ok = handler.performRequests_error_([req], None)
                if ok and req.results():
                    tokens: list[OCRToken] = []
                    for obs in req.results():
                        cands = obs.topCandidates_(1)
                        if not cands:
                            continue
                        cand = cands[0]
                        box = obs.boundingBox()
                        x = box.origin.x * width
                        w = max(1.0, box.size.width * width)
                        h = max(1.0, box.size.height * height)
                        # Vision boundingBox y=0 is bottom-left; convert to top-left pixels
                        y = (1.0 - box.origin.y - box.size.height) * height
                        tokens.append(OCRToken(str(cand.string()), x, y, w, h, float(cand.confidence())))
                    if tokens:
                        return tokens, "local OCR (macOS Vision)"
    except Exception:
        pass

    return [], "OCR unavailable"


# ── Layout & Panel Segmentation ──────────────────────────────────────────────


def _iou(a: list[int], b: list[int]) -> float:
    ix0, iy0 = max(a[0], b[0]), max(a[1], b[1])
    ix1, iy1 = min(a[2], b[2]), min(a[3], b[3])
    if ix1 <= ix0 or iy1 <= iy0:
        return 0.0
    inter = (ix1 - ix0) * (iy1 - iy0)
    area_a = max(1, (a[2] - a[0]) * (a[3] - a[1]))
    area_b = max(1, (b[2] - b[0]) * (b[3] - b[1]))
    return inter / float(area_a + area_b - inter)


def _contains_center(outer: list[int], inner: list[int]) -> bool:
    cx = 0.5 * (inner[0] + inner[2])
    cy = 0.5 * (inner[1] + inner[3])
    return outer[0] <= cx <= outer[2] and outer[1] <= cy <= outer[3]


def _containment(inner: list[int], outer: list[int]) -> float:
    ix0 = max(inner[0], outer[0])
    iy0 = max(inner[1], outer[1])
    ix1 = min(inner[2], outer[2])
    iy1 = min(inner[3], outer[3])
    if ix1 <= ix0 or iy1 <= iy0:
        return 0.0
    inter = (ix1 - ix0) * (iy1 - iy0)
    area_in = max(1, (inner[2] - inner[0]) * (inner[3] - inner[1]))
    return inter / float(area_in)


def _detect_structural_boxes(pixels: Any) -> list[list[int]]:
    """Detect rectangular pane containers from strong horizontal/vertical chart dividers."""
    import cv2
    import numpy as np

    h, w = pixels.shape[:2]
    gray = cv2.cvtColor(pixels, cv2.COLOR_BGR2GRAY)
    edges = cv2.Canny(gray, 40, 120)
    contours, _ = cv2.findContours(edges, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    raw_boxes: list[list[int]] = []
    min_w, min_h = max(90, int(w * 0.16)), max(80, int(h * 0.16))
    for cnt in contours:
        x, y, bw, bh = cv2.boundingRect(cnt)
        if bw >= min_w and bh >= min_h:
            if bw > w * 0.97 and bh > h * 0.97:
                continue
            raw_boxes.append([int(x), int(y), int(x + bw), int(y + bh)])

    # Merge double-border contours (inner & outer edges of 2px dividers), keeping larger outer bounds
    raw_boxes.sort(key=lambda b: (b[2] - b[0]) * (b[3] - b[1]), reverse=True)
    boxes: list[list[int]] = []
    for box in raw_boxes:
        if any(_iou(box, kept) > 0.65 for kept in boxes):
            continue
        boxes.append(box)

    # Also inspect true pane-spanning splitters (>65% continuous edge coverage across full width/height)
    if len(boxes) <= 1:
        gray_f = gray.astype(np.float32)
        dy = np.abs(np.diff(gray_f, axis=0))
        dx = np.abs(np.diff(gray_f, axis=1))
        h_splits = [
            int(i) for i in np.flatnonzero(np.mean(dy > 8.0, axis=1) > 0.65)
            if int(h * 0.15) < i < int(h * 0.85)
        ]
        v_splits = [
            int(i) for i in np.flatnonzero(np.mean(dx > 8.0, axis=0) > 0.65)
            if int(w * 0.15) < i < int(w * 0.85)
        ]

        def _cluster_indices(idxs: list[int], min_gap: int = 18) -> list[int]:
            if not idxs:
                return []
            groups = [[idxs[0]]]
            for val in idxs[1:]:
                if val - groups[-1][-1] <= min_gap:
                    groups[-1].append(val)
                else:
                    groups.append([val])
            return [int(median(g)) for g in groups]

        hs = [0, *_cluster_indices(h_splits), h]
        vs = [0, *_cluster_indices(v_splits), w]
        if len(hs) > 2 or len(vs) > 2:
            grid_boxes: list[list[int]] = []
            for r0, r1 in zip(hs, hs[1:]):
                for c0, c1 in zip(vs, vs[1:]):
                    if (c1 - c0) >= min_w and (r1 - r0) >= min_h:
                        grid_boxes.append([c0, r0, c1, r1])
            if 2 <= len(grid_boxes) <= 8:
                for gb in grid_boxes:
                    if not any(_iou(gb, existing) > 0.65 for existing in boxes):
                        boxes.append(gb)

    # Prune inner plot sub-contours when an outer panel frame uniquely wraps that plot,
    # and prune an outer window wrapper if >=2 genuine child panels lie inside it.
    to_drop: set[int] = set()
    for i, outer in enumerate(boxes):
        children = [j for j, inner in enumerate(boxes) if j != i and _containment(inner, outer) > 0.88]
        if len(children) == 1:
            to_drop.add(children[0])
        elif len(children) >= 2:
            to_drop.add(i)
    return [b for i, b in enumerate(boxes) if i not in to_drop]


def _spatial_label(bounds: list[int], width: int, height: int, all_bounds: list[list[int]]) -> str:
    if len(all_bounds) <= 1:
        return "main"
    cx = 0.5 * (bounds[0] + bounds[2]) / max(1, width)
    cy = 0.5 * (bounds[1] + bounds[3]) / max(1, height)
    xs = [0.5 * (b[0] + b[2]) / max(1, width) for b in all_bounds]
    ys = [0.5 * (b[1] + b[3]) / max(1, height) for b in all_bounds]
    has_lr = (max(xs) - min(xs)) >= 0.22
    has_tb = (max(ys) - min(ys)) >= 0.22
    horiz = ("left" if cx < median(xs) else "right") if has_lr else ""
    vert = ("upper" if cy < median(ys) else "lower") if has_tb else ""
    if vert and horiz:
        return f"{vert}-{horiz}"
    return vert or horiz or "center"


def _subregions_for_panel(
    plot_bounds: list[int],
    container_bounds: list[int] | None,
    width: int,
    height: int,
    *,
    expand_if_tight: bool = True,
) -> dict[str, list[int]]:
    pl, pt, pr, pb = plot_bounds
    pw = max(60, pr - pl)
    ph = max(50, pb - pt)
    pad_l = max(12, int(pw * 0.08))
    pad_t = max(28, int(ph * 0.28))
    pad_r = max(52, int(pw * 0.18))
    pad_b = max(24, int(ph * 0.22))
    if container_bounds:
        cl, ct, cr, cb = container_bounds
        if expand_if_tight:
            # If detected box hugs candle plot edges without room for header/axes, expand gutters conservatively
            if pt - ct < 18:
                ct = max(0, pt - pad_t)
            if cr - pr < 24:
                cr = min(width, pr + pad_r)
            if cb - pb < 18:
                cb = min(height, pb + pad_b)
            if pl - cl < 4:
                cl = max(0, pl - pad_l)
    else:
        cl = max(0, pl - pad_l)
        ct = max(0, pt - pad_t)
        cr = min(width, pr + pad_r)
        cb = min(height, pb + pad_b)
    panel_h = max(40, cb - ct)
    header_cap = ct + max(26, min(60, int(panel_h * 0.17)))
    header_bottom = min(pt, header_cap) if pt > ct + 18 and pt <= header_cap + 24 else min(pb, header_cap)
    axis_left = max(cl, pr + 2) if cr - pr >= 28 else max(cl, int(cl + (cr - cl) * 0.84))
    time_cap = cb - max(26, min(52, int(panel_h * 0.15)))
    time_top = max(pb, time_cap) if cb - pb >= 26 else max(ct, time_cap)
    ind_bottom = min(pb, header_bottom + max(20, int((pb - pt) * 0.20)))
    return {
        "bounds_pixels": [cl, ct, cr, cb],
        "plot_bounds": [pl, pt, pr, pb],
        "header_bounds": [cl, ct, cr, header_bottom],
        "price_axis_bounds": [axis_left, max(ct, header_bottom - 4), cr, time_top],
        "time_axis_bounds": [cl, time_top, axis_left, cb],
        "indicator_strip_bounds": [cl, header_bottom, axis_left, ind_bottom],
    }


def _tokens_in_box(tokens: list[OCRToken], box: list[int], *, pad: int = 6) -> list[OCRToken]:
    x0, y0, x1, y1 = box[0] - pad, box[1] - pad, box[2] + pad, box[3] + pad
    return [t for t in tokens if x0 <= t.cx <= x1 and y0 <= t.cy <= y1]


def _extract_panel_identity(
    subregions: dict[str, list[int]],
    tokens: list[OCRToken],
    width: int,
    height: int,
    market_quotes: dict[str, dict] | None = None,
) -> dict[str, Any]:
    panel_box = subregions["bounds_pixels"]
    header_tokens = _tokens_in_box(tokens, subregions["header_bounds"], pad=8)
    ind_tokens = _tokens_in_box(tokens, subregions["indicator_strip_bounds"], pad=6)
    all_panel_tokens = _tokens_in_box(tokens, panel_box, pad=6)
    price_tokens = _tokens_in_box(tokens, subregions["price_axis_bounds"], pad=12)
    time_tokens = _tokens_in_box(tokens, subregions["time_axis_bounds"], pad=10)

    header_lines = _group_tokens_to_lines(header_tokens)
    ind_lines = _group_tokens_to_lines(ind_tokens)
    panel_lines = _group_tokens_to_lines(all_panel_tokens)

    # Parse instrument from header lines first (plus combined multi-line headers), then fall back to upper/all panel lines
    id_info: dict[str, Any] = {"identified": False, "instrument_type": "unknown", "evidence": []}
    id_confidence = 0.0
    candidate_lines = list(header_lines)
    if len(header_lines) >= 2:
        combined_hdr = " ".join(text for text, _, _ in header_lines[:2])
        combined_conf = min(conf for _, conf, _ in header_lines[:2])
        candidate_lines.append((combined_hdr, combined_conf, []))
    candidate_lines.extend(ind_lines)
    candidate_lines.extend(panel_lines)
    for line_text, conf, _ in candidate_lines:
        parsed = normalize_instrument_text(line_text)
        if parsed["identified"]:
            id_info = parsed
            id_confidence = conf
            break

    # Timeframe extraction
    tf_val: str | None = None
    tf_conf = 0.0
    for line_text, conf, _ in header_lines + ind_lines + panel_lines:
        for match in _TIMEFRAME_RE.finditer(line_text):
            gd = match.groupdict()
            norm = _normalize_timeframe(gd.get("num"), gd.get("unit"), gd.get("day"))
            if norm:
                tf_val = norm
                tf_conf = max(tf_conf, conf)
                break
        if tf_val:
            break

    # Chart type & indicators
    chart_type = "unknown"
    indicators: set[str] = set()
    displayed_price: float | None = None
    for line_text, _, _ in header_lines + ind_lines + panel_lines:
        if chart_type == "unknown":
            cm = _CHART_TYPE_RE.search(line_text)
            if cm:
                raw_ct = re.sub(r"\s+", " ", cm.group(1).lower())
                chart_type = "candlestick" if "candle" in raw_ct else raw_ct
        for im in _INDICATOR_RE.finditer(line_text):
            tag = im.group(1).upper().replace("BOLLINGER BANDS", "BOLLINGER BANDS").replace("BB", "BOLLINGER BANDS")
            indicators.add("BOLLINGER BANDS" if "BOLLINGER" in tag else tag)
        if displayed_price is None:
            lm = _LTP_RE.search(line_text)
            if lm:
                try:
                    displayed_price = float(lm.group(1).replace(",", ""))
                except ValueError:
                    pass

    # Price axis monotone tick calibration (literal labels only)
    price_ticks_raw: list[tuple[float, float, str]] = []
    for tok in price_tokens:
        if tok.conf >= 0.65 and _AXIS_PRICE_RE.fullmatch(tok.text):
            try:
                val = float(tok.text.replace(",", ""))
                price_ticks_raw.append((tok.cy, val, tok.text))
            except ValueError:
                pass
    price_ticks_raw.sort(key=lambda r: r[0])
    price_scale: dict[str, Any] = {"status": "uncalibrated", "ticks": []}
    if len(price_ticks_raw) >= 3:
        ys, vals, labels_txt = zip(*price_ticks_raw)
        if all(a < b for a, b in zip(ys, ys[1:])) and all(a > b for a, b in zip(vals, vals[1:])):
            slope, intercept = linear_regression(ys, vals)
            step = median(a - b for a, b in zip(vals, vals[1:]))
            residual = max(abs(v - (slope * y + intercept)) for y, v in zip(ys, vals))
            if step > 0 and residual <= 0.20 * step:
                price_scale = {
                    "status": "monotone OCR tick labels",
                    "ticks": list(labels_txt),
                    "min_price": float(min(vals)),
                    "max_price": float(max(vals)),
                    "step": float(step),
                }

    # Time axis ticks
    time_ticks: list[str] = []
    for tok in sorted(time_tokens, key=lambda t: t.left):
        if tok.conf >= 0.65 and _AXIS_TIME_RE.fullmatch(tok.text):
            time_ticks.append(tok.text)

    # Anti-confusion guard: if labeled an index, verify price scale isn't an option premium scale
    conflict_note: str | None = None
    if id_info.get("identified") and id_info.get("instrument_type") == "index":
        sym = id_info.get("symbol", "")
        floor = _TYPICAL_INDEX_FLOOR.get(sym)
        if floor is None and market_quotes and sym in market_quotes:
            q_price = number((market_quotes[sym] or {}).get("price"))
            if q_price:
                floor = q_price * 0.35
        scale_max = price_scale.get("max_price")
        observed_p = displayed_price or scale_max
        if floor and observed_p is not None and observed_p < floor:
            conflict_note = (
                f"Displayed scale/price ({observed_p:g}) is far below typical {sym} index level (>={floor:g}); "
                "refusing to assign index identity (possible option premium chart)."
            )
            id_info = {
                "identified": False,
                "instrument_type": "ambiguous",
                "instrument": f"AMBIGUOUS ({id_info.get('underlying', sym)} derivative/index mismatch)",
                "canonical_key": "AMBIGUOUS",
                "symbol": None,
                "evidence": [*id_info.get("evidence", []), conflict_note],
            }
            id_confidence = 0.2

    identity_status = (
        "ambiguous" if conflict_note
        else "identified" if id_info.get("identified") and id_confidence >= 0.60
        else "low_confidence" if id_info.get("identified")
        else "unknown"
    )
    return {
        **id_info,
        "identity_status": identity_status,
        "timeframe": tf_val,
        "timeframe_confidence": round(tf_conf, 3),
        "chart_type": chart_type,
        "indicators": sorted(indicators),
        "displayed_price": displayed_price,
        "price_scale": price_scale,
        "time_tick_labels": time_ticks,
        "recognition_confidence": round(id_confidence, 3),
        "conflict": conflict_note,
    }


def _detect_active_border(pixels: Any, bounds: list[int]) -> bool:
    import numpy as np

    h, w = pixels.shape[:2]
    x0, y0, x1, y1 = max(0, bounds[0]), max(0, bounds[1]), min(w - 1, bounds[2]), min(h - 1, bounds[3])
    if x1 <= x0 + 4 or y1 <= y0 + 4:
        return False
    # Check if top or perimeter border has bright/accent highlight pixels
    top_strip = pixels[y0 : min(h, y0 + 3), x0:x1]
    mean_b, mean_g, mean_r = np.mean(top_strip, axis=(0, 1))
    # Bright blue/cyan/amber selection highlight
    return bool(max(mean_b, mean_g, mean_r) - min(mean_b, mean_g, mean_r) > 35)


def inspect_chart_screen(
    image_bytes: bytes,
    *,
    ticket: int | None = None,
    ocr_input: Any = None,
    run_ocr: Any = None,
    app_metadata: dict[str, Any] | None = None,
    market_quotes: dict[str, dict] | None = None,
) -> dict[str, Any]:
    """Segment a screen frame into independent chart panels and trading panels.

    Never enables screen sharing, never stores screenshots to disk, and never
    guesses chart identity from candle colour or shape alone.
    """
    import cv2
    import numpy as np

    if ticket is not None:
        screen_access.require(ticket)

    pixels = cv2.imdecode(np.frombuffer(image_bytes, dtype=np.uint8), cv2.IMREAD_COLOR)
    if pixels is None or min(pixels.shape[:2]) < 80:
        return {
            "panels": [],
            "trading_panels": [],
            "image_size": None,
            "layout": "unavailable",
            "ocr_status": "unavailable",
            "status": "screen image unavailable",
        }
    height, width = pixels.shape[:2]

    # 1. Local candle geometry detection (existing detector)
    geom = detect_candle_geometry(image_bytes)
    candle_panels = list(geom.get("panels") or [])

    # 2. Structural pane segmentation (handles resized/grid/line/partially obscured panels)
    struct_boxes = _detect_structural_boxes(pixels)

    # 3. Local OCR (supplied TSV/tokens, custom callable, or system OCR)
    tokens: list[OCRToken] = []
    ocr_status = "OCR unavailable"
    if ocr_input is not None:
        tokens = coerce_tokens(ocr_input)
        ocr_status = "supplied OCR tokens"
    elif run_ocr is not None:
        raw_ocr = run_ocr(image_bytes)
        if ticket is not None:
            screen_access.require(ticket)
        tokens = coerce_tokens(raw_ocr)
        ocr_status = "local OCR"
    else:
        tokens, ocr_status = _run_local_ocr(image_bytes, width, height)

    if ticket is not None:
        screen_access.require(ticket)

    # 4. Associate structural container boxes with candle clusters, and detect non-candle panels
    assigned_boxes: set[int] = set()
    merged_specs: list[tuple[list[int], list[int] | None, dict | None]] = []

    for cp in candle_panels:
        plot_bounds = list(cp["bounds_pixels"])
        best_idx = None
        best_score = -math.inf
        for idx, sbox in enumerate(struct_boxes):
            if not (_contains_center(sbox, plot_bounds) or _containment(plot_bounds, sbox) >= 0.70):
                continue
            enclosed_candles = sum(
                1 for other_cp in candle_panels
                if _contains_center(sbox, other_cp["bounds_pixels"])
            )
            area = (sbox[2] - sbox[0]) * (sbox[3] - sbox[1])
            # Prefer a container enclosing only this chart; among single-chart containers prefer outer frame over inner axes
            scx = 0.5 * (sbox[0] + sbox[2])
            scy = 0.5 * (sbox[1] + sbox[3])
            pcx = 0.5 * (plot_bounds[0] + plot_bounds[2])
            pcy = 0.5 * (plot_bounds[1] + plot_bounds[3])
            dist_pen = math.hypot(scx - pcx, scy - pcy)
            score = (-10_000_000.0 if enclosed_candles > 1 else 0.0) + area - dist_pen * 80.0
            if score > best_score:
                best_score = score
                best_idx = idx
        container = struct_boxes[best_idx] if best_idx is not None else None
        if best_idx is not None:
            assigned_boxes.add(best_idx)
            # Mark any nested/duplicate container boxes belonging to the same chart frame as assigned
            for other_idx, other_box in enumerate(struct_boxes):
                if other_idx != best_idx and (
                    _containment(other_box, container) > 0.75
                    or _iou(other_box, container) > 0.50
                ):
                    assigned_boxes.add(other_idx)
        merged_specs.append((plot_bounds, container, cp))

    # Any structural container without red/green candle clusters might still be a line/monochrome chart or trading panel
    trading_panels: list[dict[str, Any]] = []
    for idx, sbox in enumerate(struct_boxes):
        if idx in assigned_boxes:
            continue
        if any(
            _containment(sbox, cb or pb) > 0.65
            or _containment(cb or pb, sbox) > 0.65
            or _iou(sbox, cb or pb) > 0.45
            for pb, cb, _ in merged_specs
        ):
            continue
        box_tokens = _tokens_in_box(tokens, sbox, pad=4)
        lines = _group_tokens_to_lines(box_tokens)
        joined = " ".join(text for text, _, _ in lines)
        raw_lines = [text for text, _, _ in lines[:24]]
        is_panel_table = bool(_TRADING_PANEL_RE.search(joined)) and not (
            _TIMEFRAME_RE.search(joined) and re.search(r"\b(?:open|positions?|orders?|holdings?|pnl|p&l)\b", joined, re.I) is None
        )
        if is_panel_table:
            parsed_rows = extract_visual_position_rows(raw_lines)
            trading_panels.append({
                "bounds_pixels": sbox,
                "panel_type": "trading_panel",
                "lines": raw_lines[:20],
                "parsed_rows": parsed_rows,
                "ocr_confidence": round(min((c for _, c, _ in lines), default=0.0), 3),
            })
        elif joined and normalize_instrument_text(joined).get("identified"):
            # Line/area/monochrome chart recognized from its header inside container!
            merged_specs.append((sbox, sbox, None))

    # Build normalized panel records with overlap/occlusion checks
    all_container_bounds = [
        _subregions_for_panel(plot_b, cont_b, width, height, expand_if_tight=(cp is not None))["bounds_pixels"]
        for plot_b, cont_b, cp in merged_specs
    ]
    panels: list[dict[str, Any]] = []
    for index, (plot_b, cont_b, cp) in enumerate(merged_specs):
        subregions = _subregions_for_panel(plot_b, cont_b, width, height, expand_if_tight=(cp is not None))
        bounds = subregions["bounds_pixels"]
        # Detect partial obscuration / overlapping panels
        overlaps = [
            round(_iou(bounds, other), 3)
            for j, other in enumerate(all_container_bounds)
            if j != index and _iou(bounds, other) > 0.025
        ]
        edge_clipped = (bounds[0] <= 2 or bounds[1] <= 2 or bounds[2] >= width - 2 or bounds[3] >= height - 2) and bool(cp and cp["candle_count"] < 8)
        partially_obscured = bool(overlaps or edge_clipped)
        identity = _extract_panel_identity(subregions, tokens, width, height, market_quotes=market_quotes)

        # Optional app_metadata fallback ONLY for single-chart layout when header OCR missing
        if not identity.get("identified") and len(merged_specs) == 1 and app_metadata and app_metadata.get("window_title"):
            meta_id = normalize_instrument_text(str(app_metadata["window_title"]))
            if meta_id.get("identified"):
                identity.update(meta_id)
                identity["identity_status"] = "identified_from_window_title"
                identity["recognition_confidence"] = 0.72
                identity["evidence"].append(f"Window metadata: {app_metadata['window_title']}")

        spatial = _spatial_label(bounds, width, height, all_container_bounds)
        active = _detect_active_border(pixels, bounds)
        if app_metadata and app_metadata.get("active_symbol") and identity.get("symbol") == app_metadata.get("active_symbol"):
            active = True

        panels.append({
            **subregions,
            "normalized_bounds": [
                round(bounds[0] / width, 4),
                round(bounds[1] / height, 4),
                round(bounds[2] / width, 4),
                round(bounds[3] / height, 4),
            ],
            "spatial_location": spatial,
            "active_selected": active,
            "partially_obscured": partially_obscured,
            "overlap_scores": overlaps,
            "candle_count": cp["candle_count"] if cp else 0,
            "candles": cp["candles"] if cp else [],
            "geometry": cp["geometry"] if cp else {},
            "axis_candidates": cp["axis_candidates"] if cp else [],
            "horizontal_candidates": cp["horizontal_candidates"] if cp else [],
            "trendline_candidates": cp["trendline_candidates"] if cp else [],
            "channel_candidate": cp.get("channel_candidate", False) if cp else False,
            "volume_panel_candidate": cp.get("volume_panel_candidate", False) if cp else False,
            "identity": identity,
        })

    layout = (
        "empty" if not panels
        else "single" if len(panels) == 1
        else "dual" if len(panels) == 2
        else "quad_or_grid" if len(panels) >= 4
        else "multi"
    )
    return {
        "panels": panels,
        "trading_panels": trading_panels,
        "image_size": [width, height],
        "layout": layout,
        "ocr_status": ocr_status,
        "status": f"{len(panels)} chart panel(s) segmented" if panels else "no chart panels verified",
        "limitation": "Visual geometry and OCR labels do not replace verified FYERS market data for exact OHLC.",
    }


# ── Persistent Session Chart Registry ────────────────────────────────────────


@dataclass
class RegisteredChart:
    chart_id: str
    bounds_pixels: list[int]
    normalized_bounds: list[float]
    spatial_location: str
    instrument: str | None
    canonical_key: str | None
    symbol: str | None
    exchange: str | None
    asset_class: str
    instrument_type: str
    underlying: str | None = None
    option_type: str | None = None
    strike_price: float | None = None
    expiry: str | None = None
    timeframe: str | None = None
    chart_type: str = "unknown"
    indicators: list[str] = field(default_factory=list)
    last_observed_price: float | None = None
    price_scale: dict[str, Any] = field(default_factory=dict)
    last_observed_at: int = 0
    recognition_confidence: float = 0.0
    identity_status: str = "unknown"
    evidence: list[str] = field(default_factory=list)
    visible: bool = True
    partially_obscured: bool = False
    active_selected: bool = False
    associated_position_id: str | None = None
    symbol_change_history: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class ChartRegistry:
    """Session-level persistent chart registry resilient to resizing and rearrangement."""

    def __init__(self) -> None:
        self._charts: dict[str, RegisteredChart] = {}
        self._counter = 0
        self._last_layout: str = "empty"

    def clear(self) -> None:
        self._charts.clear()
        self._counter = 0
        self._last_layout = "empty"

    def all_charts(self, *, visible_only: bool = False) -> list[RegisteredChart]:
        items = list(self._charts.values())
        return [c for c in items if c.visible] if visible_only else items

    def get(self, chart_id: str) -> RegisteredChart | None:
        return self._charts.get(chart_id)

    def _new_id(self) -> str:
        self._counter += 1
        return f"chart_{self._counter}"

    def _match_existing(self, panel: dict[str, Any], matched_ids: set[str]) -> RegisteredChart | None:
        ident = panel["identity"]
        ckey = ident.get("canonical_key")
        tf = ident.get("timeframe")
        # 1. Exact instrument (+ timeframe) match preserves identity across layout rearrangements & resizes!
        if ident.get("identified") and ckey and ckey != "AMBIGUOUS":
            exact = [
                c for c in self._charts.values()
                if c.chart_id not in matched_ids and c.canonical_key == ckey and (tf is None or c.timeframe in (tf, None))
            ]
            if exact:
                return max(exact, key=lambda c: c.last_observed_at)
        # 2. Spatial overlap fallback ONLY if the panel wasn't switched to a different known instrument
        bounds = panel["bounds_pixels"]
        best_iou = 0.35
        best_chart = None
        for chart in self._charts.values():
            if chart.chart_id in matched_ids:
                continue
            score = _iou(bounds, chart.bounds_pixels)
            if score > best_iou:
                best_iou = score
                best_chart = chart
        return best_chart

    def update_from_observation(self, screen_result: dict[str, Any], *, observed_at: int | None = None) -> dict[str, Any]:
        stamp = int(time.time()) if observed_at is None else int(observed_at)
        panels = screen_result.get("panels") or []
        matched_ids: set[str] = set()
        events: list[dict[str, Any]] = []

        for panel in panels:
            ident = panel["identity"]
            existing = self._match_existing(panel, matched_ids)
            if existing is None:
                cid = self._new_id()
                chart = RegisteredChart(
                    chart_id=cid,
                    bounds_pixels=list(panel["bounds_pixels"]),
                    normalized_bounds=list(panel["normalized_bounds"]),
                    spatial_location=panel["spatial_location"],
                    instrument=ident.get("instrument"),
                    canonical_key=ident.get("canonical_key"),
                    symbol=ident.get("symbol"),
                    exchange=ident.get("exchange"),
                    asset_class=ident.get("asset_class", "unknown"),
                    instrument_type=ident.get("instrument_type", "unknown"),
                    underlying=ident.get("underlying"),
                    option_type=ident.get("option_type"),
                    strike_price=ident.get("strike_price"),
                    expiry=ident.get("expiry"),
                    timeframe=ident.get("timeframe"),
                    chart_type=ident.get("chart_type", "unknown"),
                    indicators=list(ident.get("indicators") or []),
                    last_observed_price=ident.get("displayed_price"),
                    price_scale=dict(ident.get("price_scale") or {}),
                    last_observed_at=stamp,
                    recognition_confidence=float(ident.get("recognition_confidence") or 0.0),
                    identity_status=ident.get("identity_status", "unknown"),
                    evidence=list(ident.get("evidence") or []),
                    visible=True,
                    partially_obscured=bool(panel.get("partially_obscured")),
                    active_selected=bool(panel.get("active_selected")),
                )
                self._charts[cid] = chart
                matched_ids.add(cid)
                events.append({"event": "chart_added", "chart_id": cid, "instrument": chart.instrument, "location": chart.spatial_location})
                continue

            matched_ids.add(existing.chart_id)
            old_key = existing.canonical_key
            new_key = ident.get("canonical_key")
            old_tf = existing.timeframe
            new_tf = ident.get("timeframe")

            # Detect symbol change in the same spatial slot -> invalidate/reverify identity!
            if ident.get("identified") and old_key and new_key and old_key != new_key:
                existing.symbol_change_history.append({
                    "at": stamp,
                    "from_instrument": existing.instrument,
                    "to_instrument": ident.get("instrument"),
                })
                existing.associated_position_id = None
                events.append({
                    "event": "chart_symbol_changed",
                    "chart_id": existing.chart_id,
                    "from": existing.instrument,
                    "to": ident.get("instrument"),
                })

            if old_tf and new_tf and old_tf != new_tf:
                events.append({
                    "event": "chart_timeframe_changed",
                    "chart_id": existing.chart_id,
                    "instrument": ident.get("instrument") or existing.instrument,
                    "from": old_tf,
                    "to": new_tf,
                })

            if existing.spatial_location != panel["spatial_location"] and existing.canonical_key == new_key:
                events.append({
                    "event": "chart_rearranged",
                    "chart_id": existing.chart_id,
                    "instrument": existing.instrument,
                    "from": existing.spatial_location,
                    "to": panel["spatial_location"],
                })

            # Update fields without erasing previously verified identity during transient occlusion unless symbol explicitly changed/conflicted
            existing.bounds_pixels = list(panel["bounds_pixels"])
            existing.normalized_bounds = list(panel["normalized_bounds"])
            existing.spatial_location = panel["spatial_location"]
            existing.visible = True
            existing.partially_obscured = bool(panel.get("partially_obscured"))
            existing.active_selected = bool(panel.get("active_selected"))
            existing.last_observed_at = stamp
            if ident.get("identified") or ident.get("identity_status") == "ambiguous":
                existing.instrument = ident.get("instrument")
                existing.canonical_key = ident.get("canonical_key")
                existing.symbol = ident.get("symbol")
                existing.exchange = ident.get("exchange")
                existing.asset_class = ident.get("asset_class", "unknown")
                existing.instrument_type = ident.get("instrument_type", "unknown")
                existing.underlying = ident.get("underlying")
                existing.option_type = ident.get("option_type")
                existing.strike_price = ident.get("strike_price")
                existing.expiry = ident.get("expiry")
                existing.recognition_confidence = float(ident.get("recognition_confidence") or 0.0)
                existing.identity_status = ident.get("identity_status", "unknown")
                existing.evidence = list(ident.get("evidence") or [])
            if new_tf:
                existing.timeframe = new_tf
            if ident.get("chart_type", "unknown") != "unknown":
                existing.chart_type = ident["chart_type"]
            if ident.get("indicators"):
                existing.indicators = list(ident["indicators"])
            if ident.get("displayed_price") is not None:
                existing.last_observed_price = ident["displayed_price"]
            if (ident.get("price_scale") or {}).get("status") != "uncalibrated":
                existing.price_scale = dict(ident["price_scale"])

        for cid, chart in self._charts.items():
            if cid not in matched_ids and chart.visible:
                chart.visible = False
                events.append({"event": "chart_hidden", "chart_id": cid, "instrument": chart.instrument})

        self._last_layout = screen_result.get("layout", "unknown")
        return {
            "charts": [c.to_dict() for c in self._charts.values() if c.visible],
            "all_charts": [c.to_dict() for c in self._charts.values()],
            "events": events,
            "layout": self._last_layout,
        }

    def link_position(self, instrument_key: str, position_id: str | None) -> None:
        for chart in self._charts.values():
            if chart.canonical_key == instrument_key or chart.symbol == instrument_key or chart.instrument == instrument_key:
                chart.associated_position_id = position_id

    def resolve_reference(self, query: str) -> dict[str, Any]:
        """Resolve spatial ('upper-left', 'right chart') or instrument ('call wala chart') references."""
        q = " ".join(str(query or "").casefold().split())
        visible = self.all_charts(visible_only=True) or self.all_charts(visible_only=False)
        if not visible:
            return {"matched": False, "ambiguous": False, "chart": None, "candidates": [], "reason": "No charts registered."}

        # 1. Explicit spatial keywords
        spatial_aliases = {
            "upper-left": ("upper-left", "top-left", "top left", "upper left", "upar left", "upar baayen"),
            "upper-right": ("upper-right", "top-right", "top right", "upper right", "upar right", "upar daayen"),
            "lower-left": ("lower-left", "bottom-left", "bottom left", "lower left", "neeche left", "niche left"),
            "lower-right": ("lower-right", "bottom-right", "bottom right", "lower right", "neeche right", "niche right"),
            "left": ("left chart", "left wala", "baayen", "left side"),
            "right": ("right chart", "right wala", "daayen", "right side"),
            "upper": ("upper chart", "top chart", "upar wala", "upar"),
            "lower": ("lower chart", "bottom chart", "neeche wala", "niche wala", "neeche"),
        }
        for canonical_loc, phrases in spatial_aliases.items():
            if any(p in q for p in phrases):
                if canonical_loc in {"left", "right", "upper", "lower"}:
                    hits = [c for c in visible if canonical_loc in c.spatial_location]
                else:
                    hits = [c for c in visible if c.spatial_location == canonical_loc]
                if len(hits) == 1:
                    return {"matched": True, "ambiguous": False, "chart": hits[0].to_dict(), "candidates": [hits[0].to_dict()], "reason": f"Spatial match: {canonical_loc}"}
                if len(hits) > 1:
                    return {"matched": False, "ambiguous": True, "chart": None, "candidates": [h.to_dict() for h in hits], "reason": f"Multiple charts in {canonical_loc}"}

        # 2. Option type / role phrases ('call premium wala', 'put wala', 'index wala')
        if any(tok in q for tok in ("call premium", "call option", "call wala", "ce chart", "ce wala")):
            hits = [c for c in visible if c.instrument_type == "call_option"]
            return _pick_unique(hits, "call option chart")
        if any(tok in q for tok in ("put premium", "put option", "put wala", "pe chart", "pe wala")):
            hits = [c for c in visible if c.instrument_type == "put_option"]
            return _pick_unique(hits, "put option chart")
        if any(tok in q for tok in ("index wala", "index chart", "spot chart")):
            hits = [c for c in visible if c.instrument_type == "index"]
            return _pick_unique(hits, "index chart")
        if any(tok in q for tok in ("futures", "future chart", "fut chart")):
            hits = [c for c in visible if c.instrument_type == "futures"]
            return _pick_unique(hits, "futures chart")

        # 3. Direct instrument/underlying name match
        parsed = normalize_instrument_text(query)
        if parsed.get("identified"):
            ck = parsed.get("canonical_key")
            hits = [c for c in visible if c.canonical_key == ck or c.symbol == parsed.get("symbol")]
            if hits:
                return _pick_unique(hits, f"instrument {parsed.get('instrument')}")
            # Match underlying ONLY if unambiguous (never match an option when user asked for index!)
            und = parsed.get("underlying")
            itype = parsed.get("instrument_type")
            hits = [c for c in visible if c.underlying == und and c.instrument_type == itype]
            if hits:
                return _pick_unique(hits, f"underlying {und} ({itype})")

        # 4. Active / selected chart
        if any(tok in q for tok in ("active chart", "selected chart", "current chart", "ye chart", "is chart")):
            active = [c for c in visible if c.active_selected]
            if len(active) == 1:
                return {"matched": True, "ambiguous": False, "chart": active[0].to_dict(), "candidates": [active[0].to_dict()], "reason": "Active/selected chart"}
            if len(visible) == 1:
                return {"matched": True, "ambiguous": False, "chart": visible[0].to_dict(), "candidates": [visible[0].to_dict()], "reason": "Only visible chart"}

        return {"matched": False, "ambiguous": len(visible) > 1, "chart": None, "candidates": [c.to_dict() for c in visible], "reason": "Chart reference could not be uniquely resolved."}

    def load_snapshot(self, rows: list[dict[str, Any]]) -> None:
        self._charts.clear()
        max_num = 0
        for row in rows or []:
            try:
                chart = RegisteredChart(**row)
                self._charts[chart.chart_id] = chart
                if chart.chart_id.startswith("chart_") and chart.chart_id[6:].isdigit():
                    max_num = max(max_num, int(chart.chart_id[6:]))
            except (TypeError, KeyError):
                continue
        self._counter = max(self._counter, max_num)

    def dump_snapshot(self) -> list[dict[str, Any]]:
        return [c.to_dict() for c in self._charts.values()]


def _pick_unique(hits: list[RegisteredChart], label: str) -> dict[str, Any]:
    if len(hits) == 1:
        return {"matched": True, "ambiguous": False, "chart": hits[0].to_dict(), "candidates": [hits[0].to_dict()], "reason": f"Matched {label}"}
    if len(hits) > 1:
        return {"matched": False, "ambiguous": True, "chart": None, "candidates": [h.to_dict() for h in hits], "reason": f"Multiple matching charts for {label}"}
    return {"matched": False, "ambiguous": False, "chart": None, "candidates": [], "reason": f"No visible chart matched {label}"}


_PANEL_QTY_RE = re.compile(r"\b(?:net\s*qty|qty|quantity|lots?|shares?)\s*[:=]?\s*([+-]?\d{1,6}(?:\.\d{1,2})?)\b", re.I)
_PANEL_ENTRY_RE = re.compile(r"\b(?:entry|avg\.?\s*price|buy\s*avg|sell\s*avg|avg)\s*[:=]?\s*(\d{1,7}(?:\.\d{1,4})?)\b", re.I)
_PANEL_LTP_RE = re.compile(r"\b(?:ltp|last|cmp|curr(?:ent)?|mark)\s*[:=]?\s*(\d{1,7}(?:\.\d{1,4})?)\b", re.I)
_PANEL_SL_RE = re.compile(r"\b(?:sl|stop\s*loss|stoploss)\s*[:=]?\s*(\d{1,7}(?:\.\d{1,4})?)\b", re.I)
_PANEL_TGT_RE = re.compile(r"\b(?:target|tgt|tp)\s*[:=]?\s*(\d{1,7}(?:\.\d{1,4})?)\b", re.I)
_PANEL_PNL_RE = re.compile(r"\b(?:unrealized|u\.?pnl|p&l|pnl|mtm)\s*[:=]?\s*([+-]?\d{1,9}(?:\.\d{1,2})?)\b", re.I)


def extract_visual_position_rows(lines: list[str]) -> list[dict[str, Any]]:
    """Extract structured visual position/order rows from OCR lines without fabricating values.

    Clearly distinguishes ``open_position`` from ``pending_order`` and ``executed_or_historical``.
    """
    rows: list[dict[str, Any]] = []
    section_hint = "unknown"
    for raw_line in lines or []:
        line = " ".join(str(raw_line or "").split())
        if not line:
            continue
        low = line.casefold()
        if re.search(r"\b(?:open\s+positions?|positions?)\b", low) and not normalize_instrument_text(line).get("identified"):
            section_hint = "open_position"
            continue
        if re.search(r"\b(?:pending\s+orders?|open\s+orders?|orders?)\b", low) and not normalize_instrument_text(line).get("identified"):
            section_hint = "pending_order"
            continue
        if re.search(r"\b(?:order\s+history|closed\s+positions?|trade\s+book|historical|completed)\b", low) and not normalize_instrument_text(line).get("identified"):
            section_hint = "executed_or_historical"
            continue

        inst = normalize_instrument_text(line)
        if not inst.get("identified"):
            continue

        qty_m = _PANEL_QTY_RE.search(line)
        qty_val = float(qty_m.group(1)) if qty_m else None
        direction: str | None = None
        if re.search(r"\b(?:buy|long)\b", low) or (qty_val is not None and qty_val > 0 and "sell" not in low and "short" not in low):
            direction = "long"
        elif re.search(r"\b(?:sell|short)\b", low) or (qty_val is not None and qty_val < 0):
            direction = "short"

        entry_m = _PANEL_ENTRY_RE.search(line)
        ltp_m = _PANEL_LTP_RE.search(line)
        sl_m = _PANEL_SL_RE.search(line)
        tgt_m = _PANEL_TGT_RE.search(line)
        pnl_m = _PANEL_PNL_RE.search(line)

        if re.search(r"\b(?:pending|trigger\s+pending|limit\s+order|open\s+order|waiting)\b", low):
            category = "pending_order"
        elif re.search(r"\b(?:closed|exited|cancelled|rejected|completed|historical|filled\s+history|sq\.?\s*off)\b", low) or qty_val == 0:
            category = "executed_or_historical"
        elif re.search(r"\b(?:open|running|active)\b", low) or (
            section_hint == "open_position" and qty_val not in (None, 0)
        ) or (
            qty_val not in (None, 0) and entry_m is not None and (ltp_m is not None or pnl_m is not None)
        ):
            category = "open_position"
        elif section_hint != "unknown":
            category = section_hint
        else:
            category = "unknown"

        rows.append({
            "row_category": category,
            "raw_line": line[:200],
            "instrument": inst.get("instrument"),
            "canonical_key": inst.get("canonical_key"),
            "symbol": inst.get("symbol"),
            "exchange": inst.get("exchange"),
            "asset_class": inst.get("asset_class"),
            "instrument_type": inst.get("instrument_type"),
            "direction": direction,
            "quantity": abs(qty_val) if qty_val is not None else None,
            "entry_price": float(entry_m.group(1)) if entry_m else None,
            "current_price": float(ltp_m.group(1)) if ltp_m else None,
            "stop_loss": float(sl_m.group(1)) if sl_m else None,
            "target": float(tgt_m.group(1)) if tgt_m else None,
            "unrealized_pnl": float(pnl_m.group(1)) if pnl_m else None,
            "source": "visual_panel_unverified",
        })
    return rows


# ── Fast vs. Deep Incremental Visual Tracker (Phase 14) ──────────────────────


def run_region_ocr(
    pixels: Any,
    box: list[int],
    *,
    run_ocr: Any = None,
) -> tuple[list[OCRToken], str]:
    """Run OCR on a cropped sub-region and map token boxes back to full-frame pixels."""
    import cv2

    h, w = pixels.shape[:2]
    x0 = max(0, min(w - 2, int(box[0])))
    y0 = max(0, min(h - 2, int(box[1])))
    x1 = max(x0 + 2, min(w, int(box[2])))
    y1 = max(y0 + 2, min(h, int(box[3])))
    crop = pixels[y0:y1, x0:x1]
    ok, encoded = cv2.imencode(".png", crop)
    if not ok:
        return [], "OCR crop encoding failed"
    crop_bytes = bytes(encoded)
    cw, ch = x1 - x0, y1 - y0
    if run_ocr is not None:
        raw_tokens = coerce_tokens(run_ocr(crop_bytes))
        status = "local OCR (region)"
    else:
        raw_tokens, status = _run_local_ocr(crop_bytes, cw, ch)
        if status.startswith("local OCR"):
            status = f"{status} (region)"
    shifted = [
        OCRToken(
            text=t.text,
            left=t.left + x0,
            top=t.top + y0,
            width=t.width,
            height=t.height,
            conf=t.conf,
        )
        for t in raw_tokens
    ]
    return shifted, status


def _divider_signature(gray: Any, bounds_list: list[list[int]]) -> Any:
    """Compact structural signature of outer panel borders for fast layout-shift detection."""
    import numpy as np

    h, w = gray.shape[:2]
    samples: list[float] = []
    for b in bounds_list:
        x0, y0, x1, y1 = max(0, b[0]), max(0, b[1]), min(w - 1, b[2]), min(h - 1, b[3])
        if x1 <= x0 + 10 or y1 <= y0 + 10:
            continue
        samples.extend([
            float(np.mean(gray[y0 : min(h, y0 + 4), x0:x1])),
            float(np.mean(gray[max(0, y1 - 3) : y1 + 1, x0:x1])),
            float(np.mean(gray[y0:y1, x0 : min(w, x0 + 4)])),
            float(np.mean(gray[y0:y1, max(0, x1 - 3) : x1 + 1])),
        ])
    return np.array(samples, dtype=np.float32) if samples else np.zeros(1, dtype=np.float32)


def _crop_mad(curr_gray: Any, prev_gray: Any, box: list[int]) -> float:
    import numpy as np

    h, w = curr_gray.shape[:2]
    x0, y0 = max(0, int(box[0])), max(0, int(box[1]))
    x1, y1 = min(w, int(box[2])), min(h, int(box[3]))
    if x1 <= x0 + 2 or y1 <= y0 + 2:
        return 0.0
    a = curr_gray[y0:y1, x0:x1].astype(np.float32)
    b = prev_gray[y0:y1, x0:x1].astype(np.float32)
    return float(np.mean(np.abs(a - b)))


def _forming_candle_shift(curr_bgr: Any, prev_bgr: Any, plot_box: list[int]) -> dict[str, Any]:
    import numpy as np

    h, w = curr_bgr.shape[:2]
    x0, y0 = max(0, int(plot_box[0])), max(0, int(plot_box[1]))
    x1, y1 = min(w, int(plot_box[2])), min(h, int(plot_box[3]))
    pw = x1 - x0
    if pw < 20 or y1 <= y0 + 10:
        return {"activity": 0.0, "forming_delta": 0.0, "bias": "static"}
    fx0 = max(x0, x1 - max(16, int(pw * 0.22)))
    ca = curr_bgr[y0:y1, fx0:x1].astype(np.float32)
    pa = prev_bgr[y0:y1, fx0:x1].astype(np.float32)
    diff = float(np.mean(np.abs(ca - pa)))
    curr_green = float(np.mean((ca[:, :, 1] - ca[:, :, 2]) > 25))
    curr_red = float(np.mean((ca[:, :, 2] - ca[:, :, 1]) > 25))
    prev_green = float(np.mean((pa[:, :, 1] - pa[:, :, 2]) > 25))
    prev_red = float(np.mean((pa[:, :, 2] - pa[:, :, 1]) > 25))
    bias = "static"
    if diff >= 1.2:
        dg = curr_green - prev_green
        dr = curr_red - prev_red
        bias = "bullish_progression" if dg > dr + 0.005 else ("bearish_progression" if dr > dg + 0.005 else "candle_tick")
    return {"activity": round(diff, 3), "forming_delta": round(diff, 3), "bias": bias}


class FastVisualTracker:
    """In-memory frame cache enabling fast incremental updates vs deep OCR/segmentation."""

    def __init__(self) -> None:
        self.image_size: tuple[int, int] | None = None
        self.prev_bgr: Any = None
        self.prev_gray: Any = None
        self.prev_thumb: Any = None
        self.divider_sig: Any = None
        self.last_deep_at: int = 0
        self.last_axis_ocr_at: dict[str, int] = {}
        self.panel_subregions: dict[str, dict[str, list[int]]] = {}
        self.panel_identities: dict[str, dict[str, Any]] = {}
        self.trading_panels: list[dict[str, Any]] = []
        self.layout: str = "empty"
        self.movements: dict[str, dict[str, Any]] = {}

    def invalidate(self) -> None:
        self.image_size = None
        self.prev_bgr = None
        self.prev_gray = None
        self.prev_thumb = None
        self.divider_sig = None
        self.last_deep_at = 0
        self.last_axis_ocr_at.clear()
        self.panel_subregions.clear()
        self.panel_identities.clear()
        self.trading_panels = []


def fast_inspect_or_deep(
    image_bytes: bytes,
    registry: ChartRegistry,
    tracker: FastVisualTracker,
    *,
    ticket: int | None = None,
    ocr_input: Any = None,
    run_ocr: Any = None,
    app_metadata: dict[str, Any] | None = None,
    market_quotes: dict[str, dict] | None = None,
    observed_at: int | None = None,
    force_deep: bool = False,
    periodic_revalidate_seconds: float = 45.0,
) -> dict[str, Any]:
    """Use fast incremental comparison on unchanged layouts; run deep OCR only when required."""
    import cv2
    import numpy as np

    if ticket is not None:
        screen_access.require(ticket)
    stamp = int(time.time()) if observed_at is None else int(observed_at)
    pixels = cv2.imdecode(np.frombuffer(image_bytes, dtype=np.uint8), cv2.IMREAD_COLOR)
    if pixels is None or min(pixels.shape[:2]) < 80:
        return {
            "panels": [],
            "trading_panels": [],
            "image_size": None,
            "layout": "unavailable",
            "ocr_status": "unavailable",
            "processing_mode": "unavailable",
            "frame_changed": False,
            "chart_movements": {},
            "registry": {"charts": [], "all_charts": [c.to_dict() for c in registry.all_charts()], "events": [], "layout": "unavailable"},
        }

    h, w = pixels.shape[:2]
    gray = cv2.cvtColor(pixels, cv2.COLOR_BGR2GRAY)
    thumb = cv2.resize(gray, (160, 90), interpolation=cv2.INTER_AREA).astype(np.float32)

    visible_charts = registry.all_charts(visible_only=True)
    need_deep = bool(
        force_deep
        or ocr_input is not None
        or run_ocr is not None
        or not visible_charts
        or tracker.prev_gray is None
        or tracker.image_size != (w, h)
        or not tracker.panel_subregions
        or (stamp - tracker.last_deep_at) >= periodic_revalidate_seconds
        or (any(c.identity_status in {"unknown", "ambiguous"} for c in visible_charts) and (stamp - tracker.last_deep_at) >= 10)
    )

    if not need_deep:
        global_mad = float(np.mean(np.abs(thumb - tracker.prev_thumb)))
        bounds_list = [sub["bounds_pixels"] for sub in tracker.panel_subregions.values()]
        curr_sig = _divider_signature(gray, bounds_list)
        if curr_sig.shape != tracker.divider_sig.shape or float(np.mean(np.abs(curr_sig - tracker.divider_sig))) >= 12.0:
            need_deep = True
        elif global_mad < 0.35:
            # Frame virtually identical -> update observation timestamps without OCR/contours
            for ch in visible_charts:
                ch.last_observed_at = stamp
                inst_key = ch.instrument or ch.chart_id
                prev_m = tracker.movements.get(inst_key) or {}
                tracker.movements[inst_key] = {
                    **prev_m,
                    "chart_id": ch.chart_id,
                    "instrument": ch.instrument,
                    "previous_observed_at": prev_m.get("current_observed_at") or ch.last_observed_at,
                    "current_observed_at": stamp,
                    "candle_activity": 0.0,
                    "bias": "unchanged",
                    "unchanged_ticks": int(prev_m.get("unchanged_ticks", 0)) + 1,
                    "data_source": "visual_motion_only",
                }
            return {
                "panels": [
                    {
                        **tracker.panel_subregions[c.chart_id],
                        "normalized_bounds": c.normalized_bounds,
                        "spatial_location": c.spatial_location,
                        "partially_obscured": c.partially_obscured,
                        "active_selected": c.active_selected,
                        "identity": tracker.panel_identities.get(c.chart_id, {}),
                    }
                    for c in visible_charts if c.chart_id in tracker.panel_subregions
                ],
                "trading_panels": tracker.trading_panels,
                "image_size": [w, h],
                "layout": tracker.layout,
                "ocr_status": "cached_unchanged",
                "processing_mode": "unchanged",
                "frame_changed": False,
                "chart_movements": dict(tracker.movements),
                "registry": {"charts": [c.to_dict() for c in visible_charts], "all_charts": [c.to_dict() for c in registry.all_charts()], "events": [], "layout": tracker.layout},
            }

    region_changed_ids: list[str] = []
    if not need_deep:
        for ch in visible_charts:
            subs = tracker.panel_subregions.get(ch.chart_id)
            if not subs:
                need_deep = True
                break
            hdr_mad = _crop_mad(gray, tracker.prev_gray, subs["header_bounds"])
            if hdr_mad >= 5.0:
                region_changed_ids.append(ch.chart_id)
        if len(region_changed_ids) >= max(2, len(visible_charts)):
            need_deep = True

    if not need_deep and not region_changed_ids:
        # FAST PATH: layout & headers intact -> track candle/price-axis diffs & changed trading panels only
        events: list[dict[str, Any]] = []
        panels_changed_ocr = False
        updated_tpanels: list[dict[str, Any]] = []
        for tp in tracker.trading_panels:
            pb = tp.get("bounds_pixels")
            if pb and _crop_mad(gray, tracker.prev_gray, pb) >= 4.5:
                rtokens, _ = run_region_ocr(pixels, pb)
                if ticket is not None:
                    screen_access.require(ticket)
                rlines = [txt for txt, _, _ in _group_tokens_to_lines(rtokens)[:24]]
                updated_tpanels.append({
                    **tp,
                    "lines": rlines[:20],
                    "parsed_rows": extract_visual_position_rows(rlines),
                })
                panels_changed_ocr = True
            else:
                updated_tpanels.append(tp)
        if updated_tpanels:
            tracker.trading_panels = updated_tpanels

        cached_panels: list[dict[str, Any]] = []
        for ch in visible_charts:
            subs = tracker.panel_subregions[ch.chart_id]
            plot_diff = _crop_mad(gray, tracker.prev_gray, subs["plot_bounds"])
            axis_diff = _crop_mad(gray, tracker.prev_gray, subs["price_axis_bounds"])
            forming = _forming_candle_shift(pixels, tracker.prev_bgr, subs["plot_bounds"])
            ident = dict(tracker.panel_identities.get(ch.chart_id) or {})
            if axis_diff >= 10.0 and (stamp - tracker.last_axis_ocr_at.get(ch.chart_id, 0)) >= 15:
                tracker.last_axis_ocr_at[ch.chart_id] = stamp
                atoks, _ = run_region_ocr(pixels, subs["price_axis_bounds"])
                if ticket is not None:
                    screen_access.require(ticket)
                if atoks:
                    re_ident = _extract_panel_identity(subs, atoks, w, h, market_quotes=market_quotes)
                    if re_ident.get("price_scale", {}).get("status") == "monotone OCR tick labels":
                        ch.price_scale = re_ident["price_scale"]
                        ident["price_scale"] = re_ident["price_scale"]
                    if re_ident.get("displayed_price") is not None:
                        ch.last_observed_price = re_ident["displayed_price"]
                        ident["displayed_price"] = re_ident["displayed_price"]
            ch.last_observed_at = stamp
            inst_key = ch.instrument or ch.chart_id
            prev_m = tracker.movements.get(inst_key) or {}
            tracker.movements[inst_key] = {
                "chart_id": ch.chart_id,
                "instrument": ch.instrument,
                "previous_observed_at": prev_m.get("current_observed_at") or stamp,
                "current_observed_at": stamp,
                "plot_activity": round(plot_diff, 3),
                "price_axis_changed": axis_diff >= 4.5,
                "candle_activity": forming["activity"],
                "bias": forming["bias"],
                "unchanged_ticks": 0 if plot_diff >= 1.0 else int(prev_m.get("unchanged_ticks", 0)) + 1,
                "data_source": "visual_motion_only",
            }
            cached_panels.append({
                **subs,
                "normalized_bounds": ch.normalized_bounds,
                "spatial_location": ch.spatial_location,
                "partially_obscured": ch.partially_obscured,
                "active_selected": ch.active_selected,
                "identity": ident,
            })

        tracker.prev_bgr = pixels
        tracker.prev_gray = gray
        tracker.prev_thumb = thumb
        mode = "fast_panel_region_ocr" if panels_changed_ocr else "fast_cached"
        return {
            "panels": cached_panels,
            "trading_panels": tracker.trading_panels,
            "image_size": [w, h],
            "layout": tracker.layout,
            "ocr_status": f"{mode} (cached chart identities)",
            "processing_mode": mode,
            "frame_changed": True,
            "chart_movements": dict(tracker.movements),
            "registry": {"charts": [c.to_dict() for c in visible_charts], "all_charts": [c.to_dict() for c in registry.all_charts()], "events": events, "layout": tracker.layout},
        }

    if not need_deep and len(region_changed_ids) == 1:
        # Targeted single-panel header+price-axis OCR without re-running full-screen segmentation
        target_id = region_changed_ids[0]
        subs = tracker.panel_subregions[target_id]
        hb = subs["header_bounds"]
        pb = subs["price_axis_bounds"]
        union_box = [min(hb[0], pb[0]), min(hb[1], pb[1]), max(hb[2], pb[2]), max(hb[3], pb[3])]
        rtokens, ocr_stat = run_region_ocr(pixels, union_box)
        if ticket is not None:
            screen_access.require(ticket)
        new_ident = _extract_panel_identity(subs, rtokens, w, h, market_quotes=market_quotes)
        if new_ident.get("identified") or new_ident.get("identity_status") == "ambiguous" or ocr_stat == "OCR unavailable":
            synth_panels = []
            for ch in visible_charts:
                s = tracker.panel_subregions[ch.chart_id]
                ident = new_ident if ch.chart_id == target_id else dict(tracker.panel_identities.get(ch.chart_id) or {})
                tracker.panel_identities[ch.chart_id] = ident
                synth_panels.append({
                    **s,
                    "normalized_bounds": ch.normalized_bounds,
                    "spatial_location": ch.spatial_location,
                    "active_selected": ch.active_selected,
                    "partially_obscured": ch.partially_obscured,
                    "overlap_scores": [],
                    "identity": ident,
                })
            reg_update = registry.update_from_observation({"panels": synth_panels, "layout": tracker.layout}, observed_at=stamp)
            tracker.prev_bgr = pixels
            tracker.prev_gray = gray
            tracker.prev_thumb = thumb
            return {
                "panels": synth_panels,
                "trading_panels": tracker.trading_panels,
                "image_size": [w, h],
                "layout": tracker.layout,
                "ocr_status": ocr_stat,
                "processing_mode": "region_revalidated",
                "frame_changed": True,
                "chart_movements": dict(tracker.movements),
                "registry": reg_update,
            }
        # Header changed without clear regional OCR read -> fall through to full Deep Path

    # DEEP PATH: full contour segmentation + Accurate OCR + ChartRegistry reconciliation
    screen_res = inspect_chart_screen(
        image_bytes,
        ticket=ticket,
        ocr_input=ocr_input,
        run_ocr=run_ocr,
        app_metadata=app_metadata,
        market_quotes=market_quotes,
    )
    reg_update = registry.update_from_observation(screen_res, observed_at=stamp)
    charts_out = reg_update.get("charts") or []
    tracker.image_size = (w, h)
    tracker.prev_bgr = pixels
    tracker.prev_gray = gray
    tracker.prev_thumb = thumb
    tracker.divider_sig = _divider_signature(gray, [c["bounds_pixels"] for c in charts_out])
    tracker.last_deep_at = stamp
    tracker.trading_panels = list(screen_res.get("trading_panels") or [])
    tracker.layout = screen_res.get("layout", "unknown")
    tracker.panel_subregions = {}
    tracker.panel_identities = {}
    for ch_dict, pnl in zip(charts_out, screen_res.get("panels") or []):
        cid = ch_dict["chart_id"]
        tracker.panel_subregions[cid] = {
            "bounds_pixels": pnl["bounds_pixels"],
            "plot_bounds": pnl["plot_bounds"],
            "header_bounds": pnl["header_bounds"],
            "price_axis_bounds": pnl["price_axis_bounds"],
            "time_axis_bounds": pnl["time_axis_bounds"],
            "indicator_strip_bounds": pnl["indicator_strip_bounds"],
        }
        tracker.panel_identities[cid] = pnl.get("identity") or {}
        inst_key = ch_dict.get("instrument") or cid
        prev_m = tracker.movements.get(inst_key) or {}
        tracker.movements[inst_key] = {
            "chart_id": cid,
            "instrument": ch_dict.get("instrument"),
            "previous_observed_at": prev_m.get("current_observed_at") or stamp,
            "current_observed_at": stamp,
            "candle_activity": 0.0,
            "bias": "revalidated",
            "unchanged_ticks": 0,
            "data_source": "deep_ocr",
        }
    return {
        **screen_res,
        "processing_mode": "deep_ocr_segmentation",
        "frame_changed": True,
        "chart_movements": dict(tracker.movements),
        "registry": reg_update,
    }
