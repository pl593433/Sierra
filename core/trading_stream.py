"""Bounded FYERS Data Socket observations and timestamped quote fallback."""
from collections import deque
from dataclasses import dataclass
import json
from pathlib import Path
import subprocess
import sys
from threading import RLock, Thread
import time

from core.financial_policy import child_execution_environment
from core.fyers_credentials import get_session
from core.trading_intelligence import number

MAX_SYMBOLS = 16
STREAM_MAX_AGE = 12
MAX_POINTS = 4096


@dataclass(frozen=True)
class Point:
    stamp: int
    price: float
    volume: float | None = None
    bid: float | None = None
    ask: float | None = None


class _WorkerSocket:
    """Run the vendor SDK in its own interpreter and keep credentials off argv and logs."""

    def __init__(self, *, access_token, on_connect, on_close, on_error, on_message, **options):
        self._credential = access_token
        self._on_connect = on_connect
        self._on_close = on_close
        self._on_error = on_error
        self._on_message = on_message
        self._process = None

    @staticmethod
    def _runtime():
        project = Path(__file__).resolve().parents[1]
        env = project / ".venv" / "fyers-stream"
        executable = env / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
        if not executable.is_file() or not (env / "pyvenv.cfg").is_file():
            raise ImportError("Isolated FYERS SDK environment unavailable.")
        return project, executable

    def connect(self):
        # Validates availability before reporting the subscription request to the feed.
        self._runtime()
        self._on_connect()

    def subscribe(self, *, symbols, data_type):
        if data_type != "SymbolUpdate":
            raise ValueError("Only FYERS symbol data subscriptions are supported.")
        project, executable = self._runtime()
        inherited = child_execution_environment()
        safe_keys = {"PATH", "SYSTEMROOT", "SYSTEMDRIVE", "LANG", "LC_ALL", "TEMP", "TMP", "TMPDIR"}
        env = {key: value for key, value in inherited.items() if key.upper() in safe_keys}
        self._process = subprocess.Popen(
            [str(executable), "-E", "-s", "-m", "core.fyers_data_socket"], cwd=project, env=env,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            text=True, encoding="utf-8", errors="replace",
        )
        try:
            with self._process.stdin as command:
                command.write(json.dumps({"credential": self._credential, "symbols": symbols}) + "\n")
        finally:
            self._credential = None
        Thread(target=self._receive, args=(self._process,), name="sierra-fyers-receiver", daemon=True).start()

    def _receive(self, process):
        with process.stdout:
            for line in process.stdout:
                try:
                    payload = json.loads(line)
                except ValueError:
                    continue
                self._on_message(payload)
        if process.wait() == 0:
            self._on_close()
        else:
            self._on_error()

    def close_connection(self):
        process, self._process = self._process, None
        self._credential = None
        if process is not None and process.poll() is None:
            try:
                process.terminate()
                process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
            except ProcessLookupError:
                pass


