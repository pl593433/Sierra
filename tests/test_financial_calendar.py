from datetime import date, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from core.financial_alignment import align_observations
from core.financial_calendar import SessionCalendar, load_calendar
from core.financial_history import IST, _write_revisions, daily
from core.financial_policy import child_execution_environment
from core.financial_targets import browser_control_reason


def schedule(**overrides):
    return {
        "exchange":"XNYS", "segment":"cash", "timezone":"America/New_York",
        "source":"synthetic explicit sessions fixture", "covered_from":"2024-03-08",
        "covered_through":"2024-03-11",
        "sessions":[["2024-03-08","2024-03-08T09:30:00-05:00","2024-03-08T16:00:00-05:00"],
                    ["2024-03-11","2024-03-11T09:30:00-04:00","2024-03-11T13:00:00-04:00"]],
        **overrides,
    }


def series(name, rows):
    return {"name":name, "source":"synthetic", "unit":"USD",
            "observations":[{"period_at":a,"known_at":b,"value":v} for a,b,v in rows]}


class CalendarTests(unittest.TestCase):
    def test_dst_early_close_and_unknown_coverage(self):
        cal = SessionCalendar(schedule())
        self.assertEqual(cal.inspect("2024-03-08T14:30:00Z")["status"],"scheduled_open")
        self.assertEqual(cal.inspect("2024-03-09T13:45:00Z")["status"],"scheduled_closed")
        self.assertEqual(cal.inspect("2024-03-11T14:00:00Z")["status"],"scheduled_open")
        self.assertEqual(cal.inspect("2024-03-11T17:00:00Z")["status"],"outside_session_hours")
        self.assertEqual(cal.inspect("2024-03-12T14:00:00Z")["status"],"coverage_unknown")

    def test_missing_and_extra_are_only_assessed_inside_coverage(self):
        cal = SessionCalendar(schedule())
        days = [date(2024,3,7),date(2024,3,8),date(2024,3,9)]
        result = cal.coverage(days,date(2024,3,7),date(2024,3,11))
        self.assertEqual(result["missing_sessions_in_coverage"],["2024-03-11"])
        self.assertEqual(result["unexpected_dates_in_coverage"],["2024-03-09"])
        self.assertEqual(result["observations_outside_coverage"],["2024-03-07"])
        self.assertFalse(result["full_requested_range_covered"])

    def test_reject_naive_and_duplicate_sessions(self):
        for rows in ([["2024-03-08","2024-03-08T09:30:00","2024-03-08T16:00:00-05:00"]],
                    [["2024-03-08","2024-03-08T09:30:00-05:00","2024-03-08T16:00:00-05:00"]] * 2):
            with self.assertRaises(ValueError):
                SessionCalendar(schedule(sessions=rows))
        with patch("core.financial_calendar.user_file") as read:
            with self.assertRaises(ValueError):
                load_calendar("config.env")
            read.assert_not_called()

    def test_history_compares_against_matching_cash_calendar(self):
        stamp=int(datetime(2024,3,8,tzinfo=IST).timestamp())
        cal=SessionCalendar(schedule(exchange="NSE",timezone="Asia/Kolkata",
            sessions=[["2024-03-08","2024-03-08T09:15:00+05:30","2024-03-08T15:30:00+05:30"],
                      ["2024-03-11","2024-03-11T09:15:00+05:30","2024-03-11T15:30:00+05:30"]]))
        with TemporaryDirectory() as folder, patch("core.financial_history.load_calendar",return_value=cal):
            path=Path(folder)/"history.sqlite"
            _write_revisions(path,"NSE:NIFTY50-INDEX",[(stamp,100,110,90,105,11)])
            response=daily("Nifty","2024-03-08","2024-03-11",calendar_file="fixture.json",db_path=path)
            self.assertEqual(response["coverage"]["missing_sessions_in_coverage"],["2024-03-11"])


class AlignmentTests(unittest.TestCase):
    def test_points_are_vintage_correct_with_no_forward_fill(self):
        day="2024-03-08T00:00:00Z"; later="2024-03-09T00:00:00Z"; revision="2024-03-10T00:00:00Z"
        inputs=[series("A",[(day,day,10),(day,revision,99),(later,later,13)]),
                series("B",[(day,day,20)])]
        result=align_observations(inputs,later)
        self.assertEqual(result["observations"][0]["values"],[10,20])
        self.assertEqual(result["series"][0]["unpaired_eligible_periods"],1)
        self.assertEqual(align_observations(inputs,revision)["observations"][0]["values"],[99,20])

    def test_contradictory_same_vintage_does_not_silently_override(self):
        day="2024-03-08T00:00:00Z"
        with self.assertRaisesRegex(ValueError,"Conflicting"):
            align_observations([series("A",[(day,day,1),(day,day,2)]),series("B",[(day,day,1)])],day)


class ExecutionBoundaryTests(unittest.TestCase):
    def test_masked_link_or_form_broker_destination_is_rejected(self):
        values={"url":"https://example.org/home","label":"Next"}
        self.assertIsNone(browser_control_reason({**values,"destination":"/next"}))
        for name in ("href","destination"):
            self.assertIsNotNone(browser_control_reason({**values,name:"//trade.fyers.in/submit"}))
        self.assertIsNotNone(browser_control_reason({**values,"href":"javascript:void(0)"}))

    def test_child_does_not_inherit_recognized_broker_environment(self):
        original={"PATH":"/bin","SIERRA_FYERS_ACCESS_TOKEN":"fixture","Binance_API_KEY":"fixture","LANG":"en"}
        self.assertEqual(child_execution_environment(original),{"PATH":"/bin","LANG":"en"})
        self.assertIn("SIERRA_FYERS_ACCESS_TOKEN",original)
