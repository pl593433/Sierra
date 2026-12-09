from datetime import datetime, timedelta, timezone
import unittest

from core.financial_event_study import event_study

_START = datetime(2023, 10, 10, tzinfo=timezone.utc)


def at(hour):
    return (_START + timedelta(hours=hour)).isoformat()


def fixture(reactions=None, n=40):
    reactions = reactions or {}
    background = [-.02,.01,.005,-.01,.025,.002,-.005]
    return [{"period_start":at(i), "period_end":at(i+1), "known_at":at(i+1),
             "asset_return":.001+1.5*background[i%len(background)]+reactions.get(i,0),
             "benchmark_return":background[i%len(background)]} for i in range(n)]


def event(identifier, when, kind="earnings"):
    return {"event_id":identifier,"event_at":at(when),"kind":kind}


class EventStudyTests(unittest.TestCase):
    def test_market_model_uses_clean_fit_and_abnormal_return(self):
        rows = fixture({12:.05,13:-.02})
        result = event_study(rows,[event("report",12)],at(40),6,1,2,2)
        fit = result["events"][0]
        self.assertEqual(fit["status"],"evaluated")
        self.assertAlmostEqual(fit["alpha_per_period"],.001)
        self.assertAlmostEqual(fit["beta"],1.5)
        self.assertEqual(fit["fit_cutoff"], (_START+timedelta(hours=11)).isoformat(timespec="microseconds"))
        self.assertEqual([p["relative_period"] for p in fit["periods"]],[-1,0,1])
        self.assertAlmostEqual(fit["cumulative_abnormal_return"],.03)
        self.assertAlmostEqual(result["descriptive_average"]["mean_event_car"],.03)

    def test_fractional_event_excludes_straddling_interval(self):
        rows = fixture({12:.2,13:.04})
        fit = event_study(rows,[event("release",12.5,"economic_release")],at(40),6,1,2,2)["events"][0]
        self.assertEqual(fit["straddling_periods_omitted"],1)
        self.assertEqual(fit["anchor_period_start"], (_START+timedelta(hours=13)).isoformat(timespec="microseconds"))
        self.assertAlmostEqual(fit["cumulative_abnormal_return"],.04)

    def test_delay_or_future_knowledge_is_an_exclusion(self):
        rows = fixture()
        rows[5]["known_at"] = at(16)
        fit = event_study(rows,[event("report",12)],at(40),6,1,2,2)["events"][0]
        self.assertEqual(fit["status"],"estimation_not_known_at_fit_cutoff")
        fit = event_study(fixture(),[event("report",12)],at(13.5),6,1,2,2)["events"][0]
        self.assertEqual(fit["status"],"outcome_not_known_at_cutoff")
        fit = event_study(fixture(),[event("report",12)],at(11),6,1,2,2)["events"][0]
        self.assertEqual(fit["status"],"event_after_cutoff")

    def test_overlapping_event_windows_never_join_descriptive_summary(self):
        result = event_study(fixture(),[event("first",12),event("second",13)],at(40),6,0,2,1)
        self.assertEqual([r["status"] for r in result["events"]],["overlapping_event_windows"]*2)
        self.assertEqual(result["descriptive_average"]["evaluated_events"],0)

    def test_incomplete_earlier_event_cannot_contaminate_later_estimation(self):
        result = event_study(fixture(),[event("early",4),event("later",12)],at(40),6,0,2,1)
        self.assertEqual([r["status"] for r in result["events"]],
                         ["insufficient_window","estimation_overlaps_event_window"])

    def test_constant_benchmark_and_invalid_alignment(self):
        rows = fixture()
        for row in rows:
            row["benchmark_return"] = .01
        args = ([event("report",12)],at(40),6,1,2,2)
        self.assertEqual(event_study(rows,*args)["events"][0]["status"],"degenerate_baseline_or_numeric_range")
        self.assertEqual(event_study(rows,*args,adjustment="market_adjusted")["events"][0]["status"],"evaluated")
        rows[3]["period_start"] = at(2.5)
        with self.assertRaisesRegex(ValueError,"nonoverlapping"):
            event_study(rows,*args)

    def test_disjoint_events_have_descriptive_mean(self):
        value = event_study(fixture({12:.03,30:.05}),[event("first",12),event("second",30)],
                            at(40),6,0,2,1)
        aggregate = value["descriptive_average"]
        self.assertEqual(aggregate["evaluated_events"],2)
        self.assertAlmostEqual(aggregate["mean_event_car"],.04)
