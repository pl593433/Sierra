from datetime import datetime, timedelta, timezone
import unittest

from core.financial_feature_panel import build_feature_panel


_START = datetime(2024, 1, 1, tzinfo=timezone.utc)


def at(days=0, hours=0):
    return (_START + timedelta(days=days, hours=hours)).isoformat()


def member(name, start=0, known=0, end=None):
    return {"instrument": name, "effective_from": at(start), "known_at": at(known),
            "effective_until": at(end) if end is not None else None}


def feature(name="factor", unit="USD", **options):
    return {"feature": name, "unit": unit, **options}


def point(name, value, observed=0, known=0, spec="factor", unit="USD", source=None):
    return {"instrument": name, "feature": spec, "observed_at": at(observed), "known_at": at(known),
            "unit": unit, "value": value, "source": source}


def label(name, value, origin=1, target=2, known=3):
    return {"instrument": name, "label": "forward_return", "origin_at": at(origin),
            "target_at": at(target), "known_at": at(known), "unit": "decimal_return", "value": value}


class FeaturePanelTests(unittest.TestCase):
    def test_membership_exit_is_unapplied_until_known_and_revision_does_not_backfill(self):
        members = [member("A"), member("A", known=3, end=2), member("B", start=1, known=2), member("C")]
        points = [point("A", 10), point("A", 99, known=2, source="corrected"), point("A", 12, 1, 1),
                  point("B", 5, 1, 1)]
        panel = build_feature_panel([at(1),at(2),at(3)],members,points,[feature()])["panel"]
        groups = {}
        for row in panel:
            groups.setdefault(row["as_of"],{})[row["instrument"]] = row
        one, two, three = (groups[(_START+timedelta(days=n)).isoformat(timespec="microseconds")]
                           for n in (1,2,3))
        self.assertEqual(set(one),{"A","C"})
        self.assertEqual(set(two),{"A","B","C"})
        self.assertEqual(set(three),{"B","C"})
        self.assertEqual(two["A"]["features"][0]["value"],12)
        self.assertEqual(two["C"]["features"][0]["status"],"no_observation")

    def test_as_of_revision_and_explicit_missing_never_fall_back(self):
        observations = [point("A",10),point("A",15,known=1),point("A",None,known=2,source="withdrawn")]
        panel = build_feature_panel([at(0),at(1),at(2)],[member("A")],observations,[feature()])["panel"]
        cells = [row["features"][0] for row in panel]
        self.assertEqual([cell["value"] for cell in cells],[10,15,None])
        self.assertEqual(cells[-1]["source"],"withdrawn")
        self.assertEqual(cells[-1]["status"],"explicit_missing")
        missing = build_feature_panel([at(2)],[member("A")],[point("A",10)],
                                      [feature(max_age_seconds=1)])["panel"][0]["features"][0]
        self.assertIsNone(missing["value"])
        self.assertEqual(missing["status"],"stale")

    def test_rank_ties_and_observation_dates(self):
        names = ["A","B","C","D","E"]
        result = build_feature_panel([at(2)],[member(n) for n in names],
                                    [point(n,value,day,day) for n,value,day in
                                     zip(names,[10,10,30,25,-4],[1,1,1,2,0])],
                                    [feature(transform="rank")])
        cells = {row["instrument"]:row["features"][0] for row in result["panel"]}
        self.assertEqual([cells[k]["value"] for k in ("A","B","C")],[.25,.25,1])
        self.assertEqual((cells["A"]["unit"], cells["A"]["raw_unit"]), ("dimensionless","USD"))
        self.assertEqual(cells["A"]["comparison_date_utc"],"2024-01-02")
        self.assertEqual(cells["A"]["comparison_count"],3)
        self.assertIsNone(cells["D"]["value"])
        self.assertEqual(cells["D"]["status"],"insufficient_comparable_observations")
        self.assertIsNone(cells["E"]["value"])

    def test_zscore_handles_large_values_and_constant_groups(self):
        population = [member("A"), member("B"), member("C")]
        panel = build_feature_panel([at()],population,[point("A",-1e308),point("B",0),point("C",1e308)],
                                    [feature(transform="zscore")])["panel"]
        values = [row["features"][0]["value"] for row in panel]
        self.assertAlmostEqual(sum(values),0)
        self.assertAlmostEqual(sum(n*n for n in values)/3,1)
        constant = build_feature_panel([at()],population,[point(n,1e308) for n in ("A","B","C")],
                                      [feature(transform="zscore")])["panel"]
        self.assertTrue(all(row["features"][0]["status"]=="constant_comparable_observations" for row in constant))
        self.assertTrue(all(row["features"][0]["value"] is None for row in constant))

    def test_winsorization_has_explicit_tail_and_declared_units(self):
        result = build_feature_panel([at()],[member(n) for n in ("A","B","C","D")],
                                    [point(n,v) for n,v in zip(("A","B","C","D"),(-100,1,2,100))],
                                    [feature(transform="winsorize",winsor_tail=.25)])
        cells = [row["features"][0] for row in result["panel"]]
        self.assertAlmostEqual(cells[0]["value"],-24.25)
        self.assertAlmostEqual(cells[-1]["value"],26.5)
        self.assertEqual(cells[0]["raw_value"],-100)
        with self.assertRaisesRegex(ValueError,"exact unit"):
            build_feature_panel([at()],[member("A")],[point("A",3,unit="INR")],
                                [feature(transform="zscore")])

    def test_label_cutoff_and_eligibility_never_affect_features(self):
        members = [member("A"),member("B",start=0,known=2)]
        points = [point("A",4),point("B",2)]
        left = build_feature_panel([at(1)],members,points,[feature()])
        rows = [label("A",.1),label("A",.2,known=5),label("B",.7)]
        early = build_feature_panel([at(1)],members,points,[feature()],rows,at(2))
        mid = build_feature_panel([at(1)],members,points,[feature()],rows,at(3))
        late = build_feature_panel([at(1)],members,points,[feature()],rows,at(6))
        self.assertEqual(early["forward_labels"],[])
        self.assertEqual([r["value"] for r in mid["forward_labels"]],[.1])
        self.assertEqual([r["value"] for r in late["forward_labels"]],[.2])
        self.assertEqual(early["panel"],left["panel"])
        self.assertEqual(late["panel"],left["panel"])

    def test_rejects_leakage_conflicts_and_ambiguous_membership(self):
        with self.assertRaisesRegex(ValueError,"cannot become known"):
            build_feature_panel([at(2)],[member("A")],[point("A",1,1,0)],[feature()])
        with self.assertRaisesRegex(ValueError,"Conflicting feature revisions"):
            build_feature_panel([at()],[member("A")],[point("A",1),point("A",2)],[feature()])
        with self.assertRaisesRegex(ValueError,"Overlapping"):
            build_feature_panel([at(2)],[member("A"), member("A",start=1)],[point("A",1)],[feature()])
        with self.assertRaisesRegex(ValueError,"origin < target"):
            build_feature_panel([at(1)],[member("A")],[point("A",1)],[feature()],
                                [label("A",.1,target=3,known=2)],at(4))

    def test_closed_interval_and_equal_bound_retraction(self):
        members = [member("A",end=1),member("B"),member("B",known=1,end=0)]
        panel = build_feature_panel([at(),at(1)],members,[point("A",1)],[feature()])["panel"]
        self.assertEqual([row["instrument"] for row in panel],["A","B"])

    def test_timezone_alignment_and_increasing_cutoffs(self):
        equivalent = "2024-01-01T05:30:00+05:30"
        with self.assertRaisesRegex(ValueError,"strictly increase"):
            build_feature_panel([at(),equivalent],[member("A")],[point("A",1)],[feature()])
        p = build_feature_panel([equivalent],[member("A")],[point("A",2)],[feature()])["panel"]
        self.assertEqual(p[0]["features"][0]["value"],2)
