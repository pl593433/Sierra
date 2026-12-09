import unittest
from unittest.mock import patch
from actions import sec_edgar

params={"query":"123","operation":"concept","taxonomy":"us-gaap","tag":"Assets","unit":"USD",
        "period_end":"2024-03-31","as_of":"2024-06-10"}


def fact(filed, value, serial):
    return {"end":"2024-03-31","filed":filed,"accn":f"0000000123-24-{serial:06d}",
            "val":value,"form":"10-Q"}


def payload(*items):
    return {"cik":123,"taxonomy":"us-gaap","tag":"Assets","units":{"USD":list(items)}}


class EdgarConceptTests(unittest.TestCase):
    def test_future_filing_is_excluded(self):
        data = payload(fact("2024-05-01",100,1),fact("2024-07-01",200,2))
        with patch.object(sec_edgar,"_get",return_value=data) as get:
            result=sec_edgar.filings(params)
        self.assertEqual(result["value"],100)
        self.assertEqual(get.call_args.kwargs["max_bytes"],8_000_000)
        self.assertIn("/api/xbrl/companyconcept/CIK0000000123/us-gaap/Assets.json",get.call_args.args[0])

    def test_same_day_conflict_and_duration_do_not_get_silently_blended(self):
        data = payload(fact("2024-05-01",100,1),fact("2024-05-01",101,2))
        with patch.object(sec_edgar,"_get",return_value=data):
            result=sec_edgar.company_concept(params)
            duration=sec_edgar.company_concept({**params,"period_start":"2024-01-01"})
        self.assertEqual(result["status"],"ambiguous")
        self.assertIsNone(result["value"])
        self.assertEqual(duration["status"],"data_unavailable")
