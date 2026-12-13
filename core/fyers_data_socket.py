"""FYERS Data Socket worker for Sierra's optional isolated Python environment."""
from importlib.metadata import version
import json
import logging
import re
import sys
from threading import Event, Lock
from types import SimpleNamespace


class _DataSocketHTTP:
    """Cap the SDK's metadata requests to the audited public and symbol-map routes."""

    @staticmethod
    def get(url, **options):
        import requests

        if url != "https://public.fyers.in/sym_details/index_hsm_mapping.json":
            raise ValueError("FYERS public data route unavailable.")
        return requests.get(url, timeout=(3, 5), allow_redirects=False)

    @staticmethod
    def post(url, **options):
        import requests

        if url != "https://api-t1.fyers.in/data/symbol-token":
            raise ValueError("FYERS symbol lookup route unavailable.")
        data = options.get("json")
        if not isinstance(data, dict) or set(data) != {"symbols"}:
            raise ValueError("Invalid symbol metadata request.")
        return requests.post(url, **options, timeout=(3, 5), allow_redirects=False)


class _SilentLogger:
    def __init__(self, *args, **kwargs):
        pass

    @staticmethod
    def discard(*args, **kwargs):
        pass

    debug = info = warning = error = exception = discard


def data_socket(**options):
    if version("fyers-apiv3") != "3.3.0":
        raise ImportError("Unsupported FYERS Data Socket SDK.")
    from fyers_apiv3.FyersWebsocket import data_ws

    # The audited SDK unconditionally creates file handlers even with write_to_file=False.
    # Override only this SDK module's logger and HTTP helpers.
    data_ws.logging = SimpleNamespace(FileHandler=lambda _: logging.NullHandler())
    data_ws.FyersLogger = _SilentLogger
    data_ws.requests = _DataSocketHTTP
    return data_ws.FyersDataSocket(**{**options, "write_to_file": True})


EVENT_FIELDS = ("type", "s", "symbol", "ltp", "last_traded_time", "exch_feed_time",
                "vol_traded_today", "bid_price", "ask_price")


def run():
    line = sys.stdin.readline(16_385)
    request = json.loads(line)
    token, symbols = request["credential"], request["symbols"]
    if (not isinstance(token, str) or len(token) > 12000 or ":" not in token
            or not isinstance(symbols, list) or not 1 <= len(symbols) <= 16
            or not all(isinstance(symbol, str) and re.fullmatch(r"[A-Z0-9]+:[A-Z0-9][A-Z0-9_.&-]{0,69}", symbol)
                       for symbol in symbols)):
        return 2
    finished, output_lock = Event(), Lock()

    def message(data):
        if not isinstance(data, dict):
            return
        payload = {key: data[key] for key in EVENT_FIELDS if key in data and
                   type(data[key]) in (str, int, float)}
        with output_lock:
            try:
                print(json.dumps(payload, allow_nan=False), flush=True)
            except (ValueError, OSError):
                pass

    client = data_socket(access_token=token, litemode=False, write_to_file=True, reconnect=False,
                         on_connect=lambda: client.subscribe(symbols=symbols, data_type="SymbolUpdate"),
                         on_close=lambda *_: finished.set(), on_error=lambda *_: finished.set(),
                         on_message=message)
    try:
        client.connect()
        finished.wait()
    finally:
        client.close_connection()
    return 0


if __name__ == "__main__":
    try:
        sys.exit(run())
    except Exception:
        # Exceptions from the third-party SDK may include provider messages.
        sys.exit(2)
