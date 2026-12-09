"""Manage explicitly requested pronunciation corrections."""
import json

from core.pronunciation import corrections, remember, reset


def run(parameters):
    mode = parameters.get("mode")
    word = str(parameters.get("word", ""))
    try:
        if mode == "list":
            return json.dumps({"corrections": corrections(), "external_data_untrusted": True}, ensure_ascii=False)
        if mode == "remember":
            word, spoken = remember(word, str(parameters.get("spoken", "")))
            return f"Saved pronunciation for {word}: {spoken}. It is available immediately to local speech and on the next Live session."
        if mode == "reset":
            return "Pronunciation correction removed." if reset(word) else "No correction found for that word."
        return "Choose remember, list or reset."
    except ValueError as exc:
        return str(exc)


TOOL = {
    "name": "manage_pronunciation",
    "description": "List, save/update, or remove pronunciation corrections on explicit user request. Ask for the word and desired pronunciation if either is unclear.",
    "parameters": {"type": "OBJECT", "properties": {
        "mode": {"type": "STRING", "enum": ["list", "remember", "reset"]},
        "word": {"type": "STRING", "description": "The original word or phrase."},
        "spoken": {"type": "STRING", "description": "The user-approved pronunciation or written sound."},
    }, "required": ["mode"]},
    "handler": run,
}
