"""Dispatch durable events independently of Gemini Live and the microphone."""
import asyncio
from datetime import datetime
import sys
import time

from core import confirm, market_alert_delivery
from memory.config_manager import get_cognitive_preferences, get_local_alert


def policy(row, prefs, *, proactive, voice, awake, muted, tasks, now, quiet_hours):
    if row["channel"] == "dashboard":
        return "send"
    if row["until"] and row["until"] <= now:
        return "expired"
    if (prefs.get("notification_mode") == "silent" or prefs.get("silence_requested")
            or prefs.get("silence_until_epoch", 0) > now or quiet_hours
            or prefs.get("focus_mode") or prefs.get("user_availability") == "focus"):
        return "hold"
    if row["priority"] == 0 or (row["owner"].startswith("task:") and not tasks):
        return "hold"
    if row["owner"].startswith("intel:") and not prefs.get("trading_proactive_alerts_enabled", True):
        return "hold"
    if (not proactive or not prefs.get("proactive_suggestions", True)
            or not prefs.get("enhancement_enabled", True) or not prefs.get("ambient_awareness", True)):
        return "hold"
    if row["channel"] == "voice" and (not voice or not awake or muted):
        return "hold"
    return "send"


class Dispatcher:
    def __init__(self, live):
        self.live = live
        self.store = live.activity
        self.event = asyncio.Event()
        self.next_voice = 0
        self.inflight = {}

    def permission(self, item):
        if item["channel"] == "dashboard":
            return "send"
        if item["owner"].startswith("approval:") and item["owner"] != f"approval:{confirm.pending_ticket()}":
            return "expired"
        from actions.proactive import _in_quiet_hours
        prefs = get_cognitive_preferences()
        now = datetime.now().astimezone()
        engine = self.live._awareness
        return policy(item, prefs, proactive=engine.trading_delivery_allowed, voice=engine.proactive_voice,
                      awake=self.live._awake, muted=self.live.ui.muted, tasks=get_local_alert("tasks"),
                      now=now.timestamp(), quiet_hours=prefs["quiet_hours_enabled"] and
                      _in_quiet_hours(now, prefs["quiet_start"], prefs["quiet_end"]))

    def busy(self):
        live = self.live
        audio = live.audio_in_queue
        return (live._market_speech_playing or live._is_speaking or live._tts_player.is_playing
                or live._tail_active() or live._learning_voice_busy or live._learning_typed_request
                or live._last_user_speech + 2 > time.monotonic() or time.monotonic() < self.next_voice
                or (audio is not None and not audio.empty()) or confirm.pending_ticket() is not None)

    async def deliver(self, row):
        channel = row["channel"]
        decision = self.permission(row)
        if decision == "hold" and not row["until"] and self.store.clock()-row["created"] > 86400:
            decision = "expired"
        if decision != "send":
            self.store.defer(row, 30, state="expired" if decision == "expired" else "pending")
            return
        if channel == "voice" and self.busy():
            self.store.defer(row, 2)
            return
        if not self.store.claim(row):
            return
        ok = False
        try:
            if channel == "voice":
                ok = await self.live._announce_event(row, self)
                if ok:
                    self.next_voice = time.monotonic()+5
            elif channel == "desktop" and sys.platform == "darwin":
                ok = await asyncio.to_thread(market_alert_delivery.notify_macos, row["title"], row["body"][:240])
            else:
                future = self.live.ui.deliver_notice(row)
                ok = await asyncio.wait_for(asyncio.wrap_future(future), 8)
                if ok and row["owner"].startswith("task:"):
                    self.live._awareness.task_notification_delivered(int(row["owner"].split(":")[1]))
        except Exception as exc:
            self.live.ui.write_log(f"SYS: {channel} notification delayed ({type(exc).__name__}).")
        finally:
            self.store.finish(row, ok)

    async def run(self):
        loop = asyncio.get_running_loop()
        self.store.signal = lambda: loop.call_soon_threadsafe(self.event.set) if not loop.is_closed() else None
        try:
            while True:
                self.event.clear()
                try:
                    for channel, task in list(self.inflight.items()):
                        if task.done():
                            del self.inflight[channel]
                            task.result()
                    for row in self.store.due():
                        channel = row["channel"]
                        if channel not in self.inflight:
                            task = asyncio.create_task(self.deliver(row))
                            self.inflight[channel] = task
                            task.add_done_callback(lambda _: self.event.set())
                except Exception as exc:
                    self.live.ui.write_log(f"SYS: Delivery retry pending ({type(exc).__name__}).")
                try:
                    timeout = 5 if self.inflight else self.store.deadline()
                    await asyncio.wait_for(self.event.wait(), timeout)
                except TimeoutError:
                    pass
        finally:
            self.store.signal = lambda: None
            for task in self.inflight.values():
                task.cancel()
            await asyncio.gather(*self.inflight.values(), return_exceptions=True)
