import asyncio
import base64
from contextlib import closing
from datetime import datetime
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from actions import trading_intelligence as action
from core import trading_evidence as evidence, trading_monitor as monitor
from core.financial_policy import DENIED, denial
from core.screen_privacy import ScreenCaptureBlocked, access
from core.trading_alerts import AlertUnavailable, FyersMarketData, IST
from core.trading_dashboard import render, what_if
from core.trading_intelligence import chart, completed, decide_outcome, personal, validate_strategy
from core.trading_screen import inspect, labels, reconcile


OPEN = int(datetime(2026, 12, 11, 9, 15, tzinfo=IST).timestamp())
SYMBOL = "NSE:SBIN-EQ"
COMBO = {"name": "My breakout", "side": "long", "stop": 100, "target": 125,
         "min_rr": 1.5, "max_risk_pct": 10,
         "rules": [{"field": "close", "op": ">", "value": 103},
                   {"field": "relative_volume", "op": ">=", "value": 1.4}]}


def bars(count=35, start=OPEN, step=60):
    return [[start + i * step, 101, 104, 100, 102, 100] for i in range(count)]


def hhmm(epoch):
    return datetime.fromtimestamp(epoch, IST)


class FakeFyers:
    def __init__(self, rows):
        self.rows = rows
        self.calls = []
        self.down = False

    def history(self, data):
        self.calls.append(("history", data))
        if self.down:
            raise TimeoutError()
        if data["resolution"] == "1":
            return {"s": "ok", "candles": self.rows}
        return {"s": "ok", "candles": bars(10, OPEN, int(data["resolution"]) * 60)}

    def quotes(self, data):
        self.calls.append(("quotes", data))
        if self.down:
            raise TimeoutError()
        return {"s": "ok", "d": [{"n": SYMBOL, "s": "ok", "v": {
            "lp": 103, "tt": OPEN + 35 * 60, "bid": 102.9, "ask": 103.1, "volume": 3000,
        }}]}

    def depth(self, data):
        self.calls.append(("depth", data))
        return {"s": "ok", "d": {SYMBOL: {"bids": [{"price": 102.9, "volume": 3}],
                                         "ask": [{"price": 103.1, "volume": 4}]}}}

    def optionchain(self, data):
        self.calls.append(("optionchain", data))
        return {"s": "ok", "data": {"optionsChain": [
            {"symbol": "NSE:SBIN26DEC100CE", "option_type": "CE", "strike_price": 100,
             "oi": 100, "prev_oi": 80, "ltp": 5, "greeks": {"iv": 18, "delta": .6}},
        ]}}


