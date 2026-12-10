"""Share one pending action between Sierra's spoken and HUD confirmations.

The application resolves the stored callback from a direct user response.
Tool arguments cannot authorize it.
"""

from __future__ import annotations

import re
import threading
import time
from dataclasses import dataclass
from typing import Callable, Optional

# A pending confirmation is abandoned after this long. Chosen to outlast a
# normal "hang on, let me look at the screen" pause without leaving a live
# shutdown button sitting on the HUD for the rest of the day.
TIMEOUT_SECONDS = 90.0


@dataclass
class _Pending:
    key:     str
    title:   str
    detail:  str
    run:     Callable[[], str]
    at:      float
    voice_ready: bool = False
    intent: str | None = None


_pending: Optional[_Pending] = None
_lock = threading.RLock()
_waiting: list[_Pending] = []
_parked: list[_Pending] = []

# Set once at startup by main.py. Signature: (title, detail) -> None for show,
# and () -> None for hide. Both are marshalled onto the Qt thread by the UI.
_show_cb: Optional[Callable[[str, str], None]] = None
_hide_cb: Optional[Callable[[], None]] = None
_log_cb:  Optional[Callable[[str], None]] = None


def bind(show, hide, log=None) -> None:
    """Wire this module to the HUD. Called once from main.py at startup."""
    global _show_cb, _hide_cb, _log_cb
    _show_cb, _hide_cb, _log_cb = show, hide, log


def _log(msg: str) -> None:
    if _log_cb:
        try:
            _log_cb(msg)
        except Exception:
            pass


def request(key: str, title: str, detail: str, run: Callable[[], str], *, queue=False, intent=None) -> str:
    """Park an irreversible action behind the on-screen gate.

    Returns the sentence the tool should hand back to the model — phrased as an
    instruction so the assistant asks the user out loud in their own language,
    rather than reading an English string verbatim."""
    global _pending

    if _show_cb is None:
        # No interface bound (headless, or a very early call). Refuse rather
        # than silently performing something irreversible.
        return (f"I cannot confirm '{title}' right now because the interface is "
                f"not available, so I have not done it.")

    item = _Pending(key=key, title=title, detail=detail, run=run, at=time.monotonic(), intent=intent)
    with _lock:
        existing = ([_pending] if _pending else []) + _waiting + _parked
        if intent and any(item.intent == intent and time.monotonic() - item.at <= TIMEOUT_SECONDS
                          for item in existing):
            return "An identical confirmation is already pending."
        if _pending is not None:
            if queue and len(_waiting) + len(_parked) < 6:
                _waiting.append(item)
                return f"Confirmation queued for {title}. Sierra will show it after the active request."
            return "Another action already awaits confirmation. Answer that prompt first."
        try:
            _present(item)
        except Exception:
            return "Could not show the confirmation. Nothing was done."

    _log(f"SYS: Awaiting confirmation — {title}")
    return (
        f"[CONFIRMATION_PENDING] Ask one short question: may I proceed with '{title}'? "
        f"In Hindi or Hinglish, use 'Kya main karun?' if the action is already clear. "
        f"Stop speaking after the question. Do not tell the user how to answer. "
        f"The app handles the reply and runs the action."
    )


def _present(item):
    global _pending
    item.at = time.monotonic()
    item.voice_ready = False
    _pending = item
    try:
        _show_cb(item.title, item.detail)
    except Exception:
        _pending = None
        raise


def _promote():
    while _waiting and _pending is None:
        item = _waiting.pop(0)
        if time.monotonic() - item.at <= TIMEOUT_SECONDS:
            try:
                _present(item)
            except Exception:
                _log("SYS: Could not open a queued confirmation.")


def postpone(ticket):
    global _pending
    with _lock:
        if (ticket is None or _pending is None or _pending.at != ticket
                or not _pending.key.startswith("whatsapp-") or len(_parked) >= 6
                or time.monotonic() - _pending.at > TIMEOUT_SECONDS):
            return False
        _parked.append(_pending)
        _pending = None
        if _hide_cb:
            _hide_cb()
        _promote()
        return True


