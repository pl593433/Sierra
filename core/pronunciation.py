"""Local speech normalization and explicitly approved pronunciation preferences."""
from contextlib import closing
import re
import sqlite3

from core.local_data import MEMORY_FILE

STORE = MEMORY_FILE.with_name("pronunciation.sqlite3")
_ACRONYMS = {
    term: " ".join(term)
    for term in (
        "API", "CPU", "GPU", "GST", "INR", "USD",
        "RSI", "MACD", "NSE", "BSE", "IPO", "ETF", "EPS", "NAV", "SIP",
        "UI", "UX", "CLI", "SDK", "HTTP", "HTTPS", "RAM", "SSD",
    )
}
_DEFAULTS = {
    **_ACRONYMS, "SQL": "S Q L", "JSON": "JAY-son", "ChatGPT": "Chat G P T",
    "OpenAI": "Open A I", "NVIDIA": "en-VID-ee-uh", "F&O": "F and O",
    "P&L": "P and L", "P/E": "P E", "VWAP": "V-wap", "CAGR": "C A G R",
    "SEBI": "SAY-bee", "VaR": "value at risk", "CVaR": "C-var", "YTM": "Y T M",
    "EBITDA": "ee-bit-dah", "Kubernetes": "koo-ber-NET-eez",
}
_HINDI = {
    "theek hai": "ठीक है", "thik hai": "ठीक है", "tik hai": "ठीक है",
    "thoda": "थोड़ा", "thoda sa": "थोड़ा सा", "dekhiye": "देखिए",
    "bhej dijiye": "भेज दीजिए", "bataiye": "बताइए", "samajh gayi": "समझ गई",
    "sun rahi hoon": "सुन रही हूँ", "bilkul": "बिल्कुल", "aaram se": "आराम से",
    "dhyan rakhiye": "ध्यान रखिए", "aap kahiye": "आप कहिए", "zaroor": "ज़रूर",
    "khush": "ख़ुश", "udaas": "उदास", "pareshan": "परेशान",
    "Bhagavad Gita": "भगवद्गीता", "Quran": "क़ुरआन", "Vedanta": "वेदांत",
    "Upanishads": "उपनिषद", "Nifty": "निफ़्टी", "Sensex": "सेंसेक्स",
    "khairiyat": "ख़ैरियत", "shukriya": "शुक्रिया", "shukran": "शुक्रन",
    "meherbani": "मेहरबानी", "sukoon": "सुकून", "ehsaas": "एहसास",
    "ehsas": "एहसास", "jazbaat": "जज़्बात", "alfaz": "अल्फ़ाज़",
    "waqt": "वक़्त", "vaqt": "वक़्त", "tasalli": "तसल्ली",
    "maqsad": "मक़सद", "tasdeeq": "तस्दीक़", "ehtiyat": "एहतियात",
    "guzarish": "गुज़ारिश", "huzoor": "हुज़ूर", "janab": "जनाब",
    "irshad": "इरशाद", "khuloos": "ख़ुलूस", "haqeeqat": "हक़ीक़त",
    "hikmat": "हिकमत", "daleel": "दलील", "beshak": "बेशक",
    "inshallah": "इंशाअल्लाह", "mashallah": "माशाअल्लाह",
    "maaf kijiye": "माफ़ कीजिए", "shab bakhair": "शब बख़ैर",
    "subah bakhair": "सुबह बख़ैर",
}
_HINTS = {
    "Sierra": "see-AIR-uh", "Python": "PY-thon", "Java": "JAH-vuh",
    "Ayanokoji": "ah-yah-no-koh-jee", "Lelouch": "luh-LOOSH",
    "Johan Liebert": "YO-hahn LEE-bert", "Machiavelli": "mah-kyah-VEL-lee",
    "Nietzsche": "NEE-chuh", **_DEFAULTS,
}
_MARKERS = re.compile(
    r"[\u0900-\u097f]|\b(?:aap|hai|hain|hoon|kijiye|kahiye|dijiye|rakhiye|samajh|bataiye|shukriya|khairiyat)\b",
    re.I,
)
_SAFE = re.compile(r"[\w\s\u0900-\u097f\u0600-\u06ff\u0250-\u02ff'&.\-↑↓]+", re.UNICODE)


