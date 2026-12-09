import asyncio
import sqlite3
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

from actions.browser_control import _BrowserSession
from actions import computer_control
from core.financial_history import _write_revisions, daily
from core.financial_targets import MacInputTarget, browser_input_reason, native_input_reason


class TargetPolicyTests(unittest.TestCase):
    def test_known_broker_and_opaque_browser_destinations(self):
        for url in ("https://trade.fyers.in/order", "https://trade.fyers.in./", "about:blank", "file:///x"):
            self.assertIsNotNone(browser_input_reason(url), url)
        self.assertIsNone(browser_input_reason("https://wiki.example.org/guide"))
        self.assertIsNone(browser_input_reason("https://fyers.in.example.org/guide"))
        self.assertIsNotNone(browser_input_reason("https://example.org/", "Order entry"))

    def test_native_bundle_is_verified_not_display_name(self):
        self.assertIsNone(native_input_reason("com.apple.Notes", "Notes"))
        self.assertIsNotNone(native_input_reason("test.broker", "Notes"))
        self.assertIsNotNone(native_input_reason("com.apple.Notes", "FYERS trade ticket"))

    def test_raw_click_fails_if_destination_changes(self):
        first = MacInputTarget(1, "com.apple.Notes", 10)
        second = MacInputTarget(1, "com.apple.Notes", 11)
        with patch.object(computer_control, "_get_os", return_value="mac"), patch.object(
            computer_control, "mac_input_target", return_value=second,
        ), patch.object(computer_control, "pyautogui") as mouse, patch.object(computer_control, "_require_pyautogui"):
            with self.assertRaisesRegex(RuntimeError, "destination changed"):
                computer_control._click(20, 30, expected_target=first)
            mouse.click.assert_not_called()

    def test_mac_coordinates_cannot_hit_other_app(self):
        app = SimpleNamespace(processIdentifier=lambda: 1, bundleIdentifier=lambda:"com.apple.Notes",
                              localizedName=lambda:"Notes")
        workspace = SimpleNamespace(sharedWorkspace=lambda: SimpleNamespace(frontmostApplication=lambda:app))
        bounds = {"X":0,"Y":0,"Width":100,"Height":100}
        windows = [
            {"kCGWindowLayer":0,"kCGWindowOwnerPID":2,"kCGWindowNumber":2,
             "kCGWindowBounds":{**bounds,"Width":25},"kCGWindowName":"Other"},
            {"kCGWindowLayer":0,"kCGWindowOwnerPID":1,"kCGWindowNumber":3,"kCGWindowBounds":bounds},
        ]
        quartz = SimpleNamespace(CGWindowListCopyWindowInfo=Mock(return_value=windows),
                                 kCGWindowListOptionOnScreenOnly=1,kCGWindowListExcludeDesktopElements=2,kCGNullWindowID=0)
        from core.financial_targets import mac_input_target
        with patch.dict("sys.modules", {"Quartz":quartz,"AppKit":SimpleNamespace(NSWorkspace=workspace)}), patch(
            "core.financial_targets._verify_mac_control",
        ):
            with self.assertRaises(RuntimeError):
                mac_input_target((10,10))
            self.assertEqual(mac_input_target((50,10)).window,3)

    def test_browser_input_cannot_proceed_on_broker_page_or_after_navigation(self):
        async def verify():
            closed = Mock(return_value=False)
            page = SimpleNamespace(url="https://kite.zerodha.com/orders", is_closed=closed, title=AsyncMock(return_value="Orders"))
            with self.assertRaisesRegex(RuntimeError, "Financial"):
                await _BrowserSession._verify_input_page(page, page.url)
            page.url = "https://example.org/"
            async def navigate():
                page.url = "https://kite.zerodha.com/"
                return "Previous title"
            page.title.side_effect = navigate
            with self.assertRaisesRegex(RuntimeError, "changed"):
                await _BrowserSession._verify_input_page(page, page.url)
        asyncio.run(verify())


class RevisionTests(unittest.TestCase):
    def test_old_cache_migrates_and_cutoff_selects_original_version(self):
        from datetime import datetime
        from core.trading_alerts import IST
        ts = int(datetime(2024, 9, 9, tzinfo=IST).timestamp())
        symbol = "NSE:NIFTY50-INDEX"
        first = "2024-09-10T12:00:00+00:00"
        second = "2024-09-12T12:00:00.123456+00:00"
        with TemporaryDirectory() as folder:
            path = Path(folder) / "bars.sqlite3"
            with sqlite3.connect(path) as db:
                db.execute("CREATE TABLE candle (symbol,stamp,open,high,low,close,volume,ingested_at)")
                db.execute("INSERT INTO candle VALUES (?,?,?,?,?,?,?,?)", (symbol,ts,100,104,99,102,11,first))
            args = (symbol,"2024-09-09","2024-09-09")
            self.assertEqual(daily(*args,db_path=path)["candles"][0][4],102)
            changed = [(ts,100,104,99,103,11)]
            _write_revisions(path,symbol,changed,second)
            _write_revisions(path,symbol,changed,"2024-09-12T13:00:00+00:00")
            self.assertEqual(daily(*args, db_path=path)["candles"][0][4],103)
            self.assertEqual(daily(*args, db_path=path, as_of="2024-09-12T12:00:00.123455Z")["candles"][0][4],102)
            self.assertEqual(daily(*args, db_path=path, as_of=second)["candles"][0][-1],second)
            with self.assertRaisesRegex(ValueError,"timezone"):
                daily(*args,db_path=path,as_of="2024-09-12")


class FredVintageTests(unittest.TestCase):
    def test_explicit_vintage_forwarded_and_validated(self):
        from actions import fred
        date = "2020-07-29"
        meta = {"seriess": [{"id":"GDP","title":"GDP","units":"USD","frequency":"Quarterly"}]}
        observations = {"observations":[{"date":"2020-04-01","value":".","realtime_start":date,"realtime_end":date}]}
        with patch.object(fred,"get_token",return_value="fixture"), patch.object(fred,"_get",side_effect=[meta,observations]) as fetch:
            result = fred.lookup({"query":"GDP","as_of":date})
        self.assertEqual(result["as_of"],date)
        self.assertIsNone(result["observations"][0]["value"])
        self.assertTrue(all(c.kwargs["realtime_start"] == c.kwargs["realtime_end"] == date for c in fetch.call_args_list))
        observations["observations"][0]["realtime_start"] = "2020-07-30"
        with patch.object(fred,"get_token",return_value="fixture"), patch.object(fred,"_get",side_effect=[meta,observations]):
            self.assertEqual(fred.lookup({"query":"GDP","as_of":date})["status"],"error")
