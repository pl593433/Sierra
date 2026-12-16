"""Explicit, local screen OCR and reconciliation with closed-bar observations."""
import csv
import io
import re
import shutil
import subprocess
from statistics import linear_regression, median

from core.trading_chart_geometry import geometry
from core.screen_privacy import ScreenCaptureBlocked, access
from core.trading_intelligence import TIMEFRAMES, number

_SYMBOL = re.compile(r"\b(?:NSE|BSE|MCX|NFO|CDS|NCOM|NYSE|NASDAQ|CME|COMEX|FOREX|BINANCE|COINBASE)"
                     r":[A-Z0-9][A-Z0-9_.&-]*\b")
_FRAME = re.compile(r"\b(?:Timeframe|Interval)\s*[:=]?\s*(1|3|5|15)\s*(?:m|min)\b", re.I)
_CHART = re.compile(r"\b(heikin ashi|candlestick|ohlc|line chart|renko)\b", re.I)
_INDICATORS = re.compile(r"\b(RSI|MACD|VWAP|EMA|SMA|ADX|ATR|Bollinger Bands)\b", re.I)
_PRICE = re.compile(r"\b(?:CLOSED\s+(?:BAR\s+)?CLOSE)\s*[:=]?\s*([0-9,.]+)\b", re.I)
_STAMP = re.compile(r"\b(?:BAR CLOSED UTC EPOCH)\s*[:=]?\s*([0-9]{10})\b", re.I)
_AXIS_PRICE = re.compile(r"[0-9][0-9,]{0,10}\.[0-9]{1,6}")
_AXIS_TIME = re.compile(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]")


def labels(tsv):
    lines, marks = {}, []
    for row in csv.DictReader(io.StringIO(tsv), delimiter="\t"):
        try:
            text, certainty = row["text"].strip(), float(row["conf"])
            key = tuple(row[k] for k in ("page_num", "block_num", "par_num", "line_num"))
        except (KeyError, ValueError, AttributeError):
            continue
        if text and 0 <= certainty <= 100:
            lines.setdefault(key, []).append((text, certainty))
            if certainty >= 75 and (_AXIS_PRICE.fullmatch(text) or _AXIS_TIME.fullmatch(text)):
                try:
                    x, y, width, height = (int(row[field]) for field in ("left", "top", "width", "height"))
                    marks.append((x+width/2, y+height/2, text))
                except (KeyError, ValueError, TypeError):
                    pass
    retained = [(" ".join(word for word, _ in words), min(score for _, score in words) / 100)
                for words in lines.values()]
    def field(pattern, normalize):
        matches = {}
        for line, confidence in retained:
            for match in pattern.finditer(line):
                value = normalize(match)
                matches[value] = max(confidence, matches.get(value, 0))
        if len(matches) != 1:
            return None
        value, confidence = next(iter(matches.items()))
        return {"value": value, "ocr_confidence": confidence}
    return {
        "symbol": field(_SYMBOL, lambda found: found[0]),
        "timeframe": field(_FRAME, lambda found: found[1] + "m"),
        "chart_type": field(_CHART, lambda found: found[1].lower()),
        "indicators": sorted({match[1].upper() for line, _ in retained for match in _INDICATORS.finditer(line)}),
        "closed_price": field(_PRICE, lambda found: found[1].replace(",", "")),
        "closed_epoch": field(_STAMP, lambda found: int(found[1])),
        "axis_marks": marks[:120],
        "source": "Local OCR of visible chart labels. OCR confidence measures label recognition.",
    }


def reconcile(visual, report):
    discrepancies = []
    observed_symbol = (visual.get("symbol") or {}).get("value")
    base_equity = report["symbol"].removesuffix("-EQ")
    matching_symbol = observed_symbol in (report["symbol"], base_equity)
    for field in ("symbol", "timeframe"):
        item = visual.get(field)
        if item and item["ocr_confidence"] >= .65:
            actual = report[field]
            if field == "timeframe" and item["value"] not in TIMEFRAMES:
                continue
            if item["value"] != actual and not (field == "symbol" and matching_symbol):
                discrepancies.append({"field": field, "visual": item["value"], "structured": actual})
    identity = (matching_symbol and visual["symbol"]["ocr_confidence"] >= .65
                and visual.get("timeframe") and visual["timeframe"]["ocr_confidence"] >= .65
                and visual["timeframe"]["value"] == report["timeframe"])
    stamp, close = visual.get("closed_epoch"), visual.get("closed_price")
    structured = report.get("chart", {}).get("facts", {}).get("close")
    if (identity and stamp and close and min(stamp["ocr_confidence"], close["ocr_confidence"]) >= .65
            and stamp["value"] == report["candle"] and number(structured) is not None):
        try:
            displayed = float(close["value"])
            decimals = len(close["value"].split(".")[-1]) if "." in close["value"] else 0
        except ValueError:
            pass
        else:
            if abs(displayed - structured) > .5 * 10**-decimals + 1e-10:
                discrepancies.append({"field": "completed close", "visual": displayed, "structured": structured})
    return discrepancies


