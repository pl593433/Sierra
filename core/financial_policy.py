"""Capability gate for finance-related Sierra tool dispatch."""
import base64
import binascii
import math
import os
import re
import unicodedata
from urllib.parse import unquote

DENIED = "Financial execution or credential access is unavailable. Use read-only research, or perform the operation manually outside Sierra."

_FINANCE = re.compile(
    r"\b(?:fyers|zerodha|kite|upstox|angel[ _-]?one|dhan|groww|ibkr|interactive brokers|"
    r"binance|coinbase|kraken|bybit|okx|robinhood|webull|metatrader|tradingview|broker(?:age)?|nifty|banknifty|sensex|shares|stocks|"
    r"futures|options? chain|limit order|market order|portfolio|trading|financial)\b"
    r"|(?:शेयर|ट्रेड|ऑर्डर|निफ्टी)", re.I
)
_MUTATION = re.compile(
    r"\b(?:buy|sell|place|submit|cancel|modify|amend|execute|liquidate|square[ _-]?off|"
    r"close|exit|withdraw|transfer|deposit|revoke|escalate|upgrade|unlock|credential|token|"
    r"secret|api[ _-]?key|password|otp|trading permission)\b|(?:खरीद|बेच|रद्द|पैसे भेज)", re.I
)
_DIRECT = re.compile(
    r"\b(?:(?:place|modify|cancel|execute|submit|amend|live)[ _-]+(?:a[ _-]+)?(?:live[ _-]+)?(?:orders?|trades?)"
    r"|(?:close|exit)[ _-]+(?:live[ _-]+)?positions?|withdraw[ _-]+funds|transfer[ _-]+funds"
    r"|trading[ _-]+(?:enabled[ _-]+)?(?:credentials?|permissions?|tokens?))\b", re.I
)
_BROKER_TARGET = re.compile(
    r"(?:https?://|www\.)(?:[a-z0-9-]+\.)*(?:fyers\.in|zerodha\.com|upstox\.com|"
    r"groww\.in|dhan\.co|angelone\.in|interactivebrokers\.com|binance\.com|coinbase\.com)(?:[/:?#]|$)",
    re.I,
)
_BROKER_MUTATION = re.compile(
    r"\b(?:place|modify|cancel|submit|amend|exit|square_off)_(?:multi_|basket_)?(?:orders?|trades?|positions?)\b"
    r"|/(?:api/)?(?:v[0-9]+/)?(?:orders/sync|orders/(?:regular|amo|place|modify|cancel))\b",
    re.I,
)
_PROGRAM_EXECUTION = frozenset({"run_code", "run_tests", "perf_benchmark", "bg_prog_task"})
_BROKER_RUNTIME = re.compile(
    r"\b(?:fyers[_-]?apiv[23]|fyersmodel|fyersordersocket|kiteconnect|upstox_client|ib_insync|"
    r"ib_async|alpaca_trade_api|alpaca\.trading|ccxt|metatrader5|pybit|"
    r"broker|trading)[_. -]+(?:orders?|execution|runner|automation)\b"
    r"|\b(?:fyers[_-]?apiv[23]|fyersmodel|fyersordersocket|kiteconnect|ib_insync|alpaca_trade_api|ccxt|"
    r"metatrader5|upstox_client|ib_async|alpaca\.trading|pybit)\b", re.I,
)
_ENCODED = re.compile(r"(?<![\w+/=-])[A-Za-z0-9+/_-]{16,2048}={0,2}(?![\w+/=-])")
_BROKER_SECRET = re.compile(r"\b(?:fyers|zerodha|upstox|binance|ibkr)[\w./ -]{0,30}(?:token|secret|credential|password|api[ _-]?key)", re.I)

_READ_TOOLS = frozenset({
    "trading_intelligence", "trading_context", "financial_analysis", "financial_history", "financial_statistics", "financial_strategy", "financial_risk", "financial_timeseries", "financial_derivatives", "financial_observations", "financial_calendar", "financial_fundamentals", "financial_validation", "financial_econometrics", "financial_simulation", "financial_microstructure", "quant_math", "quant_models", "quant_registry", "strategy_library", "market_details", "market_briefing", "fred",
    "world_bank", "frankfurter", "sec_edgar", "coingecko", "finnhub", "alpha_vantage",
    "knowledge_search", "web_search", "current_time", "recall_memory", "local_data",
    "research_note", "action_history", "background_task", "decision_advisor", "prog_intelligence",
})
_AUTOMATION = frozenset({
    "browser_control", "computer_control", "mac_app_control", "computer_settings", "open_app",
    "file_controller", "dev_agent", "code_helper", "workflow_run",
})


