from contextlib import closing
from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from PIL import Image, ImageDraw

from core import trading_evidence as ledger, trading_intrabar as intrabar, trading_monitor as monitor
from core.financial_policy import DENIED, denial
from core.financial_targets import browser_control_reason
from core.prog_execution import execute_code_isolated
from core.screen_privacy import ScreenCaptureBlocked, access
from core.trading_alerts import IST
from core.trading_chart_geometry import geometry
from core.trading_screen import inspect
from core.fyers_data_socket import _DataSocketHTTP
from core.trading_stream import MarketFeed, Point
from test_trading_intelligence import COMBO, FakeFyers, OPEN, SYMBOL, bars, hhmm

FUTURE = "NSE:SBIN26DECFUT"
STREAM = "FYERS Data Socket samples"


class SimulatedSocket:
    def __init__(self, **options):
        self.options = options
        self.subscribed = None
        self.closed = False

    def connect(self):
        self.options["on_connect"]()

    def subscribe(self, *, symbols, data_type):
        self.subscribed = (symbols, data_type)

    def close_connection(self):
        self.closed = True
        self.options["on_close"]({"message": "closed"})

    def emit(self, symbol, stamp, price, volume=1000, *, index=False, **extra):
        message = {"type": "if" if index else "sf", "symbol": symbol, "ltp": price,
                   "exch_feed_time": stamp, "vol_traded_today": volume, **extra}
        if not index:
            message["last_traded_time"] = stamp
        self.options["on_message"](message)


class FeedFixture:
    def setUp(self):
        self.clock = OPEN + 35*60
        self.clients = []
        def factory(**options):
            client = SimulatedSocket(**options)
            self.clients.append(client)
            return client
        self.feed = MarketFeed(factory=factory, credentials=lambda: ("fixture", "fixture"),
                               clock=lambda: self.clock, monotonic=lambda: self.clock)
        self.addCleanup(self.feed.stop)

class FeedTests(FeedFixture, unittest.TestCase):
    def test_subscription_order_dedup_disconnect_and_fallback(self):
        self.feed.configure([SYMBOL, FUTURE], streaming=True)
        wire = self.clients[-1]
        self.assertEqual(wire.subscribed, (sorted([SYMBOL, FUTURE]), "SymbolUpdate"))
        for stamp, price in ((self.clock-5, 101), (self.clock-2, 103), (self.clock-5, 99),
                             (self.clock-2, 103), (self.clock+60, 99)):
            wire.emit(SYMBOL, stamp, price)
        wire.emit(FUTURE, self.clock-1, 104)
        wire.emit("NSE:UNSUBSCRIBED-EQ", self.clock-1, 999)
        status, data = self.feed.snapshot(self.clock)
        self.assertEqual(status, "streaming")
        self.assertEqual([row.price for row in data[SYMBOL][1]], [101, 103])
        self.assertEqual(data[FUTURE][1][-1].price, 104)
        self.feed.quotes({SYMBOL: {"provider_time": self.clock-1, "price": 102, "recent_timestamp": True}}, self.clock)
        wire.options["on_error"]({"message": "untrusted provider data"})
        self.feed.configure([SYMBOL, FUTURE], streaming=True)
        self.assertTrue(wire.closed)
        self.assertEqual(len(self.clients), 1)
        wire.emit(SYMBOL, self.clock-1, 888)
        self.assertEqual(self.feed.snapshot(self.clock)[1][SYMBOL][0], "FYERS polled quote samples")
        self.clock += 6
        self.feed.configure([SYMBOL, FUTURE], streaming=True)
        self.assertEqual(len(self.clients), 2)
        self.feed.configure([FUTURE], streaming=True)
        self.assertTrue(self.clients[-2].closed)
        self.assertNotIn(SYMBOL, self.feed.snapshot(self.clock)[1])
        self.feed.stop()
        self.assertEqual(self.feed.snapshot(self.clock)[1], {})

    def test_sdk_http_shim_refuses_non_data_endpoints_and_redirects(self):
        with patch("requests.post") as post:
            with self.assertRaises(ValueError):
                _DataSocketHTTP.post("https://api-t1.fyers.in/api/v3/orders", json={"symbols": [SYMBOL]})
            post.assert_not_called()
            _DataSocketHTTP.post("https://api-t1.fyers.in/data/symbol-token", json={"symbols": [SYMBOL]})
            self.assertFalse(post.call_args.kwargs["allow_redirects"])
            self.assertEqual(post.call_args.kwargs["timeout"], (3, 5))


