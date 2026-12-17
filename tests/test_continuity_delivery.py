import asyncio
from concurrent.futures import Future
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

from core import continuity, monitor_delivery, price_alerts
from core.activity import Activity
from core.background_tasks import BackgroundTasks, Job, checkpoint
from core.dispatch import Dispatcher, policy


class ConversationTests(unittest.TestCase):
    def test_attention_and_topic_return(self):
        now = [10000]
        state = continuity.Continuity(lambda: now[0])
        state.wake()
        self.assertFalse(state.attention_only)
        state.user("Research solar cells")
        state.answer("Which type?")
        state.interrupt()
        for _ in range(4):
            now[0] += 120
            state.wake()
            self.assertTrue(state.attention_only)
            state.user("Wake up")
            self.assertEqual(state.meaningful, 10000)
        self.assertIn("Which type?", state.context(reconnect=True))
        state.user("Can you explain a Python decorator?")
        state.user("Achha, ab wapas us par aao")
        self.assertEqual(state.topics[-1]["topic"], "Research solar cells")
        state.user("api_key=sk-abcdefghijklmnopqrstuv")
        self.assertNotIn("sk-", state.context(reconnect=True))

    def test_promises_and_destructive_changes(self):
        for statement in ("Complete hone par bataungi.", "Main monitor karungi.",
                          "Condition match hone par inform karungi.", "Result aate hi bataungi.",
                          "Main aapko update dungi.", "I'll notify you when it's finished.",
                          "मैं आपको बाद में बताऊँगी।", "I'll keep an eye on it."):
            with self.subTest(statement=statement):
                self.assertTrue(continuity.unsupported(statement, set()))
        self.assertTrue(continuity.unsupported("I'll monitor it.", {"task"}))
        self.assertFalse(continuity.unsupported("I'll monitor it.", {"monitor"}))
        args = {"action": "cancel", "task_id": 4}
        self.assertTrue(continuity.authorized_change("cancel task 4", args))
        for phrase in ("don't cancel task 4", "cancel task 5", "research chalne do", "Ye bhi saath mein karo"):
            self.assertFalse(continuity.authorized_change(phrase, args))


class JournalTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name)/"journal.db"
        self.now = 10000
        self.store = self.open_store()
        self.ui = Mock(muted=False)
        self.ui.deliver_notice.side_effect = self.receipt
        self.live = SimpleNamespace(activity=self.store, ui=self.ui, _awake=True, _is_speaking=False,
                                    _market_speech_playing=False, _learning_voice_busy=False,
                                    _learning_typed_request="", _last_user_speech=0, _tail_active=lambda: False,
                                    audio_in_queue=None, _tts_player=Mock(is_playing=False),
                                    _awareness=Mock(trading_delivery_allowed=True, proactive_voice=True),
                                    _announce_event=AsyncMock(return_value=True))
        self.dispatch = Dispatcher(self.live)

    def open_store(self):
        store = Activity(self.path, clock=lambda: self.now)
        self.addCleanup(store.db.close)
        return store

    @staticmethod
    def receipt(row):
        receipt = Future()
        receipt.set_result(True)
        return receipt

    def delivery(self, channel):
        return next(r for r in self.store.due() if r["channel"] == channel)

    async def test_busy_voice_failure_retry_and_ack(self):
        self.store.post("case", "Test", "Notice", "Speak this")
        self.live._is_speaking = True
        with patch.object(self.dispatch, "permission", return_value="send"):
            await self.dispatch.deliver(self.delivery("voice"))
            self.live._announce_event.assert_not_called()
            await self.dispatch.deliver(self.delivery("dashboard"))
            self.assertIn("dashboard delivered", self.store.history()[0]["delivery"])
            self.now += 2
            self.live._is_speaking = False
            self.live._announce_event.side_effect = [OSError(), True]
            await self.dispatch.deliver(self.delivery("voice"))
            self.assertIn("voice pending", self.store.history()[0]["delivery"])
            self.now += 2
            await self.dispatch.deliver(self.delivery("voice"))
            self.assertIn("voice delivered ×2", self.store.history()[0]["delivery"])
        self.store.acknowledge("case")
        self.assertFalse(self.store.due())

    async def test_actual_worker_and_dispatcher_no_followup(self):
        import main
        ui = self.ui
        owner = main.SierraLive(ui)
        self.addCleanup(owner.shutdown)
        owner.activity = self.store
        owner._background = BackgroundTasks(owner._background_finished, journal=self.store)
        gates = [Event(), Event()]
        release = Event()
        self.addCleanup(release.set)

        def provider(name, args, context):
            gates[int(args["query"][-1])].set()
            release.wait(4)
            checkpoint("Saving", final=True, percent=96)
            from actions.web_search import _save_research_note
            return _save_research_note(args["query"], "isolated fixture", {})

        runner = asyncio.create_task(self.dispatch.run())
        try:
            with patch("core.local_data.RESEARCH_DIR", self.path.parent), patch("actions.web_search.RESEARCH_DIR", self.path.parent), \
                 patch.object(owner._action_registry, "run", side_effect=provider), \
                 patch.object(self.dispatch, "permission", side_effect=lambda row: "send" if row["channel"]=="dashboard" else "hold"):
                for i in range(2):
                    fc = SimpleNamespace(name="web_search", id=str(i), args={"mode":"research", "query":f"solar cells {i}"})
                    response = await asyncio.wait_for(owner._execute_tool_once(fc), 1)
                    self.assertIn("queued", response.response["result"])
                for gate in gates:
                    self.assertTrue(await asyncio.to_thread(gate.wait, 1))
                owner.session = AsyncMock()
                await owner._send_typed_with_learning(owner.session, "Can you explain Python decorators?")
                owner.session.send_client_content.assert_awaited_once()
                self.assertEqual([r["state"] for r in self.store.context()], ["running", "running"])
                self.assertEqual(len(self.store.pending()), 2)
                release.set()
                async with asyncio.timeout(3):
                    while len(self.store.history()) != 2 or self.store.pending():
                        await asyncio.sleep(.01)
                self.assertEqual([r["state"] for r in self.store.context()], ["done","done"])
                self.assertEqual(ui.deliver_notice.call_count, 2)
        finally:
            release.set()
            runner.cancel()
            await asyncio.gather(runner, return_exceptions=True)

    async def test_price_event_during_work_and_reconnect(self):
        now = datetime(2026,12,4,11,31,5,tzinfo=price_alerts.IST)
        self.now = int(now.timestamp())
        start = self.now-5
        running, release, finished = Event(), Event(), Event()
        pool = BackgroundTasks(lambda _: finished.set(), journal=self.store)
        pool.enqueue("web_search", "Research", lambda: (running.set(), release.wait(3), "result")[-1])
        self.assertTrue(running.wait(1))
        with patch.object(price_alerts, "DATABASE", self.path.with_name("prices.db")):
            price_alerts.save_levels([("above", 25700)], now)
            later = now.replace(minute=32)
            self.now += 60
            for error in ("FYERS disconnected", "missing candle", "missing candle"):
                monitor_delivery.sync_levels(self.store, now=later, error=error)
            self.assertEqual(len(self.store.history()), 2)
            client = Mock()
            client.history.return_value = {"s":"ok", "candles":[[start,25700,25701,25690,25701,0]]}
            price_alerts.check_levels(later, client)
            for _ in range(2):
                monitor_delivery.sync_levels(self.store, now=later)
            self.assertEqual(pool.task_state(1), "running")
            alerts = [r for r in self.store.history() if r["title"] == "Nifty Price Alert"]
            self.assertEqual(len(alerts), 1)
            self.assertIn("25,701", alerts[0]["body"])
            self.assertIn("one-minute close", alerts[0]["body"])
            row = next(r for r in self.store.due() if r["id"]==alerts[0]["id"] and r["channel"]=="dashboard")
            await self.dispatch.deliver(row)
            self.ui.deliver_notice.assert_called_once()
            self.assertFalse(price_alerts.pending_notifications())
        release.set()
        self.assertTrue(finished.wait(1))

    async def test_recovery_never_replays_unknown_work(self):
        self.store.save_job(Job(4,"unsupported","Test",status="running"))
        self.store.save_job(Job(5,"web_search","Research",status="running",resume="solar cells"))
        self.store.post("test","Title","text")
        self.store.claim(self.delivery("desktop"))
        fresh = self.open_store()
        self.assertEqual(len(fresh.pending()), 2)
        self.assertTrue(any(r["channel"]=="desktop" for r in fresh.due()))
        done = Event()
        pool = BackgroundTasks(lambda _: done.set(), journal=fresh)
        factory = Mock(return_value=lambda: "ok")
        pool.recover(factory)
        self.assertTrue(done.wait(1))
        factory.assert_called_once_with("web_search", "solar cells")
        self.assertIn("incomplete", pool.command("status",4))
        self.assertEqual(pool.task_state(5), "done")
        self.assertEqual(pool.enqueue("test","Test",lambda:"yes",delay=60)[0],6)
        pool.command("cancel",6)

    async def test_pause_priority_and_explicit_cancel(self):
        ready, proceed, done = Event(), Event(), Event()
        def work():
            ready.set()
            proceed.wait(2)
            checkpoint("Review")
            return "done"
        pool = BackgroundTasks(lambda _: done.set(), journal=self.store)
        pool.enqueue("web_search","Research",work)
        self.assertTrue(ready.wait(1))
        pool.enqueue("test","Another",lambda:"done", delay=60)
        self.assertIn("More than one", pool.command("cancel"))
        pool.command("prioritize",2)
        self.assertGreater(self.store.rows("SELECT priority FROM jobs WHERE id=2")[0]["priority"],0)
        pool.command("pause",1)
        proceed.set()
        async with asyncio.timeout(2):
            while pool.task_state(1) != "waiting":
                await asyncio.sleep(.01)
        pool.command("resume",1)
        self.assertTrue(done.wait(2))
        self.assertEqual(pool.task_state(1), "done")
        self.assertIn("cancelled",pool.command("cancel",2))

    async def test_mode_policy(self):
        row = dict(channel="voice",priority=2,owner="level:1",until=None)
        opts = dict(proactive=True,voice=True,awake=True,muted=False,tasks=True,now=self.now,quiet_hours=False)
        self.assertEqual(policy(row,{},**opts),"send")
        for prefs in ({"silence_requested":True},{"focus_mode":True},{"notification_mode":"silent"}):
            self.assertEqual(policy(row,prefs,**opts),"hold")
            self.assertEqual(policy(dict(row,channel="dashboard"),prefs,**opts),"send")
        for option in ("proactive","awake","voice"):
            self.assertEqual(policy(row,{},**{**opts,option:False}),"hold")

    async def test_market_worker_outbox_recovery_and_value(self):
        from core import trading_monitor
        from tests.test_trading_intelligence import COMBO, FakeFyers, OPEN, bars, hhmm

        provider = FakeFyers(bars())
        provider.rows[-1][1:] = [102, 105, 101, 104, 180]
        provider.rows.append([OPEN+35*60, 105, 202, 105, 201, 500])
        config = {**trading_monitor.DEFAULTS, "enabled": True, "timeframes": ["1m","5m"], "strategies":[COMBO]}
        path = self.path.with_name("evidence.sqlite3")
        self.now = OPEN+35*60+5
        report, alert = trading_monitor.poll(config, now=hhmm(self.now), client=provider, db_path=path)
        self.assertIsNotNone(alert)
        monitor_delivery.drain(self.store, path)
        monitor_delivery.intelligence(self.store, config, report, alert)
        monitor_delivery.drain(self.store, path)
        self.assertEqual(len(self.store.history()), 1)
        self.assertIn("confirmed close 104", self.store.history()[0]["body"])
        self.assertNotIn("201 at", self.store.history()[0]["body"])
        self.store.monitoring_gap("suspended")
        self.assertTrue(any("suspended" in r["body"] for r in self.store.history()))

    async def test_synthetic_live_wakes_and_promise_audio(self):
        import main
        owner = main.SierraLive(self.ui)
        self.addCleanup(owner.shutdown)
        owner._awake = True
        owner._asst_name = "Sierra"
        owner._market_speech = asyncio.Queue()
        owner.audio_in_queue = asyncio.Queue()
        owner._input_blocked_by_secure_desktop = lambda: False
        owner._observe_trading_message = lambda _: None
        owner._validate_and_fix_trading_reply = lambda reply: (reply, False, [])
        def response(text, reply):
            return SimpleNamespace(data=b"audio", tool_call=None, session_resumption_update=None, go_away=None,
                server_content=SimpleNamespace(input_transcription=SimpleNamespace(text=text, finished=True),
                    output_transcription=SimpleNamespace(text=reply), turn_complete=True, interrupted=False))
        async def receive():
            yield response("Wake up", "Hello, how can I help?")
            yield response("Sierra", "Hi, how can I help?")
            yield response("Monitor this for me", "I'll notify you later.")
            raise asyncio.CancelledError()
        owner.session = SimpleNamespace(receive=receive)
        with patch.object(main.local_data,"record_live"), patch.object(main.learning,"observe"):
            with self.assertRaises(asyncio.CancelledError):
                await owner._receive_audio()
        self.assertTrue(owner.audio_in_queue.empty())
        self.assertEqual(owner._market_speech.qsize(), 1)
        self.assertIn("couldn't verify", owner._market_speech.get_nowait())
        owner.continuity.user("Explain decorators")
        owner.continuity.answer("Would you like an example?")
        owner._session_log.clear()
        owner._resume_handle = None
        self.assertIn("Explain decorators", str(owner._build_config().system_instruction))

    async def test_restore_only_on_request(self):
        from core import local_data
        import sqlite3
        with sqlite3.connect(self.path) as db:
            db.execute("CREATE TABLE messages(id INTEGER PRIMARY KEY, saved_at TEXT, role TEXT, text TEXT)")
        with patch.object(local_data, "HISTORY_FILE", self.path):
            local_data.record("User","Discuss iterators")
            local_data.record("Sierra","What language?")
        state = continuity.Continuity()
        state.restore(self.path)
        self.assertNotIn("iterators", state.context(reconnect=True))
        state.user("Pehle jo bata rahi thi")
        self.assertIn("iterators", state.context())

    async def test_interrupted_delivery_and_local_speech_failure(self):
        from core.tts import TTSPlayer
        engine = Mock()
        engine.speak_plan.side_effect = OSError()
        self.assertFalse(TTSPlayer(engine).speak("Task completed"))
        self.store.post("security:1","Approval","Review",priority=2)
        self.ui.deliver_notice.side_effect = OSError()
        await self.dispatch.deliver(self.delivery("dashboard"))
        self.assertIn("dashboard pending", self.store.history()[0]["delivery"])
        self.now += 3
        self.ui.deliver_notice.side_effect = self.receipt
        await self.dispatch.deliver(self.delivery("dashboard"))
        self.assertIn("dashboard delivered", self.store.history()[0]["delivery"])

    async def test_explicit_task_controls_and_registration(self):
        import main
        live = main.SierraLive(self.ui)
        self.addCleanup(live.shutdown)
        live._background = BackgroundTasks(lambda _: None, journal=self.store)
        live.activity = self.store
        live._loop = asyncio.get_running_loop()
        live._awake = True
        live._background.enqueue("test", "Fixture", lambda:"ok", delay=90)
        live._registration("workflow_run",{},{"result":"Task 1 queued: Fixture"})
        self.assertFalse(continuity.unsupported("Complete hone par bataungi.", live.continuity.receipts))
        live._on_text_command("Uska kya hua?", manual=True)
        self.assertIn("queued",self.ui.show_content.call_args.args[1])
        live._on_text_command("pause task 1", manual=True)
        self.assertEqual(live._background.task_state(1), "paused")
        live._on_text_command("resume task 1", manual=True)
        self.assertEqual(live._background.task_state(1), "queued")
        live._on_text_command("cancel task 1", manual=True)
        self.assertEqual(live._background.task_state(1), "cancelled")
        fc = SimpleNamespace(name="price_alerts", id="1", args={"action":"add","above":25000})
        for words in ("Bank Nifty crosses 25000", "Nifty intrabar touch 25000", "Nifty 5 minute close above 25000",
                      "Nifty closes above 26000", "Nifty crosses below 25000"):
            response = await live._execute_tool(fc, words)
            self.assertIn("No alert registered", response.response["result"])

    async def test_desktop_transport_and_approval_metadata(self):
        import main
        live = main.SierraLive(self.ui)
        self.addCleanup(live.shutdown)
        live.activity = self.store
        with patch.object(main.confirm_gate, "pending_ticket", return_value=10):
            live._show_approval("Private title", "Private content")
        self.assertNotIn("Private",str(self.store.history()))
        with patch.object(self.dispatch, "permission", return_value="send"), \
             patch("core.dispatch.sys.platform","darwin"), \
             patch("core.dispatch.market_alert_delivery.notify_macos",side_effect=[False,True]) as transport:
            await self.dispatch.deliver(self.delivery("desktop"))
            self.assertIn("desktop pending",self.store.history()[0]["delivery"])
            self.now += 3
            await self.dispatch.deliver(self.delivery("desktop"))
            self.assertEqual(transport.call_count,2)
            self.assertIn("desktop delivered", self.store.history()[0]["delivery"])

    async def test_topic_delivery_failure_keeps_source_retryable(self):
        from actions import background_monitor
        records = {"solar":{"topic":"solar", "last_check":"", "last_hash":""}}
        with patch.object(background_monitor,"_load",return_value=records), \
             patch.object(background_monitor,"_save"), \
             patch("actions.web_search._ddg_news",return_value=[{"title":"News"}]):
            self.assertFalse(background_monitor.check_all(Mock(side_effect=OSError())))
            self.assertFalse(records["solar"]["last_check"])
            publish = Mock()
            self.assertTrue(background_monitor.check_all(publish))
            self.assertFalse(background_monitor.check_all(publish))
            publish.assert_called_once()

    async def test_nifty_registration_enters_worker_with_readonly_policy(self):
        import main
        from core import financial_policy
        from core.trading_alerts import AlertUnavailable

        args = {"action":"add", "above":25000}
        for source in ("Nifty place a live order", "buy Nifty", "Nifty FYERS token", "Nifty sell"):
            self.assertTrue(financial_policy.denial("price_alerts", args, source))
        self.assertTrue(financial_policy.denial("price_alerts", args, "Nifty", plugin=True))
        self.assertTrue(financial_policy.denial("price_alerts", {**args,"url":"x"}, "Nifty"))
        self.assertIsNone(financial_policy.denial("price_alerts", args, "Nifty close above 25000"))
        live = main.SierraLive(self.ui)
        self.addCleanup(live.shutdown)
        live.activity = self.store
        live._price_alerts_task = Mock()
        live._price_alerts_task.done.return_value = False
        fc = SimpleNamespace(name="price_alerts", id="p1", args=args)
        now = datetime(2026,12,4,11,31,5,tzinfo=price_alerts.IST)
        with patch.object(price_alerts,"DATABASE",self.path.with_name("prices.db")), \
             patch.object(price_alerts,"datetime",wraps=datetime) as clock, \
             patch.object(monitor_delivery,"datetime",wraps=datetime) as check, \
             patch("core.trading_alerts.FyersMarketData",side_effect=AlertUnavailable("FYERS disconnected")):
            clock.now.return_value = check.now.return_value = now
            response = await live._execute_tool(fc, "Alert me if Nifty closes above 25000")
            self.assertIn("Coverage unverified",response.response["result"])
            self.assertIn("disconnected",response.response["result"])
            self.assertEqual(price_alerts.current_levels(now)[0]["level"],25000)
            self.assertEqual(self.store.pending()[0]["id"],"level:1")
            self.assertNotIn("monitor",live.continuity.receipts)