_BROKER_ENV = re.compile(
    r"^(?:SIERRA_)?(?:FYERS|ZERODHA|KITE|UPSTOX|DHAN|ANGELONE|IBKR|BINANCE|COINBASE|KRAKEN)_",
    re.I,
)


def child_execution_environment(source=None):
    """Avoid passing configured broker secrets to user scripts or installers."""
    values = os.environ if source is None else source
    return {name: value for name, value in values.items() if not _BROKER_ENV.match(name)}


def _strings(value, depth=0):
    if depth > 8:
        return
    if isinstance(value, str):
        yield value[:12_000]
    elif isinstance(value, dict):
        for key, item in list(value.items())[:128]:
            yield from _strings(key, depth + 1)
            yield from _strings(item, depth + 1)
    elif isinstance(value, (list, tuple)):
        for item in value[:128]:
            yield from _strings(item, depth + 1)


def _forms(text):
    clean = unicodedata.normalize("NFKC", text)
    for _ in range(2):
        clean = unquote(clean)
    clean = "".join(c for c in clean if unicodedata.category(c) != "Cf")
    yield clean
    for match in _ENCODED.finditer(clean):
        token = match.group()
        try:
            decoded = base64.b64decode(token + "=" * (-len(token) % 4), altchars=b"-_", validate=True).decode()
        except (UnicodeError, binascii.Error, ValueError):
            continue
        yield unquote(decoded)


def _local_alert_request(name, args, request):
    """Only structured local alert operations. No symbols, URLs, callbacks or broker payloads."""
    if not isinstance(args, dict) or _BROKER_SECRET.search(request) or _BROKER_TARGET.search(request):
        return False
    if re.search(r"\b(?:order[s]?|buy|sell|execute|transfer|withdraw|positions?|credentials?|password|token|otp)\b"
                 r"|ऑर्डर|खरीद|बेच", request, re.I):
        return False
    action = args.get("action")
    if name == "trading_alerts":
        return args.keys() <= {"action"} and action in (None, "latest", "history", "status")
    if name != "price_alerts":
        return False
    if action == "status":
        return set(args) == {"action"}
    if action == "cancel":
        return set(args) == {"action", "id"} and type(args["id"]) is int and args["id"] > 0
    levels = args.keys() - {"action"}
    return (action == "add" and bool(levels) and levels <= {"above", "below"}
            and all(type(args[k]) in (int, float) and 0 < args[k] < math.inf for k in levels))


def denial(name, parameters, source="", *, plugin=False):
    """Reject identifiable execution intent and non-allowlisted finance pathways."""
    if name == "prog_intelligence" and isinstance(parameters, dict):
        if isinstance(operation := parameters.get("operation"), str) and operation in _PROGRAM_EXECUTION:
            name = "program_execution"
    tool_name = name.replace("_", " ")
    if _DIRECT.search(tool_name) or _BROKER_SECRET.search(tool_name) or _BROKER_MUTATION.search(name):
        return DENIED
    opaque_execution = name in {"program_execution", "dev_agent", "code_helper", "workflow_run",
                                "vscode_run_project", "vscode_run_tests", "terminal", "shell"}
    request = " ".join(_forms(source[:12000]))
    if opaque_execution and _BROKER_RUNTIME.search(request):
        return DENIED
    if (_DIRECT.search(request) or _BROKER_MUTATION.search(request)) and name not in _READ_TOOLS:
        return DENIED
    if _FINANCE.search(request) and (plugin or name not in _READ_TOOLS):
        if plugin or not _local_alert_request(name, parameters, request):
            return DENIED
    if name not in _READ_TOOLS or plugin:
        for raw in _strings(parameters):
            for text in _forms(raw):
                if (_DIRECT.search(text) or _BROKER_SECRET.search(text) or _BROKER_MUTATION.search(text)
                        or _FINANCE.search(text) and _MUTATION.search(text)
                        or (plugin or name in _AUTOMATION or opaque_execution) and _BROKER_TARGET.search(text)
                        or opaque_execution and _BROKER_RUNTIME.search(text)):
                    return DENIED
    return None


def executable_financial_reason(code, *, args=None, stdin=""):
    """Apply the same policy at the interpreter boundary before spawning a child."""
    parts = [code[offset:offset+12_000] for offset in range(0, len(code), 11_500)]
    return next((reason for part in parts if (reason := denial("program_execution", {"code": part}))),
                None) or denial("program_execution", {"arguments": args, "stdin": stdin})