def _associate_axes(visual):
    geometry_result = visual.get("geometry", {})
    size = geometry_result.get("image_size")
    if not size:
        return
    for panel in geometry_result["panels"]:
        left, top, right, bottom = panel["bounds_pixels"]
        width, height = size
        marks = visual["axis_marks"]
        ticks = [(x, y, label) for x, y, label in marks
                 if right < x < min(width, right+width*.17) and top-height*.08 <= y <= bottom+height*.08
                 and _AXIS_PRICE.fullmatch(label)]
        labels = sorted((y, float(label.replace(",", ""))) for x, y, label in ticks)
        times = sorted((x, label) for x, y, label in marks
                       if left <= x <= right and bottom < y < bottom+height*.20 and _AXIS_TIME.fullmatch(label))
        panel["time_tick_labels"] = [label for _, label in times] if len(times) >= 2 else []
        if len(labels) < 3 or max(x for x, _, _ in ticks)-min(x for x, _, _ in ticks) > width*.06:
            continue
        ys, prices = zip(*labels)
        if any(a >= b for a, b in zip(ys, ys[1:])) or any(a <= b for a, b in zip(prices, prices[1:])):
            continue
        slope, intercept = linear_regression(ys, prices)
        residual = max(abs(p-(slope*y+intercept)) for y, p in labels)
        step = median(left_price-right_price for left_price, right_price in zip(prices, prices[1:]))
        if residual > .15*step or ys[-1]-ys[0] < .55*(bottom-top):
            continue
        # Only the literal labels are surfaced. Their fit is evidence of the axis, not exact OHLC.
        panel["axis_prices"] = "monotone OCR tick labels"
        panel["price_tick_labels"] = [label for _, _, label in sorted(ticks, key=lambda item: item[1])]


def inspect(report, *, ticket, capture=None, run_ocr=None, run_geometry=geometry):
    access.require(ticket)
    if run_ocr is None and (tesseract := shutil.which("tesseract")):
        def run_ocr(data):
            result = subprocess.run([tesseract, "stdin", "stdout", "--psm", "11", "tsv"], input=data,
                                    capture_output=True, timeout=8, check=True)
            return result.stdout.decode("utf-8")
    if capture is None:
        from actions.screen_processor import _capture_screen
        capture = _capture_screen
    data, _ = capture(ticket)
    access.require(ticket)
    visual = labels("")
    raw_tsv = ""
    ocr_status = "Tesseract unavailable"
    if run_ocr is not None:
        try:
            raw_tsv = run_ocr(data) or ""
            visual = labels(raw_tsv)
            ocr_status = "local OCR"
        except (OSError, ValueError, subprocess.SubprocessError):
            ocr_status = "local OCR unavailable"
    access.require(ticket)
    try:
        visual["geometry"] = run_geometry(data)
    except (ImportError, OSError, ValueError):
        visual["geometry"] = {"panels": [], "status": "local geometry unavailable"}
    _associate_axes(visual)
    access.require(ticket)
    discrepancies = reconcile(visual, report) if report else []
    if discrepancies:
        confidence = "conflicting visual and numerical observations"
    elif not report or not visual["symbol"] or not visual["timeframe"]:
        confidence = "visual identity unverified"
    else:
        confidence = "chart labels available; geometry is supplementary"
    multi_chart = None
    try:
        from core.trading_visual import inspect_chart_screen

        multi_chart = inspect_chart_screen(
            data,
            ticket=ticket,
            ocr_input=raw_tsv if raw_tsv else None,
        )
    except ScreenCaptureBlocked:
        raise
    except (ImportError, OSError, ValueError):
        multi_chart = None
    return {"visual": visual, "discrepancies": discrepancies, "ocr_status": ocr_status, "confidence": confidence,
            "multi_chart": multi_chart,
            "price_comparison_requires": "Matching instrument, timeframe and explicitly labelled closed candle timestamp"}
