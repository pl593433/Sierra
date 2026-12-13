"""Conservative local detection of conventional red/green candlestick chart geometry."""
from collections import defaultdict
from statistics import median


def geometry(image_bytes):
    import cv2
    import numpy as np

    pixels = cv2.imdecode(np.frombuffer(image_bytes, dtype=np.uint8), cv2.IMREAD_COLOR)
    if pixels is None or min(pixels.shape[:2]) < 100:
        return {"panels": [], "status": "image geometry unavailable"}
    height, width = pixels.shape[:2]
    hsv = cv2.cvtColor(pixels, cv2.COLOR_BGR2HSV)
    saturated = (hsv[:, :, 1] >= 88) & (hsv[:, :, 2] >= 58)
    components = []
    for direction, hue in (("up-colour", (hsv[:, :, 0] >= 35) & (hsv[:, :, 0] <= 102)),
                           ("down-colour", (hsv[:, :, 0] <= 11) | (hsv[:, :, 0] >= 168))):
        mask = np.array(saturated & hue, dtype=np.uint8)
        n, indices, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
        for idx in range(1, min(n, 12000)):
            x, y, w, h, count = map(int, stats[idx])
            if not 3 <= w <= min(44, width//14) or not 4 <= h <= height//3 or count < 12:
                continue
            shape = indices[y:y+h, x:x+w] == idx
            fill = shape.sum(axis=1)
            bands = np.flatnonzero(fill >= max(3, w*.72))
            if len(bands) < 3 or bands[-1] - bands[0] + 1 != len(bands):
                continue
            if not np.all(fill > 0) or len(bands) == h:
                continue
            components.append({"x": x+w/2, "width": w, "top": y+int(bands[0]), "bottom": y+int(bands[-1]),
                               "wick_top": y, "wick_bottom": y+h-1, "direction": direction})
    panels = []
    for cluster in _groups(components, height, width):
        price_x = [item["x"] for item in cluster]
        upper = min(item["wick_top"] for item in cluster)
        lower = max(item["wick_bottom"] for item in cluster)
        left, right = int(min(price_x)), int(max(price_x))
        step = median(b-a for a, b in zip(price_x, price_x[1:]))
        span = lower-upper
        if span < 12 or step <= 0:
            continue
        highs, lows = [row["wick_top"] for row in cluster], [row["wick_bottom"] for row in cluster]
        panel = {"bounds_pixels": [left, upper, right, lower], "candle_count": len(cluster),
                 "candles": cluster, "confidence": "moderate", "axis_prices": "uncalibrated",
                 "geometry": _structure(highs, lows, span)}
        panel.update(_lines_and_volume(pixels, saturated, panel["bounds_pixels"], step))
        panels.append(panel)
    return {"panels": panels, "status": "chart geometry candidates" if panels else "conventional candle geometry unverified",
            "image_size": [width, height],
            "limitation": "Pixel coordinates and colour classes are visual evidence. Price, time and candle completeness require verified labels."}


def _groups(items, height, width):
    """Group candle-width neighborhoods, then separate stacked rows by actual spatial gaps."""
    bands = []
    for item in sorted(items, key=lambda row: (row["top"], row["x"])):
        for band in bands:
            if (item["top"] <= band["bottom"] + height*.085
                    and abs(item["width"]-band["width"]) <= max(2, band["width"]*.28)):
                band["items"].append(item)
                band["bottom"] = max(band["bottom"], item["wick_bottom"])
                break
        else:
            bands.append({"bottom": item["wick_bottom"], "width": item["width"], "items": [item]})
    output = []
    for band in bands:
        runs = [[]]
        for item in sorted(band["items"], key=lambda row: row["x"]):
            group = runs[-1]
            if group and item["x"] - group[-1]["x"] > max(width*.09, item["width"]*7):
                group = []
                runs.append(group)
            group.append(item)
        for group in runs:
            if len(group) < 5:
                continue
            gaps = [b["x"]-a["x"] for a, b in zip(group, group[1:])]
            step = median(gaps)
            if step <= 0 or step < median(row["width"] for row in group)*1.05:
                continue
            if sum(abs(gap-step) <= step*.25 for gap in gaps) < .65*len(gaps):
                continue
            if len({row["direction"] for row in group}) < 2:
                continue
            output.append(group[-80:])
    return sorted(output, key=lambda group: len(group), reverse=True)[:6]


def _structure(highs, lows, span):
    tolerance = max(2, span*.08)
    old_high, old_low = min(highs[:-2]), max(lows[:-2])
    breakout = highs[-2] < old_high-tolerance
    breakdown = lows[-2] > old_low+tolerance
    return {
        "resistance_y": old_high, "support_y": old_low,
        "compression_candidate": max(lows[-4:])-min(highs[-4:]) < .65*span,
        "upside_break_candidate": breakout, "downside_break_candidate": breakdown,
        "boundary_revisit_candidate": (breakout and abs(lows[-1]-old_high) <= tolerance or
                                       breakdown and abs(highs[-1]-old_low) <= tolerance),
    }


def _lines_and_volume(pixels, saturated, bounds, step):
    import cv2

    left, top, right, bottom = bounds
    h, w = pixels.shape[:2]
    pad = int(max(6, step))
    x0, x1 = max(0, left-pad), min(w, right+pad)
    lift = max(12, (bottom-top)//3)
    y0, y1 = max(0, top-lift), min(h, bottom+lift)
    edges = cv2.Canny(cv2.cvtColor(pixels[y0:y1, x0:x1], cv2.COLOR_BGR2GRAY), 60, 135)
    segments = cv2.HoughLinesP(edges, 1, 3.141592653589793/180, 25, minLineLength=max(18, int((right-left)*.5)),
                               maxLineGap=6)
    horizontals, trends, axes = [], [], []
    for coords in ([] if segments is None else segments[:, 0]):
        xa, ya, xb, yb = (int(value) for value in coords)
        absolute = [xa+x0, ya+y0, xb+x0, yb+y0]
        if abs(ya-yb) <= 2 and abs(xb-xa) > (right-left)*.45:
            (axes if ya+y0 > bottom else horizontals).append(absolute)
        elif abs(xa-xb) <= 2 and abs(yb-ya) > (bottom-top)*.65:
            axes.append(absolute)
        elif abs(xb-xa) > (right-left)*.50 and abs(ya-yb) >= 4:
            trends.append(absolute)
    cropped = saturated[min(h, bottom+3):min(h, bottom+max(30, (bottom-top))), x0:x1]
    volume = defaultdict(int)
    for y, row in enumerate(cropped):
        if int(row.sum()) >= max(6, int((right-left)*.12)):
            volume[int(y//4)*4] += 1
    return {"axis_candidates": axes[:8], "horizontal_candidates": horizontals[:10],
            "trendline_candidates": trends[:10], "channel_candidate": _parallel(trends),
            "secondary_panel_candidate": bool(volume), "volume_panel_candidate": bool(volume)}


def _parallel(lines):
    slopes = [(d-b)/(c-a) for a, b, c, d in lines if abs(c-a) > 0]
    return any(abs(first-second) < .08 and abs(lines[i][1]-lines[j][1]) > 8
               for i, first in enumerate(slopes) for j, second in enumerate(slopes) if j > i)
