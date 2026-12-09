import unittest

from actions.financial_observations import run
from core.financial_instruments import resolve_metadata


class InstrumentMetadataTests(unittest.TestCase):
    def setUp(self):
        self.lookup = {"provider": "fixture", "exchange": "NSE", "symbol": "EXAMPLE"}
        self.record = {**self.lookup, "mapping_id": "listing-1", "instrument_id": "stable-1",
                       "asset_class": "equity", "currency": "INR", "source": "synthetic disclosure",
                       "effective_from": "2024-01-01", "known_at": "2023-12-31T12:00:00Z"}

    def test_future_mapping_correction_is_excluded(self):
        corrected = {**self.record, "instrument_id": "stable-2", "known_at": "2024-06-02T12:00:00Z"}
        args = dict(lookup=self.lookup, records=[corrected, self.record], effective_date="2024-06-01")
        self.assertEqual(resolve_metadata(**args, as_of="2024-06-01T12:00:00Z")["metadata"]["instrument_id"], "stable-1")
        result = run(dict(operation="resolve_metadata", **args, as_of="2024-06-03T12:00:00Z"))
        self.assertEqual(result["metadata"]["instrument_id"], "stable-2")

    def test_exact_venue_and_overlapping_active_records(self):
        cutoff = "2024-06-01T12:00:00Z"
        second = {**self.record, "exchange": "BSE", "mapping_id": "listing-2"}
        result = resolve_metadata(self.lookup, [self.record, second], "2024-06-01", cutoff)
        self.assertEqual(result["metadata"]["exchange"], "NSE")
        with self.assertRaisesRegex(ValueError, "overlap"):
            resolve_metadata(self.lookup, [self.record, {**second, "exchange": "NSE"}], "2024-06-01", cutoff)

    def test_option_must_have_contract_terms_and_dates(self):
        record = {**self.record, "contract_type": "option", "expiry": "2024-06-02", "tick_size": .05,
                  "strike": 1_000, "option_type": "call", "contract_multiplier": 50}
        cutoff = "2024-06-03T12:00:00Z"
        result = resolve_metadata(self.lookup, [record], "2024-06-02", cutoff)
        self.assertEqual(result["metadata"]["contract_multiplier"], 50)
        result = resolve_metadata(self.lookup, [record], "2024-06-03", cutoff)
        self.assertEqual(result["status"], "unavailable_as_of")
        del record["strike"]
        with self.assertRaisesRegex(ValueError, "requires full contract terms"):
            resolve_metadata(self.lookup, [record], "2024-06-02", cutoff)
