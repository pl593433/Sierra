import math
import unittest

from core.financial_analysis import european_option
from core.financial_derivatives import futures_basis, implied_volatility, option_payoff, volatility_slice


class DerivativesTests(unittest.TestCase):
    def test_round_trip_iv_and_bounds(self):
        for kind in ("call","put"):
            price=european_option(105,100,.5,.04,.23,kind,.01)["price"]
            fit=implied_volatility(105,100,.5,.04,price,kind,.01)
            self.assertAlmostEqual(fit["implied_volatility"],.23,places=8)
        with self.assertRaisesRegex(ValueError,"no-arbitrage"):
            implied_volatility(100,100,1,0,110)
        self.assertEqual(implied_volatility(100,100,1,0,0)["implied_volatility"],0)

    def test_convexity_diagnostics(self):
        coherent=volatility_slice(100,1,0,[[90,15,15],[100,9,9],[110,5,5]])
        self.assertEqual(coherent["convexity_violations"],0)
        incoherent=volatility_slice(100,1,0,[[90,15,15],[100,13,13],[110,5,5]])
        self.assertEqual(incoherent["convexity_violations"],1)
        self.assertEqual(incoherent["vertical_spread_bound_violations"],0)

    def test_carry_and_payoff(self):
        expected=100*math.exp(.02)
        value=futures_basis(100,expected,1,.03,.01)
        self.assertAlmostEqual(value["annualized_log_carry"],.02)
        self.assertAlmostEqual(value["theoretical_forward"],expected)
        legs=[{"kind":"call","strike":100,"premium":7,"quantity":1},
              {"kind":"call","strike":110,"premium":3,"quantity":-1}]
        self.assertEqual([row["pnl"] for row in option_payoff(legs,[90,105,120])["terminal_pnl"]],[-4,1,6])
