from datetime import date
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from actions.financial_history import run
from core.financial_calendar import SessionCalendar
from core.financial_corporate_actions import adjust_supplied


def fixture():
    instrument = {"instrument_id": "fixture-equity", "symbol": "EXAMPLE", "exchange": "NSE",
                  "currency": "INR", "timezone": "Asia/Kolkata"}
    bars = [dict(session_date=day, known_at=f"{day}T15:30:00+05:30", open=price, high=price,
                 low=price, close=price, volume=volume)
            for day, price, volume in [("2024-06-03", 100, 1_000), ("2024-06-04", 49, 2_500),
                                       ("2024-06-05", 50, 2_200)]]
    events = [dict(event_id=event_id, ex_date="2024-06-04", known_at="2024-06-03T10:00:00Z",
                   type=event_type, status="active", value=value, source="fixture notice")
              for event_id, event_type, value in [("S", "split", 2), ("D", "cash_dividend", 1)]]
    log = {key: instrument[key] for key in ("instrument_id", "symbol", "exchange", "currency")}
    log.update(source="synthetic event log", covered_from="2024-06-03", covered_through="2024-06-05",
               coverage_known_at="2024-06-01T00:00:00Z", events=events)
    return dict(instrument=instrument, bars=bars, raw_source="synthetic raw bars",
                bar_price_basis="unadjusted", action_log=log, as_of="2024-06-06T00:00:00Z")


class CorporateActionTests(unittest.TestCase):
    def test_split_and_same_day_cash_are_separate_from_raw(self):
        result = adjust_supplied(**fixture())
        first, ex_day, last = result["bars"]
        self.assertEqual(first["raw_ohlc"][-1], 100)
        self.assertEqual(first["split_adjusted_ohlc"][-1], 50)
        self.assertEqual(first["split_adjusted_volume"], 2_000)
        self.assertAlmostEqual(ex_day["raw_price_return"], -.51)
        self.assertAlmostEqual(ex_day["split_adjusted_price_return"], -.02)
        self.assertAlmostEqual(ex_day["cash_total_return"], 0)
        self.assertAlmostEqual(last["gross_cash_total_return_index"], 100 * 50 / 49)
        self.assertEqual(len(result["applied_events"]), 2)

    def test_cutoff_and_later_cancellation(self):
        args = fixture()
        events = args["action_log"]["events"]
        events.append({**events[1], "status": "cancelled", "value": 0, "known_at": "2024-06-06T12:00:00Z"})
        args["bars"].append({**args["bars"][1], "close": 48, "low": 48, "known_at": "2024-06-07T10:00:00Z"})
        self.assertAlmostEqual(adjust_supplied(**args)["bars"][1]["cash_total_return"], 0)
        args["as_of"] = "2024-06-08T00:00:00Z"
        result = adjust_supplied(**args)
        self.assertAlmostEqual(result["bars"][1]["cash_total_return"], -.04)
        self.assertEqual([event["event_id"] for event in result["applied_events"]], ["S"])

    def test_coverage_identity_and_ex_date_gaps_fail(self):
        for key, value in (("currency", "USD"), ("coverage_known_at", "2024-06-07T00:00:00Z")):
            with self.subTest(field=key):
                args = fixture()
                args["action_log"][key] = value
                with self.assertRaises(ValueError):
                    adjust_supplied(**args)
        args = fixture()
        del args["bars"][1]
        with self.assertRaisesRegex(ValueError, "ex-date lacks a raw candle"):
            adjust_supplied(**args)

    def test_duplicate_revisions_and_bar_availability(self):
        args = fixture()
        args["bars"][1]["known_at"] = "2024-06-04T10:00:00+05:30"
        calendar = SessionCalendar({"exchange": "NSE", "segment": "cash", "timezone": "Asia/Kolkata",
            "source": "test sessions", "covered_from": "2024-06-03", "covered_through": "2024-06-05",
            "sessions": [[date(2024, 6, d).isoformat(), f"2024-06-0{d}T09:00:00+05:30",
                          f"2024-06-0{d}T15:30:00+05:30"] for d in (3, 4, 5)]})
        with self.assertRaisesRegex(ValueError, "precedes its scheduled session close"):
            adjust_supplied(**args, calendar=calendar)
        args = fixture()
        args["bars"].append({**args["bars"][0], "volume": 750})
        with self.assertRaisesRegex(ValueError, "Conflicting bar data"):
            adjust_supplied(**args)

    def test_action_lookup_for_supplied_json_file(self):
        args = fixture()
        cutoff = args.pop("as_of")
        with TemporaryDirectory() as folder:
            path = Path(folder) / "supplied.json"
            path.write_text(json.dumps(args))
            with patch("actions.financial_history.user_file", return_value=path) as locate:
                result = json.loads(run({"operation": "adjust_supplied", "as_of": cutoff, "inputs_file": "supplied.json"}))
            locate.assert_called_once_with("supplied.json")
        self.assertEqual(len(result["bars"]), 3)
