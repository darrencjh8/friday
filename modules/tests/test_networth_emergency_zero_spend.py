"""Reproduction for friday-persona #99: emergency target stays null when
living costs are 0 but loan instalments are set.

When the only outflow in each of the last three months is loan paydowns,
avg_spend is 0.0 (not None) while monthly_need is the instalment sum (> 0),
yet insights_projection reports emergency_target and runway_months as None
because both are gated on the truthiness of avg_spend.
"""

import datetime as dt
import importlib.util
import unittest
from pathlib import Path

SERVER = Path(__file__).parents[1] / "hermes" / "scripts" / "networth-server.py"


def load_module():
    spec = importlib.util.spec_from_file_location("networth_server", SERVER)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class ZeroSpendEmergencyTests(unittest.TestCase):
    """Zero living costs plus instalments still need an emergency target."""

    def setUp(self):
        self.m = load_module()
        line = lambda d, a, kind, cat, grp: {
            "date": d, "amount": a, "kind": kind, "category": cat,
            "group": grp, "budget": "B", "currency": "SGD", "payee": "",
            "notes": "", "account": "x"}
        self.ledger = []
        for mth in ("2025-12", "2026-01", "2026-02"):
            self.ledger += [
                line(mth + "-07", -6000, "expense",
                     self.m.LOAN_REPAYMENTS, self.m.LOAN_REPAYMENTS),
                line(mth + "-25", 10000, "income", "Salary", "Income")]
        self.model = {"as_of": "2026-03-15",
                      "groups": {"Cash": 40000.0, "Loans": -20000.0},
                      "plan": {"due_total": 0.0}}
        self.spending = {"ledger": self.ledger, "budgets": [], "rates": {}}

    def test_emergency_target_and_runway_when_only_loan_paydowns(self):
        cfg = {"emergency_months": 6,
               "loan_instalments": {"actual:B:Car Loan": 500}}
        ins = self.m.insights_projection(self.model, self.spending, cfg,
                                         40000.0, 20000.0)
        self.assertAlmostEqual(ins["avg_spend"], 0.0)
        self.assertAlmostEqual(ins["monthly_need"], 500.0)
        self.assertAlmostEqual(ins["emergency_target"], 6 * 500.0)
        self.assertAlmostEqual(ins["runway_months"], round(40000 / 500, 1))

    def test_zero_need_yields_zero_target_not_none(self):
        # Zero-need case (avg_spend 0.0, no instalments): the None gate now
        # lets the formula run, so emergency_target is 0.0 (was None), while
        # runway_months stays None via the monthly_need division guard.
        cfg = {"emergency_months": 6, "loan_instalments": {}}
        ins = self.m.insights_projection(self.model, self.spending, cfg,
                                         40000.0, 20000.0)
        self.assertAlmostEqual(ins["avg_spend"], 0.0)
        self.assertAlmostEqual(ins["monthly_need"], 0.0)
        self.assertEqual(ins["emergency_target"], 0.0)
        self.assertIsNone(ins["runway_months"])

    def test_no_spending_data_still_yields_none(self):
        # avg_spend None (no ledger months) still yields None for both.
        cfg = {"emergency_months": 6,
               "loan_instalments": {"actual:B:Car Loan": 500}}
        ins = self.m.insights_projection(
            self.model, {"ledger": [], "budgets": [], "rates": []}, cfg,
            40000.0, 20000.0)
        self.assertIsNone(ins["avg_spend"])
        self.assertIsNone(ins["emergency_target"])
        self.assertIsNone(ins["runway_months"])


if __name__ == "__main__":
    unittest.main()