class ChartAndStrategyTests(unittest.TestCase):
    def test_completed_filters_forming_rejects_bad_bars_and_never_fills_missing_volume(self):
        rows = bars()
        last_close = OPEN + 34 * 60
        self.assertEqual(len(completed(rows, "1m", last_close)), 34)
        self.assertEqual(len(completed(rows, "1m", last_close-1)), 33)
        with self.assertRaises(ValueError):
            completed([*rows, [*rows[0][:4], 103, 110]], "1m", OPEN + 60 * 35)
        rows[-1][-1] = None
        with self.assertRaises(ValueError):
            completed(rows, "1m", OPEN + 60 * 35)

    def test_features_regime_false_breakout_and_retest(self):
        rows = bars()
        rows[-1] = [rows[-1][0], 101.5, 106, 101, 103, 180]
        report = chart(rows, {"trend": "up"})
        self.assertIn("upside rejection / false-breakout candidate", report["events"])
        self.assertEqual(report["facts"]["relative_volume"], 1.8)
        self.assertEqual(report["pattern"], "long upper wick")
        self.assertEqual(report["closing_strength"], .4)
        self.assertTrue(report["regime"]["transition"])
        rows[-2][2:5] = [107, 101, 106]
        rows[-1][1:5] = [106, 107, 103, 105]
        self.assertIn("upside retest held", chart(rows)["events"])

    def test_rule_evaluation_risk_and_lifecycle(self):
        stamp = OPEN + 600
        facts = {"close": 104, "relative_volume": 1.5, "atr": 2}
        regime = {"label": "up_middle_vol"}
        assess = lambda rule, facts, **kwargs: personal(rule, facts, regime, stamp,
                                                        usable=kwargs.pop("usable", True), **kwargs)
        validate_strategy(COMBO)
        self.assertEqual(assess(COMBO, facts)["state"], "strategy confirmed")
        self.assertEqual(assess(COMBO, facts, usable=False)["state"], "confirmation pending")
        self.assertEqual(assess(COMBO, {**facts, "relative_volume": None})["state"], "confirmation pending")
        self.assertEqual(assess(COMBO, {**facts, "relative_volume": 1.2})["state"], "developing setup")
        self.assertEqual(assess(COMBO, {"close": 102, "relative_volume": 1.1, "atr": 2})["state"], "potential setup")
        self.assertEqual(assess(COMBO, {**facts, "close": 85})["state"], "developing setup")
        self.assertEqual(assess(COMBO, {**facts, "close": 119})["state"], "risk rejected")
        self.assertEqual(assess({**COMBO, "entry_max": 103.5}, facts)["state"], "missed setup")
        self.assertEqual(assess({**COMBO, "quantity": 10, "account_equity": 1000,
                                 "max_position_risk_pct": 1}, facts)["state"], "risk rejected")
        opened = assess(COMBO, facts)
        invalid = personal(COMBO, {**facts, "close": 99}, regime, stamp+60, usable=True, prior=opened)
        expired = personal(COMBO, facts, regime, stamp+10*60, usable=True, prior=opened)
        self.assertEqual(invalid["state"], "invalidated")
        self.assertEqual(expired["state"], "expired")
        with self.assertRaises(ValueError):
            validate_strategy({**COMBO, "target": 98})


class ObservationTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "cache.sqlite3"
        self.config = {**monitor.DEFAULTS, "enabled": True, "timeframes": ["1m", "5m"], "strategies": [COMBO]}
        self.api = FakeFyers(bars())
        self.stamp = OPEN + 35 * 60 + 5

    def poll(self, stamp=None):
        return monitor.poll(self.config, now=hhmm(stamp or self.stamp), client=self.api, db_path=self.path)

    def test_closed_bar_only_monitoring_dedupe_offline_and_recovery(self):
        self.api.rows[-1][1:] = [102, 105, 101, 104, 180]
        self.api.rows.append([OPEN+35*60, 105, 202, 105, 201, 500])
        report, alert = self.poll()
        self.assertEqual(report["quality"], "recent completed bars")
        self.assertEqual(report["chart"]["facts"]["close"], 104)
        self.assertEqual(report["strategies"][0]["state"], "strategy confirmed")
        self.assertEqual(report["strategies"][0]["probabilities"]["target"]["sample_size"], 0)
        self.assertIn("5m", report["timeframes"])
        self.assertIn("strategy confirmed", alert["message"])
        self.assertIn("Hypothetical scenarios", render(report, self.config))
        next_report, next_alert = self.poll(self.stamp + 15)
        self.assertEqual(next_report["candle"], report["candle"])
        self.assertIsNone(next_alert)
        self.assertEqual(sum(method == "history" for method, _ in self.api.calls), 2)
        self.api.down = True
        disconnected, disconnect_alert = self.poll(self.stamp + 60)
        self.assertEqual(disconnected["quality"], "disconnected")
        self.assertIn("SQLite", disconnected["source"])
        self.assertNotEqual(disconnected["strategies"][0]["state"], "strategy confirmed")
        self.assertEqual(disconnect_alert["kind"], "disconnected")
        self.api.down = False
        recovered, _ = self.poll(self.stamp + 61)
        self.assertEqual(recovered["quality"], "recent completed bars")
        self.assertEqual(recovered["chart"]["facts"]["close"], 201)
        with closing(evidence.connect(self.path)) as db:
            self.assertEqual(len([x for x in evidence.history(db, report["watch"]) if x["kind"] == "target"]), 1)

    def test_stale_disabled_outside_schedule_and_no_strategy(self):
        report, _ = self.poll(self.stamp + 60)
        self.assertEqual(report["quality"], "stale")
        self.api.calls.clear()
        closed, alert = self.poll(OPEN - 60)
        self.assertEqual(closed["quality"], "scheduled closed")
        self.assertIsNone(alert)
        self.config["enabled"] = False
        self.assertEqual(self.poll(), (None, None))
        self.assertEqual(self.api.calls, [])
        self.config.update(enabled=True, strategies=[])
        report, _ = self.poll()
        self.assertEqual(report["strategies"], [])

    def test_missing_previous_bar_cannot_confirm_and_user_feedback_persists(self):
        self.api.rows.pop(-2)
        self.api.rows[-1][1:] = [102, 105, 101, 104, 180]
        report, _ = self.poll()
        self.assertEqual(report["quality"], "stale")
        self.assertNotEqual(report["strategies"][0]["state"], "strategy confirmed")
        with closing(evidence.connect(self.path)) as db, db:
            evidence.correct(db, report, "data mismatch", self.stamp)
            evidence.correct(db, report, "data mismatch", self.stamp + 1)
        with closing(evidence.connect(self.path)) as db:
            self.assertEqual(evidence.correction_history(db, report["watch"]), [
                {"candle": report["candle"], "kind": "data mismatch", "recorded": self.stamp},
            ])

    def test_false_breakout_resolves_against_frozen_boundary(self):
        self.api.rows[-1][1:] = [102, 108, 101, 105, 200]
        report, _ = self.poll()
        self.assertIsNone(report["false_breakout_probability"]["probability"])
        self.api.rows.append([OPEN+35*60, 105, 106, 100, 103, 200])
        resolved, _ = self.poll(self.stamp+60)
        prediction = next(row for row in resolved["history"] if row["kind"] == "false_breakout")
        self.assertEqual(prediction["outcome"], 1)
        self.assertEqual(prediction["disposition"], "failed breakout")

    def test_reference_and_event_timestamp_provenance(self):
        path = self.path.parent / "events.json"
        path.write_text(json.dumps([
            {"kind": "economic event", "title": "Verified by fixture", "source": "fixture release",
             "event_at": self.stamp+3600, "known_at": self.stamp-60},
            {"kind": "news", "title": "From the future", "source": "fixture",
             "event_at": self.stamp+600, "known_at": self.stamp+600},
        ]))
        self.config.update(information_file="events.json",
                           news_feeds=["https://example.com/feed.xml"],
                           reference_instruments=[{"provider": "frankfurter", "base": "EUR", "currency": "INR"}])
        feed = {"status": "ok", "feed_url": "https://example.com/feed.xml", "posts": [
            {"published": hhmm(self.stamp-60).isoformat(), "title": "Dated bulletin"},
            {"published": hhmm(self.stamp+60).isoformat(), "title": "Future bulletin"},
            {"published": "", "title": "Undated bulletin"},
        ]}
        with patch.object(monitor, "user_file", return_value=path), patch.object(monitor, "reference_snapshot") as ref, \
             patch.object(monitor.rss_feeds, "run", return_value=feed) as news:
            ref.return_value = {"observations": [{"symbol": "EUR/INR", "freshness": "date_only"}]}
            report, _ = self.poll()
            self.poll(self.stamp + 15)
        ref.assert_called_once()
        news.assert_called_once()
        self.assertEqual([item["title"] for item in report["information"]["news_items"]], ["Dated bulletin"])
        self.assertEqual(len(report["information"]["events"]), 1)
        self.assertEqual(report["information"]["reference_data"]["observations"][0]["freshness"], "date_only")

    def test_read_only_market_snapshots_and_hypothetical(self):
        self.config.update(depth=True, option={"underlying": SYMBOL, "symbol": "NSE:SBIN26DEC100CE",
                                               "expiry": OPEN + 10*86400})
        report, _ = self.poll()
        auxiliary = report["auxiliary"]
        self.assertAlmostEqual(auxiliary["quotes"][SYMBOL]["spread"], .2)
        self.assertEqual(auxiliary["depth"]["bids"], [[102.9, 3.0]])
        self.assertEqual(auxiliary["option_chain"]["selected"]["oi_day_change"], 20)
        projection = what_if(report, self.config, {"close": 105, "relative_volume": 1.5})
        self.assertEqual(projection["type"], "hypothetical")
        self.assertEqual(projection["strategies"][0]["state"], "strategy confirmed")
        self.assertEqual(report["chart"]["facts"]["close"], 102)

    def test_formation_and_outcome_remain_separate(self):
        self.api.rows[-1][1:] = [102, 105, 101, 104, 100]
        report, _ = self.poll()
        self.assertEqual(report["strategies"][0]["state"], "developing setup")
        self.api.rows.append([OPEN+35*60, 104, 107, 102, 105, 200])
        confirmed, _ = self.poll(self.stamp + 60)
        self.assertEqual(confirmed["strategies"][0]["state"], "strategy confirmed")
        self.api.rows += [[OPEN+36*60, 105, 126, 101, 124, 110],
                          [OPEN+37*60, 105, 126, 101, 124, 110]]
        result, _ = self.poll(self.stamp + 3*60)
        self.assertEqual(result["strategies"][0]["state"], "outcome recorded")
        self.assertEqual({row["kind"]: row["outcome"] for row in result["history"] if row["kind"] != "false_breakout"}, {"formation": 1, "target": 1})


