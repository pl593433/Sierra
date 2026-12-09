import json
import unittest
from actions.financial_microstructure import TOOL
from core.financial_microstructure import depth_snapshot,replay_depth,trade_flow


class MicrostructureTests(unittest.TestCase):
    def test_depth_and_partial_hypothetical_walk(self):
        result=depth_snapshot([[99,5],[98,10]],[[101,2],[102,3]],simulation_side="buy",quantity=8)
        self.assertAlmostEqual(result["displayed_depth_imbalance"],.5)
        self.assertEqual(result["hypothetical_walk"]["unfilled_quantity"],3)
        self.assertAlmostEqual(result["hypothetical_walk"]["weighted_price"],101.6)

    def test_replay_gap_duplicate_and_cross_are_rejected(self):
        bids,asks=[[99,5]],[[101,2]]
        events=[{"sequence":9,"utc_ms":90,"changes":[["ask",101,0],["ask",103,4]]}]
        self.assertEqual(replay_depth(bids,asks,8,events)["book"]["asks"],[[103,4]])
        with self.assertRaisesRegex(ValueError,"contiguous"):
            replay_depth(bids,asks,7,events)
        with self.assertRaisesRegex(ValueError,"crossed"):
            replay_depth(bids,asks,8,[{**events[0],"changes":[["bid",104,1]]}])

    def test_strictly_prior_quote_and_retrospective_spreads(self):
        quotes=[[100,99,101],[120,100,102],[175,103,105],[240,105,107]]
        results=trade_flow([[100,101,2],[120,101,3],[130,100,5],[140,101,1,"buy"]],quotes,
                           horizon_ms=40,price_bin=1)
        self.assertEqual(results["buy_quantity"],4)
        self.assertEqual(results["sell_quantity"],5)
        self.assertEqual(results["unknown_quantity"],2)
        self.assertEqual(results["signed_volume_delta"],-1)
        self.assertAlmostEqual(results["effective_spread"],16/9)
        self.assertAlmostEqual(results["retrospective_realized_spread"],12/9)

    def test_stale_default_and_action_objects(self):
        fn=TOOL["handler"]
        response=json.loads(fn({"operation":"trade_flow","quotes":[[10,99,101]],"max_quote_age_ms":5,
            "trades":[{"utc_ms":50,"price":101,"quantity":2}]}))
        self.assertEqual(response["unknown_quantity"],2)
        self.assertIsNone(response["effective_spread"])
        self.assertIsNone(response["signed_volume_delta"])
