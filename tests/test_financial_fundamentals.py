import unittest
from core.financial_fundamentals import comparable_multiples, profile


def fiscal(year, **values):
    return {"ticker":"X","currency":"INR","source":"synthetic","period_end":f"{year}-03-31",
            "published_at":f"{year}-06-01","begin_assets":100,"end_assets":100,
            "begin_equity":50,"end_equity":50,"sales":100,"cost_of_sales":50,"income":10,
            "operating_cash_flow":12,"long_term_debt":30,"current_assets":30,"current_liabilities":20,
            "issued_common_equity":False,**values}


class FundamentalsTests(unittest.TestCase):
    def test_f_score_and_ratios(self):
        current = fiscal(2024,sales=150,cost_of_sales=65,income=20,operating_cash_flow=24,
                         long_term_debt=20,current_assets=40,capital_expenditure=6,diluted_shares=10)
        result = profile(current,"2024-07-01",fiscal(2023))
        self.assertEqual(result["piotroski"]["score"],9)
        self.assertAlmostEqual(result["revenue_growth"],.5)
        self.assertEqual(result["ratios"]["free_cash_flow"],18)
        self.assertEqual(result["ratios"]["diluted_eps"],2)
        self.assertAlmostEqual(result["ratios"]["dupont"]["implied_roe"],.4)

    def test_available_as_of_and_unknown_inputs(self):
        with self.assertRaisesRegex(ValueError,"not publicly available"):
            profile(fiscal(2024),"2024-04-01")
        data=fiscal(2024)
        del data["current_liabilities"]
        result=profile(data,"2024-07-01",fiscal(2023))
        self.assertEqual(result["piotroski"]["status"],"data_unavailable")
        self.assertIsNone(result["ratios"]["working_capital"])

    def test_comparables_use_common_currency_quote_and_positive_denominators(self):
        row={"ticker":"X","currency":"INR","source":"synthetic","market_at":"2024-06-10",
             "published_at":"2024-06-01","equity_value":100,"debt":20,"cash":10,
             "ebitda":11,"earnings":10,"book_equity":50,"sales":200}
        second={**row,"ticker":"Y","earnings":-4}
        result=comparable_multiples([row,second],"2024-06-11")
        self.assertEqual(result["group_medians"]["pe"],{"median":10.0,"sample_count":1})
        self.assertEqual(result["peers"][0]["ev_ebitda"],10)
        with self.assertRaisesRegex(ValueError,"common currency"):
            comparable_multiples([row,{**second,"currency":"USD"}],"2024-06-11")