class ProbabilityTests(unittest.TestCase):
    def test_conditional_counts_cutoff_and_calibration(self):
        with TemporaryDirectory() as loc, closing(evidence.connect(Path(loc) / "events")) as db, db:
            for i in range(35):
                payload = json.dumps({"rr": 2, "probability": .6, "disposition": "target" if i % 2 else "stop"})
                db.execute("INSERT INTO trading_predictions VALUES(?,?,?,?,?,?,?,?,?,?,?,?)", (
                    "w", "v", SYMBOL, "1m", "up/high", "target", i, i+1, payload, 110+i, i % 2, "target" if i % 2 else "stop"))
            unavailable = evidence.estimate(db, "w", "v", "up/high", "target", 125, 10, "1m", 6)
            self.assertIsNone(unavailable["probability"])
            state = evidence.estimate(db, "w", "v", "up/high", "target", 300, 10, "1m", 6)
            self.assertAlmostEqual(state["probability"], 17/35)
            self.assertAlmostEqual(state["posterior_mean"], 18/37)
            self.assertLess(state["uncertainty_95"][0], state["probability"])
            self.assertAlmostEqual(state["calibration"]["brier_score"], (17*.4**2 + 18*.6**2)/35)
            self.assertIsNone(evidence.estimate(db, "w", "v", "up/low", "target", 300, 10, "1m", 5)["probability"])

    def test_intrabar_ambiguity_gap_and_pre_issue_bar(self):
        forecast = {"candle": OPEN, "side": "long", "stop": 100, "target": 125, "horizon": 2, "timeframe": "1m"}
        self.assertEqual(decide_outcome([[OPEN, 105, 126, 99, 102, 100]], forecast), ("ambiguous", None))
        self.assertEqual(decide_outcome([[OPEN + 60, 105, 126, 101, 102, 100]], forecast), ("coverage gap", None))
        skip = {**forecast, "first_bar": OPEN + 60}
        self.assertEqual(decide_outcome([[OPEN, 105, 126, 101, 120, 100]], skip), (None, None))

    def test_replay_uses_only_completed_candles_and_chronological_holdout(self):
        rows = bars(150, OPEN - 60*30)
        for i in range(25, 148, 3):
            rows[i][1:] = [104, 108, 101, 106, 200]
            rows[i+1][1:] = [106, 127, 102, 120, 100]
            rows[i+2][1:] = [102, 103, 101, 102, 100]
        result = evidence.replay(rows, {**COMBO, "outcome_bars": 1}, "1m", rows[-1][0], source="synthetic fixture")
        self.assertEqual(result["bars"], 149)
        self.assertGreater(result["target_before_stop"]["resolved"], 10)
        self.assertEqual(result["strategy_version"], evidence.replay(rows, {**COMBO, "outcome_bars": 1},
                         "1m", rows[-1][0]-60, source="synthetic fixture")["strategy_version"])