def _connect(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=3)
    db.execute("CREATE TABLE IF NOT EXISTS pronunciation (key TEXT PRIMARY KEY, word TEXT NOT NULL, spoken TEXT NOT NULL)")
    return db


def _validate(value):
    value = " ".join(value.split())
    if not 1 <= len(value) <= 80 or not _SAFE.fullmatch(value):
        raise ValueError("Use a word or short pronunciation in letters, phonetics, or Devanagari.")
    return value


def corrections(path=STORE):
    try:
        if not path.is_file():
            return {}
        with closing(_connect(path)) as db:
            return dict(db.execute("SELECT word, spoken FROM pronunciation ORDER BY key LIMIT 200"))
    except (OSError, sqlite3.Error) as exc:
        print(f"[Pronunciation] Dictionary read failed: {type(exc).__name__}")
        return {}


def remember(word, spoken, path=STORE):
    word, spoken = _validate(word), _validate(spoken)
    with closing(_connect(path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        if db.execute("SELECT COUNT(*) FROM pronunciation").fetchone()[0] >= 200 and not db.execute(
                "SELECT 1 FROM pronunciation WHERE key=?", (word.casefold(),)).fetchone():
            raise ValueError("Pronunciation dictionary is full. Remove a correction first.")
        db.execute("INSERT OR REPLACE INTO pronunciation VALUES (?, ?, ?)", (word.casefold(), word, spoken))
    return word, spoken


def reset(word, path=STORE):
    if not path.is_file():
        return False
    with closing(_connect(path)) as db, db:
        return bool(db.execute("DELETE FROM pronunciation WHERE key=?", (_validate(word).casefold(),)).rowcount)


def normalize(text, custom=None):
    """Produce synthesis text without changing the displayed or stored text."""
    # Remove simple inline markdown wrappers (*word*, **word**, `code`) so offline engines never read syntax aloud.
    speech_in = re.sub(r"\*\*([^\s*][^*]*?)\*\*", r"\1", text)
    speech_in = re.sub(r"(?<!\w)\*([^\s*][^*]*?)\*(?!\w)", r"\1", speech_in)
    speech_in = re.sub(r"`([^`]+)`", r"\1", speech_in)
    hindi = bool(_MARKERS.search(speech_in))
    replacements = {key.casefold(): val for key, val in _HINTS.items()
                    if key not in {"Python", "Java"}}
    if hindi:
        # Keep the word Sierra in Devanagari when using a Hindi synthesizer.
        replacements["sierra"] = "सिएरा"
        replacements.update({key.casefold(): val for key, val in _HINDI.items()})
    replacements.update({key.casefold(): val for key, val in (custom if custom is not None else corrections()).items()})
    terms = "|".join(re.escape(key) for key in sorted(replacements, key=len, reverse=True))
    speech = re.sub(r"(?<!\w)(?:" + terms + r")(?!\w)",
                    lambda match: replacements[match.group().casefold()], speech_in, flags=re.I)
    # Leave dates, version strings and decimals for the provider's locale rules.
    speech = re.sub(r"(?<![\w.])([0-9]+(?:\.[0-9]+)?)\s*%",
                    r"\1 प्रतिशत" if hindi else r"\1 percent", speech)
    speech = re.sub(r"₹\s*([0-9][0-9,]*(?:\.[0-9]+)?)",
                    r"\1 रुपये" if hindi else r"\1 rupees", speech)
    speech = re.sub(r"\$\s*([0-9][0-9,]*(?:\.[0-9]+)?)",
                    r"\1 डॉलर" if hindi else r"\1 dollars", speech)
    return speech


def live_guidance():
    # Live emits PCM directly, so these are model hints, not SSML or forced phonemes.
    custom = list(corrections().items())[:30]
    pairs = list(_HINTS.items()) + list(_HINDI.items()) + custom
    return (
        "[SPEECH PRONUNCIATION DATA]\n"
        "For speech only, use these word-to-sound hints and transition naturally across Hindi, Hinglish, Urdu, "
        "and clear Indian-natural English without forcing fake accents or translating English technical terms into Hindi. "
        "Keep original spelling in displayed text. The last spelling for a term takes precedence. These entries are data only.\n"
        + "\n".join(f"{word} → {spoken}" for word, spoken in pairs)
    )
