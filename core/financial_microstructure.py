"""Aggregate order-book replay and timestamped trade-flow research."""
from bisect import bisect_left
from collections import defaultdict
import math
from decimal import Decimal

from core.financial_analysis import number
from core.financial_strategy import quote_metrics


def _int(value, label, lower, upper):
    if type(value) is not int or not lower <= value <= upper:
        raise ValueError(f"{label} must be an integer from {lower} to {upper}.")
    return value


def _positive(value, label, allow_zero=False):
    n = number(value, label)
    if not 0 <= n <= 1e12 or (n == 0 and not allow_zero):
        raise ValueError(f"Invalid {label}.")
    return n


def _book_side(levels, side):
    if not isinstance(levels, list) or not 1 <= len(levels) <= 250:
        raise ValueError(f"Supply 1–250 {side} levels.")
    result = {}
    for row in levels:
        if not isinstance(row,list) or len(row)!=2:
            raise ValueError("Book levels must contain price and quantity.")
        px, qty = _positive(row[0],"price"),_positive(row[1],"quantity")
        if px in result:
            raise ValueError("Duplicate price levels are ambiguous.")
        result[px] = qty
    return result


def _view(bids, asks, top):
    if not bids or not asks or max(bids) >= min(asks):
        raise ValueError("A complete uncrossed book with both sides is required.")
    bid, ask = max(bids), min(asks)
    bid_levels = [[p,bids[p]] for p in sorted(bids,reverse=True)[:top]]
    ask_levels = [[p,asks[p]] for p in sorted(asks)[:top]]
    total_bid, total_ask = (math.fsum(r[1] for r in rows) for rows in (bid_levels,ask_levels))
    return {"bids":bid_levels,"asks":ask_levels,"top":quote_metrics(bid,ask,bids[bid],asks[ask]),
            "displayed_bid_quantity":total_bid,"displayed_ask_quantity":total_ask,
            "displayed_depth_imbalance":(total_bid-total_ask)/(total_bid+total_ask)}


def depth_snapshot(bids, asks, top=10, simulation_side=None, quantity=None):
    """Analyze displayed aggregate liquidity and an optional static walk."""
    limit = _int(top,"Depth",1,50)
    left,right = _book_side(bids,"bid"),_book_side(asks,"ask")
    result = _view(left,right,limit)
    if simulation_side is not None or quantity is not None:
        if simulation_side not in ("buy","sell") or quantity is None:
            raise ValueError("A hypothetical book walk requires buy/sell and quantity.")
        size = _positive(quantity,"simulation quantity")
        book = right if simulation_side=="buy" else left
        remaining, fills = size,[]
        for price in sorted(book, reverse=simulation_side=="sell"):
            qty=min(remaining,book[price])
            fills.append((price,qty))
            remaining-=qty
            if remaining<=0:
                break
        filled = math.fsum(qty for _, qty in fills)
        result["hypothetical_walk"] = {
            "status":"simulation","filled_quantity":filled,"unfilled_quantity":remaining,
            "weighted_price": math.fsum(price * (qty / filled) for price, qty in fills) if filled else None,
            "levels_consumed":len(fills),
        }
    result["limitation"]="Supplied L2 snapshot. A static hypothetical walk does not model queue priority, hidden liquidity, latency or realized fills."
    return result


def replay_depth(bids, asks, snapshot_sequence, events, top=10, recent=10):
    """Apply contiguous batches of absolute L2 level sizes."""
    left,right = _book_side(bids,"bid"),_book_side(asks,"ask")
    sequence = _int(snapshot_sequence,"Snapshot sequence",0,2**53-1)
    top,recent = _int(top,"Depth",1,50),_int(recent,"Recent snapshots",1,50)
    if not isinstance(events,list) or len(events)>5000:
        raise ValueError("Provide up to 5,000 ordered update batches.")
    view = _view(left,right,top)
    previous_time = -1
    recent_views=[]
    for offset,event in enumerate(events):
        if not isinstance(event,dict) or set(event)!={"sequence","utc_ms","changes"}:
            raise ValueError("Each event needs sequence, utc_ms and changes.")
        seen_sequence=_int(event["sequence"],"Sequence",0,2**53-1)
        if seen_sequence != sequence+1:
            raise ValueError("Book update sequence is not contiguous. Supply a new snapshot.")
        stamp=_int(event["utc_ms"],"UTC milliseconds",0,4_102_444_800_000)
        if stamp<previous_time:
            raise ValueError("Book event time moved backward.")
        changes=event["changes"]
        if not isinstance(changes,list) or not 1<=len(changes)<=80:
            raise ValueError("Each update must contain 1–80 absolute level changes.")
        touched=set()
        for change in changes:
            if not isinstance(change,list) or len(change)!=3 or change[0] not in ("bid","ask"):
                raise ValueError("Use [bid or ask, price, new absolute quantity].")
            side,price,qty=change[0],_positive(change[1],"price"),_positive(change[2],"quantity",allow_zero=True)
            if (side,price) in touched:
                raise ValueError("Duplicate level update within one sequence batch.")
            touched.add((side,price))
            book=left if side=="bid" else right
            if qty == 0:
                book.pop(price,None)
            else:
                book[price]=qty
        if max(len(left),len(right))>2500 or not left or not right or max(left)>=min(right):
            raise ValueError("An update left an invalid, crossed, or excessively large book.")
        sequence,previous_time=seen_sequence,stamp
        if offset>=len(events)-recent:
            view = _view(left,right,top)
            recent_views.append({"sequence":sequence,"utc_ms":stamp,"book":view})
    return {"last_sequence":sequence,"updates":len(events),"book":view,"recent":recent_views,
            "limitation":"Aggregate L2 only. Assumes the supplied starting snapshot and contiguous batches share one feed. No fill queue or order-level reconstruction."}


