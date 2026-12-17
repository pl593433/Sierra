"""
One place where the assistant's one-shot Gemini calls are made.

WHY THIS EXISTS
    The live conversation runs on the Live API and is not what this file is
    about. Everything else — reading a screenshot, parsing a flight page,
    turning a request into a shell command, working out which WhatsApp button
    answers a call — was a separate `genai.Client(...)` built at the point of
    use, with the model name written inline. Sixteen files did it, twenty-six
    times, and not one of them set a timeout.

    That is not tidiness, it is three real faults:

    NO TIMEOUT.  The SDK waits forever by default. `gemini-flash-latest` spent
    an afternoon returning 504 DEADLINE_EXCEEDED, and every one of those calls
    became an unbounded hang — measured at ten seconds of silence while a phone
    rang, and worse elsewhere, because nothing was there to give up.

    NO FALLBACK.  One hardcoded alias meant that when that alias was unwell,
    the feature was simply gone. A ladder costs nothing when the first rung
    works and saves the feature when it does not.

    NO SINGLE PLACE TO CHANGE.  A new model release meant editing sixteen files
    and hoping none were missed.

THE LIVE MODEL DOES THIS WORK, AND IT LEADS THE LADDER
    Not the user's conversation — a separate, throwaway session per call, so
    nothing a plugin asks is ever heard by the person at the microphone.

    It leads because of quota. This is a voice assistant; the Live API is the
    dependency it already has, and it draws on a different pool from the text
    models. On the free tier it is the TEXT pool that runs out, and when it does
    every side call fails and the feature behind it dies with it. Putting Live
    first means ordinary use stops spending the pool that runs dry.

    The reply arrives through output_transcription, because these models refuse
    response_modalities=["TEXT"] with a 1007 — they only speak. That sounds
    fatal for structured output and is not: the transcription is the model's own
    text of what it said, and it returned "Mum ❤ click here for contact info",
    indented Python inside markdown fences, and src/utils/helpers_v2.py
    character for character.

    It cannot carry grounding metadata, so grounded web search stays on REST.

THE LADDER, MEASURED
    Live, one throwaway session:
        connect                     0.24s
        short structured JSON       1.7 - 2.8s
        2300 characters of code     3.39s, not truncated
        three concurrent sessions   all fine, 4.77s wall clock
    REST text models, same prompt, same afternoon:
        gemini-2.5-flash-lite       0.76s   ...then 429, quota exhausted
        gemini-2.5-flash            0.80s   ...then 429
        gemini-flash-lite-latest    2.58s
        gemini-flash-latest         504, every time
    So REST is two to four times quicker while it lasts, and the whole point of
    the ladder is that it does not last. Pinned REST names sit behind Live;
    rolling `-latest` aliases sit behind those, because they were the ones
    having a bad day.

    Where the answer depends only on stable input, cache it and neither pool is
    touched twice: `plugins/_whatsapp_core.py` is the worked example — one
    request per WhatsApp language for the lifetime of the install.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import sys
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path

from core._test_isolation import bootstrap_if_testing
from core import runtime_metrics

bootstrap_if_testing()

if getattr(sys, "frozen", False):
    _BASE = Path(sys.executable).parent
else:
    _BASE = Path(__file__).resolve().parent.parent

_KEY_FILE = Path(os.environ["SIERRA_CONFIG_FILE"]) if os.environ.get("SIERRA_CONFIG_FILE") else (_BASE / "config" / "api_keys.json")

# Ladders, tried left to right. Change a model HERE and the whole app follows.
FAST = "fast"      # short classification, extraction, one-line decisions
SMART = "smart"    # reasoning, generation, long documents, images
SEARCH = "search"  # grounded search — REST only, see below

# A rung that means "ask the Live model instead", through a short throwaway
# session rather than the REST text API.
#
# WHY IT LEADS
#     This is a voice assistant: the Live API is the dependency it already has,
#     and it draws on a DIFFERENT quota pool from the text models. On the free
#     tier the text pool is the one that runs out — an afternoon of ordinary use
#     exhausts it, and when it does, every one of these side calls fails and the
#     feature behind it dies. The Live pool is untouched by that.
#
# WHAT IT COSTS, MEASURED
#     connect                      0.24s
#     short structured JSON        1.7 - 2.8s   (REST: 0.76s)
#     2300 characters of code      3.39s, not truncated
#     three concurrent sessions    all fine, 4.77s wall clock
#     So it is two to four times slower than REST when REST is available, and
#     infinitely faster than REST when REST is out of quota.
#
# THE THING WORTH KNOWING
#     These models only speak — response_modalities=["TEXT"] is refused with a
#     1007. The reply comes back through output_transcription, which sounds like
#     it would mangle anything structured. It does not: it is the model's own
#     text of what it said, and it survived "Mum ❤ click here for contact info",
#     indented Python inside markdown fences, and src/utils/helpers_v2.py
#     character for character. That is what makes this usable at all.
#
#     What it cannot carry is grounding metadata, so grounded web search stays
#     on REST — see SEARCH.
LIVE = "live"

_LADDERS = {
    FAST: (LIVE, "gemini-2.5-flash-lite", "gemini-2.5-flash"),
    SMART: (LIVE, "gemini-2.5-flash", "gemini-2.5-flash-lite"),
    # Grounded search needs response.candidates[...].grounding_metadata, which a
    # Live turn does not produce. REST only, and it says so rather than silently
    # returning an answer with no sources behind it.
    SEARCH: ("gemini-2.5-flash", "gemini-flash-latest", "gemini-2.5-flash-lite"),
}

# The Live model to use for one-shot calls. main.py owns the real one; this is
# only the fallback for when this module is imported without it (tests).
_LIVE_FALLBACK = "models/gemini-3.1-flash-live-preview"

# How many one-shot Live sessions may exist at once.
#
# THE USER'S CONVERSATION OUTRANKS EVERY SIDE CALL.
# Nothing here can reach the microphone or the speaker — main.py has exactly one
# `.receive()` and it is bound to its own session, and audio only reaches the
# speaker through that one loop — so a side call cannot answer the user or talk
# over the reply. Verified alongside a live main session: four side calls fired
# while it was connected, each got its own answer, and the main session replied
# correctly both before and after with no errors.
#
# What a side call CAN do is take up a concurrent-session slot. That is the one
# way it could hurt the conversation, so it is capped, and a call that cannot
# get a slot quickly does not queue behind the others — it falls to the REST
# rung, which is what the ladder is for.
# Three, from the measurement: four side calls plus the conversation ran
# together without complaint, so three leaves the conversation a slot in hand
# while still covering any burst this app actually produces — tool calls run one
# after another, and the screen agent's loop is sequential.
_LIVE_SLOTS = threading.BoundedSemaphore(3)
_LIVE_SLOT_WAIT = 3.0

_ONE_SHOT_SYSTEM = (
    "You are a data-processing function, not an assistant and not in a "
    "conversation. There is no person listening to you. Produce exactly the "
    "output the request asks for and nothing else: no greeting, no "
    "acknowledgement, no 'Understood', no explanation, no closing remark, no "
    "restating of the question. If the request asks for JSON, emit only the "
    "JSON. If it asks for code, emit only the code. If it asks for one word, "
    "emit that one word. Preserve the exact spelling, punctuation, capitals "
    "and whitespace of anything you are asked to copy or return."
)

# Milliseconds. Not a preference: the API rejects anything under ten seconds
# with "Minimum allowed deadline is 10s", so this is the tightest bound it will
# accept. Callers with a long job (a whole document, a big image) pass more.
DEFAULT_TIMEOUT_MS = 10_000
MIN_TIMEOUT_MS = 10_000

_key_lock = threading.Lock()
_cached_key: str | None = None

_MODEL_NAME = re.compile(r"(?:models/)?gemini-[a-z0-9][a-z0-9.-]{0,79}", re.I)
_secondary_models: dict[str, tuple[str, ...]] = {}
_token_budget_cap: int | None = None

_RETRY_DELAYS = {"quota": 300, "unavailable": 120, "transient": 2}
_MAX_HEALTH_ENTRIES = 128
_health_lock = threading.Lock()
_MAX_PROMPT_CHARS = 120_000
_CACHE_CAPACITY = 64
_CACHE_DEFAULT_TTL = 120.0
_cache_lock = threading.Lock()
_response_cache: OrderedDict[str, tuple[float, object]] = OrderedDict()
_inflight_lock = threading.Lock()
_inflight: dict[str, tuple[threading.Event, list]] = {}


@dataclass
class _Health:
    failures: int
    retry_at: float
    probing: bool = False


_health: OrderedDict[tuple[bytes, str, str], _Health] = OrderedDict()


class _LiveSlotBusy(RuntimeError):
    """Local concurrency limit, independent of provider health."""


def _admit(route):
    with _health_lock:
        state = _health.get(route)
        if state is None:
            return True
        if state.probing or time.monotonic() < state.retry_at:
            return False
        state.probing = True
        return True


def _record(route, outcome, retry_after=0):
    with _health_lock:
        previous = _health.get(route)
        if outcome not in _RETRY_DELAYS:
            if previous is not None and previous.probing:
                _health.pop(route, None)
            return
        failures = min(8, (previous.failures if previous else 0) + 1)
        delay = max(min(86400, retry_after), min(1800, _RETRY_DELAYS[outcome] * 2 ** (failures - 1)))
        _health[route] = _Health(failures, time.monotonic() + delay)
        _health.move_to_end(route)
        if len(_health) > _MAX_HEALTH_ENTRIES:
            _health.popitem(last=False)


def _is_transient_transport_error(exc) -> bool:
    if isinstance(exc, (TimeoutError, ConnectionError)):
        return True
    mod = getattr(type(exc), "__module__", "")
    if mod.startswith("httpx"):
        from httpx import NetworkError, TimeoutException
        return isinstance(exc, (NetworkError, TimeoutException))
    httpx_mod = sys.modules.get("httpx")
    if httpx_mod is not None:
        return isinstance(exc, (httpx_mod.NetworkError, httpx_mod.TimeoutException))
    return False


def _failure(exc):
    """Classify SDK and transport failures without logging request details."""
    if isinstance(exc, _LiveSlotBusy):
        return "busy"
    response = getattr(exc, "response", None)
    code = getattr(response, "status_code", None) or getattr(exc, "code", None)
    status = getattr(exc, "status", None)
    if code == 429 or status == "RESOURCE_EXHAUSTED":
        return "quota"
    if code == 401 or status == "UNAUTHENTICATED":
        return "authentication"
    if code == 404 or status == "NOT_FOUND":
        return "unavailable"
    if _is_transient_transport_error(exc) or code in {408, 500, 502, 503, 504, 1011, 1013}:
        return "transient"
    # Some transports report Google RPC status via the exception message.
    if code is None and re.search(r"\b(429|RESOURCE_EXHAUSTED)\b", str(exc)[:512]):
        return "quota"
    return "rejected"


def _retry_after(exc):
    headers = getattr(getattr(exc, "response", None), "headers", None)
    value = headers.get("Retry-After") if headers else None
    if not value:
        return 0
    try:
        return max(0, int(value))
    except (ValueError, TypeError):
        from email.utils import parsedate_to_datetime

        try:
            return max(0, parsedate_to_datetime(value).timestamp() - time.time())
        except (ValueError, TypeError, OverflowError, OSError):
            return 0


def _configured_models(data):
    raw = data.get("gemini_secondary_models")
    if not isinstance(raw, dict):
        return {}
    result = {}
    for tier in _LADDERS:
        names = raw.get(tier)
        if isinstance(names, list):
            result[tier] = tuple(dict.fromkeys(
                name.removeprefix("models/") for name in names[:8]
                if isinstance(name, str) and _MODEL_NAME.fullmatch(name)
            ))[:3]
    return result


def api_key(refresh: bool = False) -> str:
    """Read the existing Gemini key and optional secondary model settings."""
    global _cached_key, _secondary_models, _token_budget_cap
    with _key_lock:
        if _cached_key is not None and not refresh:
            return _cached_key
        try:
            data = json.loads(_KEY_FILE.read_text(encoding="utf-8"))
            _cached_key = str(data.get("gemini_api_key") or "")
            _secondary_models = _configured_models(data)
            raw_budget = data.get("model_token_budget")
            _token_budget_cap = raw_budget if type(raw_budget) is int and raw_budget > 0 else None
        except (OSError, ValueError, AttributeError):
            _cached_key = ""
            _secondary_models = {}
            _token_budget_cap = None
        return _cached_key


def _within_token_budget() -> bool:
    if _token_budget_cap is None:
        return True
    usage = runtime_metrics.token_usage().get("gemini", {})
    total = usage.get("prompt", 0) + usage.get("output", 0)
    return total < _token_budget_cap


def _record_usage(reply, contents) -> None:
    meta = getattr(reply, "usage_metadata", None)
    prompt_tok = int(getattr(meta, "prompt_token_count", 0) or 0) if meta else 0
    output_tok = int(getattr(meta, "candidates_token_count", 0) or 0) if meta else 0
    if not prompt_tok and isinstance(contents, str):
        prompt_tok = max(1, len(contents) // 4)
    if not output_tok:
        txt = getattr(reply, "text", None) or ""
        if txt:
            output_tok = max(1, len(txt) // 4)
    runtime_metrics.record_tokens("gemini", prompt_tok, output_tok)


def fit_contents_to_budget(contents, max_chars: int = _MAX_PROMPT_CHARS):
    """Trim oversized string prompts while keeping head instructions and recent tail."""
    if not isinstance(contents, str) or len(contents) <= max_chars:
        return contents
    head = max_chars // 2
    tail = max_chars - head - 32
    return contents[:head] + "\n...[truncated for context]...\n" + contents[-max(0, tail):]


def _request_digest(credential_id: bytes, tier: str, contents, config, text_only: bool) -> str | None:
    try:
        payload = json.dumps({
            "tier": tier,
            "contents": contents if isinstance(contents, (str, list, dict)) else str(contents),
            "config": config if isinstance(config, dict) else str(config),
            "text_only": bool(text_only),
        }, sort_keys=True, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        return None
    h = hashlib.sha256(credential_id)
    h.update(payload.encode("utf-8", errors="replace"))
    return h.hexdigest()


def clear_cache() -> None:
    with _cache_lock:
        _response_cache.clear()


def health_snapshot() -> list[dict[str, object]]:
    """Return sanitized per-route circuit breaker diagnostics without exposing keys."""
    now = time.monotonic()
    with _health_lock:
        return [
            {
                "endpoint": endpoint,
                "model": model_id,
                "failures": state.failures,
                "probing": state.probing,
                "cooldown_remaining_s": round(max(0.0, state.retry_at - now), 2),
            }
            for (_cred, endpoint, model_id), state in _health.items()
        ]


def _rungs(tier, config, text_only):
    if tier in _LADDERS:
        preferred = _secondary_models.get(tier, ())
        defaults = _LADDERS[tier]
        first = defaults[:1] if defaults[0] == LIVE else ()
        models = tuple(dict.fromkeys(first + preferred + defaults))
    else:
        models = (tier,) + tuple(model for model in _LADDERS[SMART] if model != tier)

    def config_value(field):
        return config.get(field) if isinstance(config, dict) else getattr(config, field, None)

    rest_required = text_only or any(
        config_value(field) is not None
        for field in ("response_schema", "response_json_schema", "response_mime_type", "tools")
    )
    return tuple(model for model in models if model != LIVE or not rest_required)


def client(timeout_ms: int = DEFAULT_TIMEOUT_MS, key: str = ""):
    """A configured genai.Client with a deadline on it. Raises if there is no
    key, because a caller that cannot work without one should say so."""
    from google import genai
    from google.genai import types as gtypes

    key = key or api_key()
    if not key:
        raise RuntimeError("no Gemini API key is configured")
    return genai.Client(
        api_key=key,
        http_options=gtypes.HttpOptions(timeout=max(MIN_TIMEOUT_MS, int(timeout_ms))),
    )


class _Reply:
    """What a Live turn hands back, shaped like the REST response's `.text` so
    every existing call site keeps working unchanged."""

    __slots__ = ("text",)

    def __init__(self, text: str):
        self.text = text


def _live_model() -> str:
    """Whatever main.py is running, so upgrading the assistant upgrades this."""
    return getattr(sys.modules.get("main"), "LIVE_MODEL", None) or _LIVE_FALLBACK


def _to_live_parts(contents) -> list:
    """REST `contents` -> Live `parts`. Accepts a bare string, a list of
    strings, and the SDK's Part objects (which is how every image is passed
    here), because those are the three shapes the call sites actually use."""
    import base64

    items = contents if isinstance(contents, (list, tuple)) else [contents]
    parts = []
    for item in items:
        if isinstance(item, str):
            parts.append({"text": item})
            continue
        blob = getattr(item, "inline_data", None)
        if blob is not None:
            data = getattr(blob, "data", None)
            mime = getattr(blob, "mime_type", None) or "application/octet-stream"
            if isinstance(data, bytes):
                data = base64.b64encode(data).decode("ascii")
            parts.append({"inline_data": {"mime_type": mime, "data": data}})
            continue
        txt = getattr(item, "text", None)
        if txt:
            parts.append({"text": txt})
            continue
        if isinstance(item, dict):
            parts.append(item)
    return parts


async def _live_turn(parts: list, system: str, key: str, timeout_s: float) -> str:
    from google import genai
    from google.genai import types as gtypes

    cl = genai.Client(api_key=key, http_options={"api_version": "v1beta"})
    # Silence the persona, or it answers instead of complying.
    #
    # These are conversational models and they behave like it: asked "Reply with
    # one word: ok" a Live turn came back with "Understood." — it treated the
    # instruction as something to acknowledge rather than something to do. The
    # REST models do not, because nobody ever taught them to be in a
    # conversation. Every call through this module wants a value, not a reply,
    # so the session is told what it is before it is told what to do.
    kwargs = {
        "response_modalities": ["AUDIO"],
        "output_audio_transcription": {},
        "system_instruction": _ONE_SHOT_SYSTEM + (f"\n\n{system}" if system else ""),
    }

    cm = cl.aio.live.connect(model=_live_model(),
                             config=gtypes.LiveConnectConfig(**kwargs))
    session = await asyncio.wait_for(cm.__aenter__(), 30)
    try:
        await session.send_client_content(
            turns={"role": "user", "parts": parts}, turn_complete=True)
        chunks: list[str] = []

        async def drain():
            async for resp in session.receive():
                sc = getattr(resp, "server_content", None)
                if sc and sc.output_transcription and sc.output_transcription.text:
                    chunks.append(sc.output_transcription.text)

        await asyncio.wait_for(drain(), timeout=timeout_s)
        # The transcription can trail the audio turn by a beat; a short second
        # drain stops a reply being cut mid-token. chat_takeover learned this
        # the same way and for the same reason.
        try:
            await asyncio.wait_for(drain(), timeout=1.5)
        except asyncio.TimeoutError:
            pass
        return "".join(chunks).strip()
    finally:
        try:
            await cm.__aexit__(None, None, None)
        except Exception:
            pass


def _live_call(contents, config, timeout_ms: int, key: str):
    """One throwaway Live session, run on its own loop in its own thread.

    A dedicated thread rather than asyncio.run() on the caller's: these are
    invoked from plugin executor threads, from UI worker threads and from
    main.py's own event loop, and asyncio.run() inside a thread that already has
    a running loop raises. Its own thread has no loop to collide with, wherever
    it was called from.

    Reconnecting costs 0.24s, so nothing is kept alive between calls — no
    session lifetime cap to manage, no GoAway to handle, no shared state.
    """
    system = ""
    if config is not None:
        system = getattr(config, "system_instruction", None) or \
            (config.get("system_instruction") if isinstance(config, dict) else "") or ""

    parts = _to_live_parts(contents)
    if not parts:
        return None

    if not _LIVE_SLOTS.acquire(timeout=_LIVE_SLOT_WAIT):
        # Every slot is busy. Do not wait it out: falling to REST costs less
        # than holding a session the user's conversation might want.
        raise _LiveSlotBusy("no one-shot Live slot available")

    box: dict = {}
    budget = max(MIN_TIMEOUT_MS, timeout_ms) / 1000.0

    async def bounded_turn():
        return await asyncio.wait_for(_live_turn(parts, str(system), key, budget), timeout=budget)

    def runner():
        try:
            box["text"] = asyncio.run(bounded_turn())
        except BaseException as exc:
            box["error"] = exc
        finally:
            _LIVE_SLOTS.release()

    worker = threading.Thread(target=runner, daemon=True, name="gemini-live-oneshot")
    try:
        worker.start()
    except BaseException:
        _LIVE_SLOTS.release()
        raise
    worker.join(timeout=budget + 1)
    if worker.is_alive():
        # The worker owns its slot until the transport actually closes.
        raise TimeoutError("one-shot Live transport did not close before its deadline")
    if "error" in box:
        raise box["error"]
    text = box.get("text")
    return _Reply(text) if text else None


def call(contents, tier: str = FAST, config=None,
         timeout_ms: int = DEFAULT_TIMEOUT_MS, key: str = "", *, text_only=False, max_attempts=None,
         cache: bool = False, cache_ttl: float = _CACHE_DEFAULT_TTL, dedup: bool = False):
    """Run one generation, walking the ladder until one answers.

    Returns the SDK's own response object, so callers that need more than the
    text — grounding metadata, candidates, usage — still get it. Returns None
    when every model on the ladder failed; the reason for each is printed, since
    a silent None during a session nobody can debug is how the original problem
    stayed hidden.
    """
    configured_key = api_key()
    resolved_key = key or configured_key
    if not resolved_key:
        print("[Gemini] no Gemini API key is configured")
        return None
    if not _within_token_budget():
        print("[Gemini] configured token budget reached")
        return None

    contents = fit_contents_to_budget(contents)
    models = _rungs(tier, config, text_only)
    credential_id = hashlib.sha256(resolved_key.encode()).digest()
    digest = _request_digest(credential_id, tier, contents, config, text_only) if (cache or dedup) else None

    if cache and digest:
        now = time.monotonic()
        with _cache_lock:
            cached_entry = _response_cache.get(digest)
            if cached_entry is not None:
                if cached_entry[0] > now:
                    _response_cache.move_to_end(digest)
                    runtime_metrics.record(runtime_metrics.Metric.MODEL_CACHE_HIT)
                    return cached_entry[1]
                del _response_cache[digest]
        runtime_metrics.record(runtime_metrics.Metric.MODEL_CACHE_MISS)

    owner_flight = False
    flight_event = None
    flight_box = None
    if dedup and digest:
        with _inflight_lock:
            existing = _inflight.get(digest)
            if existing is None:
                flight_event = threading.Event()
                flight_box = []
                _inflight[digest] = (flight_event, flight_box)
                owner_flight = True
            else:
                flight_event, flight_box = existing
        if not owner_flight and flight_event is not None:
            if flight_event.wait(timeout=max(MIN_TIMEOUT_MS, timeout_ms) / 1000.0 + 2.0):
                runtime_metrics.record(runtime_metrics.Metric.MODEL_DEDUP)
                return flight_box[0] if flight_box else None

    budget = len(models) if max_attempts is None else max(0, max_attempts)
    attempts = 0
    cl = None
    final_reply = None
    try:
        for model in models:
            if attempts >= budget:
                break
            endpoint = "live" if model == LIVE else "grounded" if tier == SEARCH else "text"
            model_id = _live_model() if model == LIVE else model.removeprefix("models/")
            route = (credential_id, endpoint, model_id)
            if not _admit(route):
                runtime_metrics.record(runtime_metrics.Metric.GEMINI_SKIPPED)
                continue
            started = time.monotonic()
            attempts += 1
            try:
                if model == LIVE:
                    reply = _live_call(contents, config, timeout_ms, resolved_key)
                    if reply is None:
                        raise RuntimeError("the Live turn came back empty")
                else:
                    if cl is None:
                        cl = client(timeout_ms=timeout_ms, key=resolved_key)
                    kwargs = {"model": model, "contents": contents}
                    if config is not None:
                        kwargs["config"] = config
                    reply = cl.models.generate_content(**kwargs)
            except Exception as exc:
                outcome = _failure(exc)
                _record(route, outcome, _retry_after(exc))
                runtime_metrics.record(runtime_metrics.Metric.GEMINI_FAILED, time.monotonic() - started)
                print(f"[Gemini] generation attempt failed ({outcome})")
                if outcome == "authentication":
                    break
            except BaseException:
                _record(route, "cancelled")
                raise
            else:
                _record(route, "healthy")
                _record_usage(reply, contents)
                runtime_metrics.record(runtime_metrics.Metric.GEMINI_OK, time.monotonic() - started)
                if cache and digest and cache_ttl > 0:
                    with _cache_lock:
                        _response_cache[digest] = (time.monotonic() + float(cache_ttl), reply)
                        _response_cache.move_to_end(digest)
                        while len(_response_cache) > _CACHE_CAPACITY:
                            _response_cache.popitem(last=False)
                final_reply = reply
                return reply
    finally:
        if owner_flight and digest and flight_event is not None and flight_box is not None:
            if final_reply is not None:
                flight_box.append(final_reply)
            with _inflight_lock:
                _inflight.pop(digest, None)
            flight_event.set()
        close = getattr(cl, "close", None)
        if callable(close):
            try:
                close()
            except Exception:
                pass
    return None


def stream(contents, tier: str = FAST, config=None,
           timeout_ms: int = DEFAULT_TIMEOUT_MS, key: str = "", *, text_only: bool = False):
    """Yield incremental response text chunks across the Gemini REST ladder."""
    configured_key = api_key()
    resolved_key = key or configured_key
    if not resolved_key or not _within_token_budget():
        return
    contents = fit_contents_to_budget(contents)
    models = _rungs(tier, config, text_only or True)
    credential_id = hashlib.sha256(resolved_key.encode()).digest()
    cl = None
    try:
        for model in models:
            if model == LIVE:
                continue
            endpoint = "grounded" if tier == SEARCH else "text"
            model_id = model.removeprefix("models/")
            route = (credential_id, endpoint, model_id)
            if not _admit(route):
                runtime_metrics.record(runtime_metrics.Metric.GEMINI_SKIPPED)
                continue
            started = time.monotonic()
            try:
                if cl is None:
                    cl = client(timeout_ms=timeout_ms, key=resolved_key)
                gen_stream = getattr(cl.models, "generate_content_stream", None)
                kwargs = {"model": model, "contents": contents}
                if config is not None:
                    kwargs["config"] = config
                if callable(gen_stream):
                    emitted = []
                    for chunk in gen_stream(**kwargs):
                        piece = getattr(chunk, "text", None) or ""
                        if piece:
                            emitted.append(piece)
                            yield piece
                    _record(route, "healthy")
                    _record_usage(_Reply("".join(emitted)), contents)
                    runtime_metrics.record(runtime_metrics.Metric.GEMINI_OK, time.monotonic() - started)
                    return
                reply = cl.models.generate_content(**kwargs)
                chunk_text = (getattr(reply, "text", None) or "").strip()
                if chunk_text:
                    _record(route, "healthy")
                    _record_usage(reply, contents)
                    runtime_metrics.record(runtime_metrics.Metric.GEMINI_OK, time.monotonic() - started)
                    yield chunk_text
                    return
                raise RuntimeError("stream returned empty content")
            except Exception as exc:
                outcome = _failure(exc)
                _record(route, outcome, _retry_after(exc))
                runtime_metrics.record(runtime_metrics.Metric.GEMINI_FAILED, time.monotonic() - started)
                if outcome == "authentication":
                    break
    finally:
        close = getattr(cl, "close", None)
        if callable(close):
            try:
                close()
            except Exception:
                pass


def text(contents, tier: str = FAST, config=None,
         timeout_ms: int = DEFAULT_TIMEOUT_MS, key: str = "", default: str = "", *, text_only=False) -> str:
    """`call`, reduced to the reply text. `default` when nothing answered."""
    resp = call(contents, tier=tier, config=config,
                timeout_ms=timeout_ms, key=key, text_only=text_only)
    if resp is None:
        return default
    return (getattr(resp, "text", None) or "").strip() or default


def as_json(contents, tier: str = FAST, config=None,
            timeout_ms: int = DEFAULT_TIMEOUT_MS, key: str = "", default=None):
    """`text`, parsed as JSON, tolerating the fences and prose a model wraps it
    in. `default` when nothing answered or the answer would not parse."""
    raw = text(contents, tier=tier, config=config, timeout_ms=timeout_ms, key=key)
    if not raw:
        return default
    if "{" in raw and "}" in raw:
        raw = raw[raw.find("{"): raw.rfind("}") + 1]
    elif "[" in raw and "]" in raw:
        raw = raw[raw.find("["): raw.rfind("]") + 1]
    try:
        return json.loads(raw)
    except (ValueError, TypeError):
        print("[Gemini] reply was not JSON")
        return default
