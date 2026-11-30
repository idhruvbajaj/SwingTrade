from types import SimpleNamespace
import unittest

from scanner_research import decide, relative_strength, stage


class ScannerRiskTests(unittest.TestCase):
    def setUp(self):
        self.price = {
            "close":100, "prior_downtrend":True, "higher_low":True, "higher_high":True,
            "structure_break":True, "volume_breakout":True, "swing_support":96,
            "breakout_level":99, "atr":2, "prior_highs":[90,110,115],
            "turnover_median_20":10_000_000,
        }
        self.weekly = {"above_ema20":True}
        self.fundamental = {"evidence":{"annual":{"profit":50},"quarterly":{"profit":20},
                                       "governance":{"critical_open":False}}, "sector_kind":"industrial"}
        self.ai = {"decision":"BUY","business_health":"healthy"}
        self.report = {"fully_verified":True,"quote":{"ltp":100,"usable_for_entry":True},
                       "checks":{"technical":{"evidence":{"daily":self.price,"weekly":self.weekly}},
                                 "fundamental":self.fundamental,"ai":{"evidence":self.ai}}}
        self.settings = SimpleNamespace(capital=100_000,risk_percent=1,cost_bps=25,min_turnover=5_000_000,min_price=20)

    def test_plan_honors_position_limits_and_costs(self):
        result = decide(self.report,self.settings)
        self.assertEqual(result["decision"],"BUY")
        self.assertTrue(result["qualified"])
        plan = result["plan"]
        self.assertEqual(plan["stop"],95.5)
        self.assertEqual(plan["target1"],110)
        self.assertEqual(plan["quantity"],210)
        self.assertLessEqual(plan["planned_risk"],1000)
        self.assertGreaterEqual(plan["reward_risk"],2)

    def test_rejects_stale_or_incomplete_and_critical_risks(self):
        self.report["fully_verified"] = False
        self.assertEqual(decide(self.report,self.settings)["decision"],"NO TRADE")
        self.fundamental["evidence"]["governance"]["critical_open"] = True
        self.assertEqual(decide(self.report,self.settings)["decision"],"AVOID")

    def test_ai_rejection_and_insufficient_reward(self):
        self.ai["decision"] = "AVOID"
        self.assertFalse(decide(self.report,self.settings)["qualified"])
        self.ai["decision"] = "BUY"
        self.price["prior_highs"] = [103,115]
        self.assertIsNone(decide(self.report,self.settings)["plan"])

    def test_does_not_chase_and_unconfirmed_is_conditional(self):
        self.report["quote"]["ltp"] = 104
        self.assertEqual(decide(self.report,self.settings)["decision"],"WAIT FOR PULLBACK")
        self.price.update(volume_breakout=False,bottom_stabilising=True)
        self.assertEqual(decide(self.report,self.settings)["decision"],"WAIT FOR BREAKOUT")

    def test_structure_and_matched_sessions(self):
        self.assertEqual(stage(self.price,self.weekly),"CONFIRMED")
        self.price["close"] = 95
        self.assertEqual(stage(self.price,self.weekly),"FAILED")
        stock = {f"{i:02d}":100+i for i in range(21)}
        index = {f"{i:02d}":100+i/2 for i in range(21)}
        self.assertEqual(relative_strength(stock,index),10)
        del index["20"]
        self.assertIsNone(relative_strength(stock,index))