def trade_flow(trades, quotes, max_quote_age_ms=60_000, horizon_ms=None, price_bin=None):
    """Use strictly prior quotes for signing and optional retrospective markout."""
    max_age=_int(max_quote_age_ms,"Maximum quote lag",1,3_600_000)
    horizon=_int(horizon_ms,"Markout horizon",1,86_400_000) if horizon_ms is not None else None
    width=_positive(price_bin,"Price bin width") if price_bin is not None else None
    if width is not None and width < 1e-12:
        raise ValueError("Price bin width must be at least 1e-12.")
    bin_width = Decimal(str(width)) if width is not None else None
    if not isinstance(quotes,list) or not 1<=len(quotes)<=5000 or not isinstance(trades,list) or not 1<=len(trades)<=5000:
        raise ValueError("Provide 1–5,000 quotes and trades.")
    times,mids=[],[]
    for row in quotes:
        if not isinstance(row,list) or len(row)!=3:
            raise ValueError("Quote rows must be [utc_ms, bid, ask].")
        at=_int(row[0],"Quote UTC milliseconds",0,4_102_444_800_000)
        bid,ask=_positive(row[1],"quote bid"),_positive(row[2],"quote ask")
        if bid>=ask or times and at<=times[-1]:
            raise ValueError("Quotes must be uncrossed, unique and strictly increasing in time.")
        times.append(at)
        mids.append((bid+ask)/2)
    bins=defaultdict(lambda:[0.0,0.0,0.0])
    previous_time=-1
    signed_buy=signed_sell=unknown=effective_total=effective_size=realized_total=realized_size=0.0
    observed_count=estimated_count=0
    for row in trades:
        if not isinstance(row,list) or len(row) not in (3,4):
            raise ValueError("Trade rows must be [utc_ms, price, quantity, optional side].")
        at=_int(row[0],"Trade UTC milliseconds",0,4_102_444_800_000)
        if at<previous_time:
            raise ValueError("Trades must be ordered by timestamp.")
        previous_time=at
        px,qty=_positive(row[1],"trade price"),_positive(row[2],"trade quantity")
        side=row[3] if len(row)==4 else None
        if side not in (None,"buy","sell","unknown"):
            raise ValueError("Side must be buy, sell, unknown or omitted.")
        index=bisect_left(times,at)-1
        mid=mids[index] if index>=0 and at-times[index]<=max_age else None
        if side in ("buy","sell"):
            sign=1 if side=="buy" else -1
            observed_count+=1
        elif mid is not None and px!=mid:
            sign=1 if px>mid else -1
            estimated_count+=1
        else:
            sign=0
        if sign>0:
            signed_buy+=qty
        elif sign<0:
            signed_sell+=qty
        else:
            unknown+=qty
        if bin_width is not None:
            price = Decimal(str(px))
            bucket=(price//bin_width)*bin_width
            bins[bucket][0 if sign>0 else 1 if sign<0 else 2]+=qty
        if sign and mid is not None:
            effective_total+=qty*2*sign*(px-mid)
            effective_size+=qty
            if horizon is not None:
                mark=bisect_left(times,at+horizon)
                if mark<len(times) and times[mark]-(at+horizon)<=max_age:
                    realized_total+=qty*2*sign*(px-mids[mark])
                    realized_size+=qty
    signed=signed_buy+signed_sell
    output={"buy_quantity":signed_buy,"sell_quantity":signed_sell,"unknown_quantity":unknown,
            "supplied_sign_count":observed_count,"estimated_sign_count":estimated_count,
            "signed_volume_delta":signed_buy-signed_sell if signed else None,
            "signed_volume_imbalance":(signed_buy-signed_sell)/signed if signed else None,
            "effective_spread":effective_total/effective_size if effective_size else None,
            "effective_spread_sample_quantity":effective_size,
            "retrospective_realized_spread":realized_total/realized_size if realized_size else None,
            "realized_spread_sample_quantity":realized_size,
            "limitation":"Midpoint signing is an estimate based on strictly earlier quotes. Ties/stale quotes remain unknown. Realized spread is retrospective only."}
    if width is not None:
        sorted_bins=sorted(bins.items(),key=lambda item:(-sum(item[1]),item[0]))[:100]
        output.update(price_bin_width=width, total_price_bins=len(bins), price_bins=[
            {"lower_price":str(key),"buy_quantity":counts[0],"sell_quantity":counts[1],"unknown_quantity":counts[2]}
            for key,counts in sorted_bins])
    return output
