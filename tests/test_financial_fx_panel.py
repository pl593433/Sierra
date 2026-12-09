import unittest

from core.financial_fx_panel import translate_panel

_T0 = 1_700_000_000


def asset(symbol, currency, hours, prices):
    return {"symbol": symbol, "currency": currency, "observations": [
        [_T0 + hour * 3600, price] for hour, price in zip(hours, prices)
    ]}


def fx(base, quote, entries):
    return {"base": base, "quote": quote, "observations": [
        [_T0 + observed * 3600, _T0 + available * 3600, rate]
        for observed, available, rate in entries
    ]}


def rows(result, index=0):
    return [dict(zip(result["columns"], row)) for row in result["assets"][index]["rows"]]


class DatedFXPanelTests(unittest.TestCase):
    def test_direct_attributes_local_currency_and_interaction(self):
        values = [asset("A", "USD", [1, 2], [100, 110])]
        rates = [fx("USD", "INR", [(0, 1, 80), (2, 2, 84)])]
        original, new = rows(translate_panel(values, rates, "INR"))
        self.assertEqual(original["translated_price"], 8000)
        self.assertAlmostEqual(new["translated_price"], 9240)
        self.assertAlmostEqual(new["local_simple_return"], .1)
        self.assertAlmostEqual(new["fx_simple_return"], .05)
        self.assertAlmostEqual(new["local_fx_interaction"], .005)
        self.assertAlmostEqual(new["translated_simple_return"], .155)

    def test_waits_for_availability_and_revisions_never_backfill(self):
        values = [asset("A", "GBP", [0, 1, 2, 3, 4, 5], [10] * 6)]
        rates = [fx("GBP", "USD", [(0, 1, 1.2), (2, 3, 1.4), (0, 4, 1.3), (2, 5, 1.5)])]
        converted = rows(translate_panel(values, rates, "USD"))
        self.assertEqual([row["fx_target_per_local"] for row in converted], [None, 1.2, 1.2, 1.4, 1.4, 1.5])
        self.assertEqual(converted[0]["fx_status"], "not_yet_available")
        self.assertIsNone(converted[1]["translated_simple_return"])
        self.assertEqual(converted[2]["fx_age_seconds"], 7200)
        self.assertEqual(converted[3]["fx_age_seconds"], 3600)
        self.assertNotEqual(converted[4]["fx_available_at_utc"], converted[5]["fx_available_at_utc"])

    def test_inverse_pair_and_identity_with_one_timestamp_grid(self):
        values = [asset("GB", "GBP", [1, 2], [50, 60]), asset("US", "USD", [1, 2], [10, 11])]
        rates = [fx("USD", "GBP", [(0, 0, .8)])]
        result = translate_panel(values, rates, "USD", recent=1)
        self.assertEqual(len(result["mark_times_utc"]), 1)
        self.assertEqual(result["assets"][0]["fx_direction"], "inverse")
        self.assertAlmostEqual(rows(result)[0]["translated_price"], 75)
        self.assertAlmostEqual(rows(result)[0]["translated_simple_return"], .2)
        self.assertEqual(rows(result, 1)[0]["fx_status"], "identity")
        self.assertAlmostEqual(rows(result, 1)[0]["translated_simple_return"], .1)

    def test_stale_fx_is_exposed_without_a_price_or_return_gap_bridge(self):
        values = [asset("A", "EUR", [1, 2, 3], [11, 12, 13])]
        converted = rows(translate_panel(values, [fx("EUR", "GBP", [(0, 0, .8), (3, 3, .9)])],
                                         "GBP", max_age_seconds=3600))
        self.assertEqual([row["fx_status"] for row in converted], ["available", "stale", "available"])
        self.assertEqual(converted[1]["fx_age_seconds"], 7200)
        self.assertIsNone(converted[1]["translated_price"])
        self.assertIsNone(converted[2]["translated_simple_return"])
        self.assertAlmostEqual(converted[2]["local_simple_return"], 13 / 12 - 1)
        self.assertEqual(rows(translate_panel(values, [], "GBP"))[0]["fx_status"], "missing_pair")

    def test_utc_epochs_and_explicit_offsets_align(self):
        values = [asset("A", "USD", [1, 2], [10, 11])]
        values[0]["observations"][0][0] = "2023-11-15T04:43:20+05:30"
        values[0]["observations"][1][0] = float(_T0 + 2 * 3600)
        twin = asset("B", "USD", [1, 2], [20, 22])
        result = translate_panel(values + [twin], [], "USD")
        self.assertEqual(result["mark_times_utc"][0], "2023-11-14T23:13:20+00:00")

    def test_bad_pair_and_unverified_time_rejected(self):
        values = [asset("A", "GBP", [1, 2], [10, 11])]
        with self.assertRaisesRegex(ValueError, "one direction"):
            translate_panel(values, [fx("USD", "GBP", [(0, 0, .8)]), fx("GBP", "USD", [(0, 0, 1.25)])], "USD")
        with self.assertRaisesRegex(ValueError, "earlier"):
            translate_panel(values, [fx("GBP", "USD", [(2, 1, 1.2)])], "USD")
        with self.assertRaisesRegex(ValueError, "Conflicting FX"):
            translate_panel(values, [fx("GBP", "USD", [(1, 1, 1.2), (1, 1, 1.3)])], "USD")
        with self.assertRaisesRegex(ValueError, "same mark"):
            translate_panel(values + [asset("B", "GBP", [2, 3], [10, 11])], [], "USD")
        values[0]["observations"][0][0] = "2020-01-01"
        with self.assertRaisesRegex(ValueError, "timezone-aware"):
            translate_panel(values, [], "USD")
