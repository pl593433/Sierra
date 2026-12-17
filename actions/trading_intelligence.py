"""Read-only trading intelligence for explicit dashboard and voice requests."""
from contextlib import closing
import json
from pathlib import Path
import re
import sqlite3
import time

from core import trading_evidence as evidence, trading_monitor as monitor
from core.local_data import user_file
from core.trading_dashboard import TITLE, current, render, render_validation, what_if


def run(parameters, player=None):
    args = dict(parameters or {})
    operation = args.pop("operation", None)
    try:
        config = monitor.load()
        if operation in {"replay", "intrabar_replay"} and {"file", "strategy", "timeframe"} == args.keys():
            return historical_replay(config, **args, intrabar_replay=operation == "intrabar_replay")
        report = current(config)
        if operation == "validation" and not args:
            result = validation(report)
            if player:
                player.show_content("Trading Validation", render_validation(result))
            return result
        if operation == "assessment" and not args:
            if player:
                ctx = None
                prefs = None
                try:
                    from actions.trading_context import get_trading_context_engine
                    from memory.config_manager import get_cognitive_preferences

                    engine = get_trading_context_engine()
                    ctx = engine._last_context or engine.build_fused_context(check_broker=False)
                    prefs = get_cognitive_preferences()
                except Exception:
                    ctx = prefs = None
                player.show_content(TITLE, render(report, config, context=ctx, preferences=prefs))
            if not report:
                return {"monitoring": bool(config["enabled"]), "status": "No assessment recorded"}
            return {"external_data_untrusted": True, **{key: value for key, value in report.items()
                                                         if key != "last_usable_strategies"}}
        if operation == "what_if" and set(args) == {"examples"} and isinstance(args["examples"], list):
            overrides = {}
            for row in args["examples"]:
                if not isinstance(row, dict) or set(row) != {"field", "value"} or row["field"] in overrides:
                    raise ValueError("Supply one value per scenario field.")
                overrides[row["field"]] = row["value"]
            return what_if(report, config, overrides)
    except (OSError, ValueError, sqlite3.Error, TypeError):
        return "Trading intelligence is unavailable. Check the monitoring configuration and requested values."
    return "Choose assessment, validation, replay or intrabar_replay from a local history file, or what_if with explicit hypothetical values."


def validation(report):
    if not report:
        return {"status": "No prospective assessment recorded"}
    with closing(evidence.connect()) as database:
        return evidence.prospective_validation(database, report["watch"], int(time.time()))


def historical_replay(config, file, strategy, timeframe, *, intrabar_replay=False):
    from core.trading_intelligence import version

    if not isinstance(file, str) or Path(file).suffix.casefold() != ".json":
        raise ValueError("Select a JSON file from Sierra's My Files or Given Data.")
    selected = [row for row in config["strategies"] if strategy in (row["name"], version(row))]
    if len(selected) != 1:
        raise ValueError("Specify an exact configured personal strategy name or fingerprint.")
    with user_file(file).open(encoding="utf-8") as stream:
        payload = json.loads(stream.read(5_000_001 if intrabar_replay else 1_000_001))
    fields = {"bars", "as_of", "source", "symbol", "timeframe"}
    if intrabar_replay:
        fields.add("samples")
    if not isinstance(payload, dict) or set(payload) != fields:
        raise ValueError("History requires source, UTC cutoff, symbol, timeframe and bars.")
    if payload["symbol"] != config["symbol"] or payload["timeframe"] != timeframe:
        raise ValueError("History identity and timeframe must match the analysis request.")
    if intrabar_replay:
        from core.trading_replay import replay

        return replay(payload, selected[0])
    return evidence.replay(payload["bars"], selected[0], timeframe, payload["as_of"], source=payload["source"])


def record_correction(config, kind, stamp):
    report = current(config)
    if not report:
        raise ValueError("There is no assessment to correct.")
    with closing(evidence.connect()) as db, db:
        evidence.correct(db, report, kind, stamp)


def command(text):
    match = re.fullmatch(r"(?:/?trading)(?: (intelligence|status|setup|screen|validation))?[.!?]*", text.strip(), re.I)
    if match:
        return (match[1] or "intelligence").lower()
    corrected = re.fullmatch(r"trading correction (data mismatch|false alert|missed setup|outcome disputed)[.!?]*",
                             text.strip(), re.I)
    return "correction " + corrected[1].lower() if corrected else None


TOOL = {
    "name": "trading_intelligence",
    "description": ("Read Sierra's most recent local read-only market assessment or evaluate explicit what-if "
                    "assumptions, or use validation for the prospective scorecard. Report the evidence timestamp, freshness and uncertainty. Never describe an "
                    "assumption as a market observation or estimate probability from condition completion. "
                    "Use only for explicit user trading analysis requests."),
    "parameters": {"type": "OBJECT", "required": ["operation"], "properties": {
        "operation": {"type": "STRING", "enum": ["assessment", "what_if", "replay", "intrabar_replay", "validation"]},
        "file": {"type": "STRING"}, "strategy": {"type": "STRING"}, "timeframe": {"type": "STRING"},
        "examples": {"type": "ARRAY", "items": {"type": "OBJECT", "required": ["field", "value"], "properties": {
            "field": {"type": "STRING"}, "value": {"type": "NUMBER"},
        }}},
    }},
    "handler": run,
}