class DevelopingTests(FeedFixture, unittest.TestCase):
    def test_samples_calculate_geometry_momentum_volume_and_uncertainty(self):
        start = self.clock
        points = [Point(start+t, p, 1000+10*t) for t, p in ((2, 100), (9, 102), (17, 99), (27, 103), (32, 105))]
        view = intrabar.develop(points, "1m", start+32, source=STREAM, average_volume=600, atr=3)
        self.assertEqual(view["observed_ohlc"], {"open": 100, "high": 105, "low": 99, "close": 105})
        self.assertEqual(view["seconds_remaining"], 28)
        self.assertEqual(view["body"], 5)
        self.assertEqual(view["lower_wick"], 1)
        self.assertAlmostEqual(view["relative_volume_so_far"], .5)
        self.assertTrue(view["stream_coverage_pass"])
        self.assertGreater(view["velocity_per_second"], 0)
        self.assertEqual(view["range_state"], "expanding")
        self.assertAlmostEqual(view["uptick_share"], .75)
        sparse = intrabar.develop(points, "1m", start+32, source="FYERS polled quote samples", average_volume=600)
        self.assertFalse(sparse["stream_coverage_pass"])
        self.assertIsNone(sparse["relative_volume_so_far"])

    def test_timestamp_gap_and_same_second_cannot_supply_ordered_retest(self):
        start = self.clock
        points = [Point(start+t, price) for t, price in ((1, 102), (8, 104), (8, 102), (20, 104), (31, 105))]
        sample = intrabar.develop(points, "1m", start+31, source=STREAM)
        from core.trading_intelligence import chart
        setup = intrabar.anticipate(COMBO, sample, chart(bars()), points, timeframe="1m")
        self.assertTrue(setup["confirmation_levels"][0]["sequence_ambiguous"])
        self.assertFalse(setup["confirmation_levels"][0]["retest_observed"])
        self.assertEqual(intrabar.forecast_events(COMBO, setup, sample), {})

    def test_final_completed_bar_is_collected_without_extending_live_session(self):
        config = {**monitor.DEFAULTS, "enabled": True, "timeframes": ["1m"], "session": ["09:15", "09:50"]}
        api = FakeFyers(bars())
        with TemporaryDirectory() as folder:
            path = Path(folder)/"ledger.sqlite"
            result, alert = monitor.poll(config, client=api, now=hhmm(self.clock+4), db_path=path)
            self.assertEqual(result["quality"], "scheduled closed")
            self.assertEqual(result["candle"], self.clock)
            self.assertFalse(result["session"]["eligible"])
            self.assertIsNone(alert)
            self.assertEqual([name for name, _ in api.calls], ["history"])

    def test_monitor_provisional_then_authoritative_close_and_single_forecast(self):
        self.feed.configure([SYMBOL, FUTURE], streaming=True)
        socket = self.clients[-1]
        start = self.clock
        config = {**monitor.DEFAULTS, "enabled": True, "intrabar": True, "streaming": True,
                  "timeframes": ["1m", "5m"], "strategies": [COMBO], "watchlist": {FUTURE: "futures"}}
        api = FakeFyers(bars())
        for t, p in ((2, 102), (8, 104), (15, 103.1), (22, 104.4), (30, 105)):
            self.clock = start+t
            socket.emit(SYMBOL, self.clock, p, 1000+t*7)
            socket.emit(FUTURE, self.clock, p+1, 1000+t*7)
        with TemporaryDirectory() as folder:
            path = Path(folder)/"ledger.sqlite"
            report, _ = monitor.poll(config, now=hhmm(start+31), client=api, feed=self.feed, db_path=path)
            setup = report["intrabar"]["anticipation"][0]
            self.assertIn("awaiting authoritative", setup["confirmation_status"])
            self.assertTrue(setup["confirmation_levels"][0]["retest_observed"])
            self.assertIsNone(setup["probabilities"]["close_beyond"]["probability"])
            self.assertNotEqual(report["strategies"][0]["state"], "strategy confirmed")
            self.assertEqual(report["intrabar"]["cross_market"][0]["status"], "sampled co-movement")
            changed, _ = monitor.refresh_intrabar(config, self.feed, now=start+33, db_path=path)
            self.assertEqual(setup["probabilities"], changed["intrabar"]["anticipation"][0]["probabilities"])
            with closing(ledger.connect(path)) as db:
                self.assertEqual(db.execute("SELECT COUNT(*) FROM trading_predictions WHERE kind='close_beyond'").fetchone()[0], 1)
            api.rows.append([start, 102, 108, 101, 105, 200])
            report, _ = monitor.poll(config, now=hhmm(start+65), client=api, feed=self.feed, db_path=path)
            self.assertEqual(report["strategies"][0]["state"], "strategy confirmed")
            with closing(ledger.connect(path)) as db:
                rows = {row["kind"]: row for row in ledger.history(db, report["watch"])}
            self.assertEqual(rows["close_beyond"]["outcome"], 1)
            self.assertEqual(rows["successful_retest"]["outcome"], 1)
            self.assertEqual(rows["intrabar_false_breakout"]["outcome"], 0)


