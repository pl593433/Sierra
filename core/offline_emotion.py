"""Local text emotion recognition from GoEmotions, with no network or model download."""

import csv
import json
import math
import re
from collections import Counter, defaultdict
from functools import lru_cache
from pathlib import Path

from core.local_data import GIVEN_DATA


KNOWLEDGE_DIR = GIVEN_DATA / "Emotional & Social"
_WORDS = re.compile(r"[a-z]+(?:'[a-z]+)?")
_DISCLOSURE = re.compile(
    r"^(?:i\s+(?:am|feel|felt|was|have been|lost|miss|love|hate|worry|can't|cannot)\b|"
    r"i'm\b|(?:mujhe|main|mujhko|aaj)\b|"
    r"(?:मुझे|मैं|मुझको|आज)(?:\s|$))", re.IGNORECASE,
)
_PERSONAL_LOSS = re.compile(r"^(?:my|mera|meri|mere|मेरा|मेरी|मेरे)\s", re.IGNORECASE)
_NEGATION = re.compile(r"\b(?:not|never|no|isn't|don't|nahi|nahin)\b|नहीं|मत")
_FEELING = re.compile(
    r"^(?:i (?:feel|felt|am feeling)\b|i'm feeling\b|(?:mujhe|mujhko)\b|"
    r"(?:मुझे|मुझको)(?:\s|$)|(?:main|मैं)\s+.{1,45}?\bfeel\b)", re.IGNORECASE,
)
# These are explicit vocabulary cues, independent of the English training split.
_CUES = {
    "joy": ("happy", "joyful", "khush", "खुश", "खुशी", "हैप्पी"),
    "excitement": ("excited", "thrilled", "utsahit", "उत्साहित", "एक्साइटेड"),
    "nervousness": ("nervous", "anxious", "ghabrahat", "घबराहट", "बेचैनी", "नर्वस"),
    "sadness": ("sad", "heartbroken", "feel down", "feeling down", "down feel", "udaas", "udas", "उदास", "दुखी", "डाउन फील"),
    "anger": ("angry", "furious", "gussa", "गुस्सा", "ग़ुस्सा"),
    "fear": ("scared", "afraid", "dar", "darr", "डर"),
    "relief": ("relieved", "relief", "rahat", "राहत"),
    "grief": ("passed away", "passed on", "nidhan", "निधन", "गुज़र गए", "गुजर गए"),
    "gratitude": ("grateful", "thankful", "shukraguzaar", "आभारी"),
    "confusion": ("confused", "uljhan", "उलझन"),
}
_POSITIVE = {"joy", "excitement", "gratitude", "relief", "pride", "optimism", "admiration", "love"}
_DIFFICULT = {"sadness", "grief", "fear", "nervousness", "anger", "annoyance", "disappointment",
              "embarrassment", "remorse", "disgust", "confusion"}


def _features(text: str) -> set[str]:
    words = _WORDS.findall(text)
    return set(words) | {f"{first} {second}" for first, second in zip(words, words[1:])}


def _explicit_labels(text: str) -> tuple[str, ...]:
    if _NEGATION.search(text):
        return ()
    return tuple(label for label, phrases in _CUES.items() if any(
        re.search(rf"(?<!\w){re.escape(phrase)}(?=\W|$)", text) for phrase in phrases
    ))


@lru_cache(maxsize=2)
def _train(root: Path) -> dict[str, dict[str, float]]:
    """Fit smoothed one-vs-rest feature weights in memory from the local TSV."""
    labels = (root / "emotions.txt").read_text(encoding="utf-8").splitlines()
    if len(labels) != 28 or len(set(labels)) != 28 or labels[-1] != "neutral":
        raise ValueError("Invalid GoEmotions label file.")
    totals = Counter()
    counts = defaultdict(Counter)
    label_totals = Counter()
    valid_ids = set(range(len(labels)))
    rows = 0
    with (root / "train.tsv").open(encoding="utf-8", newline="") as file:
        for text, label_ids, _identifier in csv.reader(file, delimiter="\t", quoting=csv.QUOTE_NONE):
            features = _features(text.casefold())
            ids = set(map(int, label_ids.split(",")))
            if not ids <= valid_ids:
                raise ValueError("Invalid GoEmotions training label.")
            totals.update(features)
            label_totals.update(ids)
            for feature in features:
                counts[feature].update(ids)
            rows += 1
    weights = {}
    for feature, frequency in totals.items():
        if frequency < 8:
            continue
        scores = {}
        for index, count in counts[feature].items():
            if count < 4:
                continue
            positive = (count + 1) / (label_totals[index] + 2)
            negative = (frequency - count + 1) / (rows - label_totals[index] + 2)
            weight = math.log(positive / negative)
            if weight >= 0.9:
                scores[labels[index]] = weight
        if scores:
            weights[feature] = scores
    return weights


def recognize(text: str) -> tuple[str, ...]:
    """Return supported labels, or an empty tuple when evidence is weak."""
    text = text.casefold().replace("’", "'")
    if _NEGATION.search(text):
        return ()
    cues = _explicit_labels(text)
    if cues:
        return cues
    if len(_WORDS.findall(text)) < 4:
        return ()
    try:
        weights = _train(KNOWLEDGE_DIR / "GoEmotions")
    except (OSError, ValueError, csv.Error):
        return ()
    candidates = defaultdict(list)
    for feature in _features(text):
        for label, weight in weights.get(feature, {}).items():
            candidates[label].append(weight)
    scored = {}
    for label, values in candidates.items():
        values.sort(reverse=True)
        if len(values) >= 2 and values[0] >= 1.4:
            scored[label] = values[0] + 0.45 * values[1]
    if not scored:
        return ()
    best = max(scored.values())
    return tuple(sorted(label for label, score in scored.items()
                        if score >= max(2.45, best - 0.35)))


@lru_cache(maxsize=1)
def _dialogue_replies() -> dict[str, str]:
    path = KNOWLEDGE_DIR / "EmpatheticDialogues" / "replies.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return {key: value["reply"] for key, value in data["examples"].items()}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return {}


def supportive_reply(text: str, *, follow_up: bool = True) -> str | None:
    """Handle personal disclosures with cautious, bounded responses."""
    labels = set(_explicit_labels(text.casefold()))
    if not _DISCLOSURE.match(text) and not ("grief" in labels and _PERSONAL_LOSS.match(text)):
        return None
    if not labels and _FEELING.match(text):
        labels.update(recognize(text))
    hindi = re.search(r"[\u0900-\u097f]|\b(?:mujhe|mujhko|lag|bahut|aaj|hai|hoon|mere|meri|mera)\b", text, re.IGNORECASE)
    positive, difficult = labels & _POSITIVE, labels & _DIFFICULT
    if positive and difficult:
        opening = "Ek hi baat par alag-alag feelings ho sakti hain." if hindi else "Two feelings can come up at once."
    elif difficult:
        opening = ("Yeh mushkil lag raha hai." if hindi
                   else _dialogue_replies().get("difficult", "That sounds difficult."))
    elif positive:
        opening = ("Yeh sunkar achha laga." if hindi
                   else _dialogue_replies().get("positive", "I'm glad to hear that."))
    elif _FEELING.match(text) or labels - {"neutral"}:
        opening = "Main sun rahi hoon." if hindi else "I'm listening."
    else:
        return None
    if not follow_up:
        return opening
    question = "Agar aap chahein toh aur bata sakte hain." if hindi else "Would you like to tell me more?"
    return f"{opening} {question}"