def whatsapp_pending(resume=False, *, cancel=False):
    global _pending
    with _lock:
        if cancel:
            _waiting[:] = [item for item in _waiting if not item.key.startswith("whatsapp-")]
            _parked[:] = [item for item in _parked if not item.key.startswith("whatsapp-")]
            if _pending and _pending.key.startswith("whatsapp-"):
                resolve(False, ticket=_pending.at)
            return "WhatsApp pending confirmations cancelled."
        _parked[:] = [item for item in _parked if time.monotonic() - item.at <= TIMEOUT_SECONDS]
        if resume:
            if _pending:
                return "Finish the current confirmation before resuming."
            if not _parked:
                return "No postponed WhatsApp confirmations remain."
            _present(_parked.pop(0))
            return "[CONFIRMATION_PENDING] Ask one short question asking whether to proceed with the resumed WhatsApp request. Stop after the question."
        return {
            "active": _pending.title if _pending and _pending.key.startswith("whatsapp-") else None,
            "queued": sum(item.key.startswith("whatsapp-") for item in _waiting),
            "postponed": len(_parked),
        }


def reply_choice(text: str) -> Optional[bool]:
    words = " ".join(re.sub(r"[.!?,।…]+", " ", text.casefold()).split())
    if words in {"yes", "yes yes", "confirm", "yes confirm", "yes please", "yep", "yes ji", "जी हाँ", "जी हां", "ji haan", "haan", "han", "ha", "haa", "haan karo", "haan kar do", "हाँ", "हां", "हाँ कर दो", "हां कर दो"}:
        return True
    if words in {"no", "no no", "cancel", "no thanks", "no ji", "ji nahi", "जी नहीं", "नहीं जी", "na", "nahi", "nahin", "nahi karo", "mat karo", "ना", "न", "नहीं", "नही", "मत करो"}:
        return False
    return None


def pending_ticket(*, voice_ready=False, key=None) -> Optional[float]:
    with _lock:
        if (_pending and (key is None or _pending.key == key)
                and time.monotonic() - _pending.at <= TIMEOUT_SECONDS):
            if not voice_ready or _pending.voice_ready:
                return _pending.at
        return None


def arm_voice(ticket: Optional[float]) -> None:
    with _lock:
        if ticket is not None and _pending and _pending.at == ticket:
            _pending.voice_ready = True


def resolve_reply(text: str, ticket: Optional[float]) -> bool:
    choice = reply_choice(text)
    if ticket is None or choice is None:
        return False
    return resolve(choice, ticket=ticket, voice=True)


def resolve(accepted: bool, *, ticket: Optional[float] = None, voice=False) -> bool:
    """Take a pending action once, after a HUD response or a direct user reply."""
    global _pending

    with _lock:
        p = _pending
        if p is None or (ticket is not None and p.at != ticket):
            return False
        if voice and (not p.voice_ready or time.monotonic() - p.at > TIMEOUT_SECONDS):
            return False
        _pending = None
        if _hide_cb:
            try:
                _hide_cb()
            except Exception:
                pass
        _promote()

    if time.monotonic() - p.at > TIMEOUT_SECONDS:
        _log(f"SYS: Confirmation expired — {p.title}")
        return False

    if not accepted:
        _log(f"SYS: Cancelled — {p.title}")
        return True

    _log(f"SYS: Approval received — {p.title}")

    def _worker():
        try:
            result = p.run() or "Done."
            _log(f"SYS: Confirmed — {p.title}. {result}")
        except Exception as e:
            _log(f"ERR: {p.title} failed — {e}")

    threading.Thread(target=_worker, daemon=True,
                     name=f"confirm-{p.key}").start()
    return True


def pending_title() -> str:
    """'' when nothing is waiting. Lets an action avoid stacking two banners."""
    with _lock:
        if _pending is None:
            return ""
        if time.monotonic() - _pending.at > TIMEOUT_SECONDS:
            return ""
        return _pending.title