class ForecastAndSafetyTests(unittest.TestCase):
    def test_prequential_validation_scores_known_outcomes_and_baseline(self):
        with TemporaryDirectory() as folder, closing(ledger.connect(Path(folder)/"ledger")) as db:
            for i in range(45):
                payload = {"probability": .75 if i % 2 else .25, "baseline": .5, "model_version": intrabar.MODEL_VERSION}
                db.execute("INSERT INTO trading_predictions VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                           ("w", "v", SYMBOL, "1m", "up/mid", "close_beyond", i, i+10,
                            json.dumps(payload), i+20, i % 2, "resolved"))
            cut = ledger.prospective_validation(db, "w", 30)
            self.assertEqual(cut["cohorts"][0]["metrics"]["observations"], 11)
            result = ledger.prospective_validation(db, "w", 100)
            score = result["cohorts"][0]["metrics"]
            self.assertEqual(score["precision"], 1.0)
            self.assertEqual(score["recall"], 1.0)
            self.assertAlmostEqual(score["brier_score"], .0625)
            self.assertAlmostEqual(score["baseline_comparison"]["expanding_unconditional_brier"], .25)
            self.assertIsNotNone(score["log_loss"])
            self.assertIsNotNone(score["recent_brier_change"])
            self.assertEqual(result["by_regime"][0]["regime"], "up/mid")

    def test_intrabar_replay_excludes_late_evidence_and_scores_its_holdout(self):
        from core.trading_replay import replay

        rows = bars(count=85)
        samples = []
        for i, row in enumerate(rows):
            start = row[0]
            for t, price in ((2, 101), (9, 102), (16, 104), (23, 103), (30, 105)):
                samples.append([start+t, start+t, price, 100+i*300+t*5])
        payload = {"bars": [{"known_at": row[0]+60, "bar": row} for row in rows], "samples": samples,
                   "timeframe": "1m", "symbol": SYMBOL, "source": "synthetic timestamped feed",
                   "as_of": rows[-1][0]+60}
        result = replay(payload, COMBO)
        self.assertGreater(result["holdout_issued"], 0)
        self.assertGreater(result["holdout_resolved_binary"], 0)
        self.assertTrue(result["results"]["cohorts"])
        late = [[stamp, stamp+50, price, volume] for stamp, _, price, volume in samples]
        self.assertEqual(replay({**payload, "samples": late}, COMBO)["holdout_issued"], 0)

    def test_financial_execution_denied_below_tool_router(self):
        self.assertEqual(denial("prog_intelligence", {"operation": "run_code"}, "Run this automated trading script."), DENIED)
        self.assertIsNone(denial("prog_intelligence", {"operation": "security_audit"}, "Review trading code."))
        with patch("core.prog_execution.check_runtime_for_language") as runtime:
            self.assertEqual(execute_code_isolated("#" * 17000 + "\nimport kiteconnect")["status"], "blocked")
            runtime.assert_not_called()
        self.assertEqual(browser_control_reason({"url": "https://example.test", "label": "Continue",
                                                 "form": [["summary", "Submit live order"]]}), DENIED)