class MarketFeed:
    """One subscription. Discard observations when its connection generation changes."""

    def __init__(self, *, factory=_WorkerSocket, credentials=get_session, clock=time.time, monotonic=time.monotonic):
        self._factory = factory
        self._credentials = credentials
        self._clock = clock
        self._mono = monotonic
        self._lock = RLock()
        self._symbols = ()
        self._generation = 0
        self._client = None
        self._enabled = False
        self._live = {}
        self._quotes = {}
        self._started = 0
        self._retry_at = 0
        self._failures = 0
        self._status = "polling"

    def configure(self, symbols=(), *, streaming=False):
        symbols = tuple(sorted(set(symbols)))
        if len(symbols) > MAX_SYMBOLS:
            raise ValueError("Too many FYERS streaming symbols.")
        with self._lock:
            previous = self._client
            if (symbols, streaming) != (self._symbols, self._enabled):
                self._generation += 1
                self._client = None
                self._symbols, self._enabled = symbols, streaming
                self._live.clear()
                self._quotes.clear()
                self._failures = self._retry_at = 0
                self._status = "polling"
            elif previous and self._status in {"connecting", "subscription requested", "subscribed", "streaming"}:
                newest = max((rows[-1].stamp for rows in self._live.values() if rows), default=0)
                silence = self._clock() - newest if newest else self._mono() - self._started
                if silence < 45:
                    return
                self._fail(self._generation, "stream silent")
            client = self._client
            self._client = None
            start = self._enabled and symbols and self._mono() >= self._retry_at
            generation = self._generation
        self._close(client or previous)
        if start:
            self._start(generation, symbols)

    @staticmethod
    def _close(client):
        if client is not None:
            try:
                client.close_connection()
            except Exception:
                pass

    def stop(self):
        self.configure()

    def _fail(self, generation, reason):
        with self._lock:
            if generation != self._generation:
                return
            self._generation += 1
            self._live.clear()
            self._status = reason
            self._failures += 1
            self._retry_at = self._mono() + min(300, 5 * 2**min(self._failures-1, 6))

    def _start(self, generation, symbols):
        client = None
        try:
            if self._factory is _WorkerSocket:
                _WorkerSocket._runtime()
            session = self._credentials()
            if not session:
                self._fail(generation, "FYERS session unavailable")
                return

            def opened(*_):
                if generation != self._generation:
                    return
                try:
                    client.subscribe(symbols=list(symbols), data_type="SymbolUpdate")
                except Exception:
                    self._fail(generation, "subscription failed")
                    return
                with self._lock:
                    if generation == self._generation and self._status == "connecting":
                        self._status = "subscription requested"

            client = self._factory(
                access_token=":".join(session), litemode=False, write_to_file=False, reconnect=False,
                on_connect=opened, on_close=lambda *_: self._fail(generation, "stream disconnected"),
                on_error=lambda *_: self._fail(generation, "stream error"),
                on_message=lambda message: self._message(generation, message),
            )
            with self._lock:
                if generation != self._generation:
                    return
                self._client = client
                self._status = "connecting"
                self._started = self._mono()
            client.connect()
        except ImportError:
            self._close(client)
            self._fail(generation, "FYERS Data Socket SDK unavailable")
        except Exception:
            self._close(client)
            self._fail(generation, "stream connection failed")

    def _message(self, generation, message):
        if not isinstance(message, dict):
            return
        if message.get("type") == "sub":
            if message.get("s") == "error":
                self._fail(generation, "subscription rejected")
            elif message.get("s") == "ok":
                with self._lock:
                    if generation == self._generation and self._status != "streaming":
                        self._status = "subscribed"
            return
        kind = message.get("type")
        if kind not in {"sf", "if"}:
            return
        now = self._clock()
        stamp = message.get("last_traded_time") if kind == "sf" else message.get("exch_feed_time")
        feed_time = message.get("exch_feed_time")
        if feed_time is not None and (type(feed_time) is not int or not now-30 <= feed_time <= now+2):
            return
        if type(stamp) is not int or not now-30 <= stamp <= now+2:
            return
        point = self._point(stamp, message.get("ltp"), message.get("vol_traded_today"),
                            message.get("bid_price"), message.get("ask_price"))
        symbol = message.get("symbol")
        with self._lock:
            if generation != self._generation or not isinstance(symbol, str) or symbol not in self._symbols:
                return
            if point and self._append(self._live, symbol, point):
                self._status = "streaming"
                self._failures = 0

    @staticmethod
    def _point(stamp, price, volume, bid, ask):
        price = number(price)
        if price is None or price <= 0:
            return None
        volume, bid, ask = map(number, (volume, bid, ask))
        if bid is None or ask is None or not 0 < bid <= ask:
            bid = ask = None
        return Point(stamp, price, volume if volume is not None and volume >= 0 else None, bid, ask)

    @staticmethod
    def _append(storage, symbol, point):
        rows = storage.setdefault(symbol, deque(maxlen=MAX_POINTS))
        if rows and point.stamp < rows[-1].stamp:
            return False
        for prior in reversed(rows):
            if prior.stamp != point.stamp:
                break
            if (prior.price, prior.volume) == (point.price, point.volume):
                if prior is rows[-1] and (prior.bid, prior.ask) != (point.bid, point.ask):
                    rows[-1] = point
                return False
        rows.append(point)
        return True

    def quotes(self, quotes, now):
        with self._lock:
            for symbol, row in quotes.items():
                stamp = row.get("provider_time")
                if (symbol in self._symbols and row.get("recent_timestamp")
                        and type(stamp) in (int, float) and 0 <= now-stamp <= 300):
                    point = self._point(int(stamp), row.get("price"), None, row.get("bid"), row.get("ask"))
                    if point:
                        self._append(self._quotes, symbol, point)

    def snapshot(self, now, *, quote_max_age=60):
        with self._lock:
            symbols = {}
            # Only the current and immediately preceding longest windows are needed.
            floor = now - 1800
            for symbol in self._symbols:
                live = self._live.get(symbol)
                quotes = self._quotes.get(symbol)
                if live and 0 <= now-live[-1].stamp <= STREAM_MAX_AGE:
                    points, source = live, "FYERS Data Socket samples"
                elif quotes and 0 <= now-quotes[-1].stamp <= quote_max_age:
                    points, source = quotes, "FYERS polled quote samples"
                else:
                    continue
                symbols[symbol] = (source, [row for row in points if floor <= row.stamp <= now])
            return self._status, symbols