class SchedulingTests(unittest.IsolatedAsyncioTestCase):
    async def test_background_worker_reads_enabled_config_and_delivers_only_active_revision(self):
        from main import SierraLive

        ui = Mock()
        owner = Mock(ui=ui)
        owner._deliver_trading_intelligence = unittest.mock.AsyncMock()
        config = {**monitor.DEFAULTS, "enabled": True}
        with patch.object(monitor, "load", side_effect=[config, {**config, "enabled": False}]), \
             patch.object(monitor, "poll", return_value=({"quality": "recent completed bars"}, {"kind": "test"})) as poll, \
             patch("main.get_low_power_mode", return_value=False), \
             patch("main.asyncio.sleep", side_effect=asyncio.CancelledError()):
            with self.assertRaises(asyncio.CancelledError):
                await SierraLive._run_trading_intelligence(owner)
        poll.assert_called_once_with(config)
        ui.refresh_trading_intelligence.assert_not_called()
        owner._deliver_trading_intelligence.assert_not_awaited()


class PrivacyAndPolicyTests(unittest.TestCase):
    def tearDown(self):
        access.set_from_dashboard(False)

    def test_permission_cannot_be_enabled_by_inspection_and_revocation_discards_result(self):
        access.set_from_dashboard(False)
        capture = Mock(return_value=(b"screen", "image/png"))
        with self.assertRaises(ScreenCaptureBlocked):
            inspect(None, ticket=None, capture=capture, run_ocr=Mock())
        capture.assert_not_called()
        access.set_from_dashboard(True)
        def revoking_ocr(_):
            access.set_from_dashboard(False)
            return ""
        with self.assertRaises(ScreenCaptureBlocked):
            inspect(None, ticket=access.ticket(), capture=capture, run_ocr=revoking_ocr)

    def test_ocr_comparison_checks_closed_stamp_and_matching_instrument(self):
        tsv = "page_num\tblock_num\tpar_num\tline_num\tconf\ttext\n"
        for index, label in enumerate((SYMBOL, "Timeframe: 1m", "Candlestick", "VWAP",
                                       f"Bar closed UTC epoch: {OPEN}", "Closed close: 99.00")):
            tsv += f"1\t1\t1\t{index}\t93\t{label}\n"
        result = labels(tsv)
        report = {"symbol": SYMBOL, "timeframe": "1m", "candle": OPEN, "chart": {"facts": {"close": 102}}}
        self.assertEqual(result["chart_type"]["value"], "candlestick")
        self.assertEqual(result["indicators"], ["VWAP"])
        self.assertEqual(reconcile(result, report)[0]["field"], "completed close")
        self.assertEqual(reconcile(result, {**report, "candle": OPEN+60}), [])
        self.assertEqual(reconcile(result, {**report, "symbol": "NSE:NIFTY50-INDEX"})[0]["field"], "symbol")

    def test_alert_preferences_and_language(self):
        self.assertTrue(monitor.delivery_allowed({}, 1000, quiet_hours=False, proactive=True))
        self.assertFalse(monitor.delivery_allowed({"focus_mode": True}, 1000, quiet_hours=False, proactive=True))
        self.assertFalse(monitor.delivery_allowed({}, 1000, quiet_hours=True, proactive=True))
        self.assertFalse(monitor.delivery_allowed({}, 1000, quiet_hours=False, proactive=False))
        self.assertIn("confirmation", monitor.announcement({"kind": "a/confirmation pending"}, "hinglish"))
        self.assertIn("सर", monitor.announcement({"kind": "a/confirmation pending"}, "hindi"))

    def test_dispatch_and_broker_data_allowlist(self):
        for name in ("browser_control", "computer_control", "dev_agent", "code_helper", "workflow_run", "sample_mcp"):
            self.assertEqual(denial(name, {}, "place a live order on FYERS", plugin=name == "sample_mcp"), DENIED)
            encoded = base64.b64encode(b"place order on FYERS").decode()
            self.assertEqual(denial(name, {"nested": [{"instruction": encoded}]}), DENIED)
        self.assertIsNone(denial("trading_intelligence", {"operation": "assessment"}, "trading analysis"))
        with patch("core.trading_alerts.requests.get") as http:
            with self.assertRaises(AlertUnavailable):
                FyersMarketData(session=("example", "example"))._get("orders", {})
            http.assert_not_called()
        self.assertIn("Choose", action.run({"operation": "place_order"}))


if __name__ == "__main__":
    unittest.main()