class VoiceAndEvidenceTests(unittest.IsolatedAsyncioTestCase):
    async def test_voice_delivery_checks_mode_and_uses_local_tts(self):
        import asyncio
        from unittest.mock import Mock
        from main import SierraLive

        config = {**monitor.DEFAULTS, "language": "hinglish"}
        alert = {"kind": "example/approaching confirmation", "message": "Level pending"}
        ui = Mock(muted=False)
        local_voice = Mock(is_playing=False)
        owner = Mock(ui=ui, _awake=True, _is_speaking=False, _market_speech_playing=False,
                     _tts_player=local_voice, _last_user_speech=0, _market_speech_idle=asyncio.Event(),
                     _awareness=Mock(trading_delivery_allowed=True, proactive_voice=True))
        prefs = {"quiet_hours_enabled": False, "notification_mode": "voice", "focus_mode": True}
        with patch("main._platform.system", return_value="Darwin"), patch("main.get_cognitive_preferences", return_value=prefs):
            await SierraLive._deliver_trading_intelligence(owner, config, alert)
            ui.notify_local.assert_not_called()
            local_voice.speak.assert_not_called()
            prefs["focus_mode"] = False
            prefs["silence_requested"] = True
            await SierraLive._deliver_trading_intelligence(owner, config, alert)
            local_voice.speak.assert_not_called()
            prefs["silence_requested"] = False
            await SierraLive._deliver_trading_intelligence(owner, config, alert)
        ui.notify_local.assert_called_once()
        self.assertIn("Candle close", local_voice.speak.call_args.args[0])



class GeometryTests(unittest.TestCase):
    @staticmethod
    def chart_bytes():
        image = Image.new("RGB", (720, 460), (24, 24, 24))
        draw = ImageDraw.Draw(image)
        for y_origin in (45, 235):
            draw.line((100, y_origin+105, 444, y_origin+105), fill=(130, 130, 130))
            draw.line((440, y_origin, 440, y_origin+105), fill=(130, 130, 130))
            draw.line((100, y_origin+25, 440, y_origin+45), fill=(151, 151, 151), width=2)
            for i in range(12):
                x, y = 116+i*26, y_origin+48+int((i%5-2)*8)
                color = (13, 164, 96) if i % 2 else (208, 51, 60)
                draw.line((x, y-9, x, y+17), fill=color, width=1)
                draw.rectangle((x-3, y, x+3, y+8), fill=color)
        buffer = BytesIO()
        image.save(buffer, format="PNG")
        return buffer.getvalue()

    def test_multi_panel_geometry_with_colour_and_wicks(self):
        result = geometry(self.chart_bytes())
        self.assertEqual(len(result["panels"]), 2)
        for panel in result["panels"]:
            self.assertEqual(panel["candle_count"], 12)
            for candidate in panel["candles"]:
                self.assertLess(candidate["wick_top"], candidate["top"])
                self.assertGreater(candidate["wick_bottom"], candidate["bottom"])
            self.assertEqual(panel["axis_prices"], "uncalibrated")

    def test_visual_axis_association_uses_literal_label_positions(self):
        from core.trading_screen import _associate_axes

        geometry_result = geometry(self.chart_bytes())
        panel = geometry_result["panels"][0]
        left, top, right, bottom = panel["bounds_pixels"]
        marks = [(right+25, top, "105.00"), (right+25, (top+bottom)/2, "102.50"),
                 (right+25, bottom, "100.00"), (left+6, bottom+18, "10:00"),
                 (right-4, bottom+18, "10:05")]
        _associate_axes({"geometry": geometry_result, "axis_marks": marks})
        self.assertEqual(panel["axis_prices"], "monotone OCR tick labels")
        self.assertEqual(panel["time_tick_labels"], ["10:00", "10:05"])

    def test_permission_revoked_after_vision_drops_result(self):
        access.set_from_dashboard(True)
        self.addCleanup(access.set_from_dashboard, False)
        def revoke(_):
            access.set_from_dashboard(False)
            return {"panels": []}
        with self.assertRaises(ScreenCaptureBlocked):
            inspect(None, ticket=access.ticket(), capture=lambda _: (self.chart_bytes(), "image/png"),
                    run_ocr=lambda _: "", run_geometry=revoke)


if __name__ == "__main__":
    unittest.main()
