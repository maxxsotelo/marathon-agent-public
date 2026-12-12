import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from datetime import date, timedelta

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [ROOT, os.path.join(ROOT, "scripts")]
import trend_experiment as te  # noqa: E402

TODAY = date(2026, 12, 13)


def model(slope_per_week=0.006, sd=0.005, start=date(2026, 9, 1), weeks=12, per_week=2):
    runs = []
    for i in range(weeks * per_week):
        d = start + timedelta(days=round(i * 7 / per_week))
        runs.append({"date": d.isoformat(), "level": 1.4 + slope_per_week * i / per_week, "level_sd": sd,
                     "rate": slope_per_week, "rate_sd": 0.004})
    return {"runs": runs, "now": {"level": runs[-1]["level"]}, "params": {"r": 0.002}}


class Experiments(unittest.TestCase):
    def test_register_refuses_past_start_and_bad_input(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(ValueError):
                te.register("x", TODAY - timedelta(days=1), TODAY + timedelta(weeks=8), "rate <= -5", "", TODAY, d)
            with self.assertRaises(ValueError):
                te.register("x", TODAY, TODAY, "rate <= -5", "", TODAY, d)
            path = te.register("strides", TODAY, TODAY + timedelta(weeks=8), "rate <= -5", "strides 3x/week", TODAY, d)
            saved = json.loads(Path(path).read_text())
            self.assertEqual(saved["rule"], "rate <= -5")
            self.assertEqual(saved["registered"], TODAY.isoformat())
            with self.assertRaises(ValueError):
                te.register("strides", TODAY, TODAY + timedelta(weeks=8), "rate <= -5", "", TODAY, d)

    def test_rule_parsing(self):
        self.assertEqual(te.parse_rule("rate <= -5"), ("<=", -5.0))
        self.assertEqual(te.parse_rule("rate>2.5"), (">", 2.5))
        for bad in ("pace <= -5", "rate == 3", "rate <= fast", ""):
            with self.assertRaises(ValueError):
                te.parse_rule(bad)

    def test_score_held_failed_unclear(self):
        m = model(slope_per_week=0.012, sd=0.003)       # clearly faster: about -10 s/km per month
        exp = {"start": "2026-09-01", "end": "2026-11-20"}
        self.assertEqual(te.score(dict(exp, rule="rate <= -5"), m)["result"], "held")
        self.assertEqual(te.score(dict(exp, rule="rate >= 0"), m)["result"], "failed")
        wide = model(slope_per_week=0.006, sd=0.08)
        self.assertEqual(te.score(dict(exp, rule="rate <= -5"), wide)["result"], "unclear")

    def test_not_enough_data(self):
        m = model(weeks=12)
        r = te.score({"start": "2026-09-01", "end": "2026-09-08", "rule": "rate <= -5"}, m)
        self.assertEqual(r["result"], "not enough data")

    def test_power_shrinks_with_weeks(self):
        self.assertLess(abs(te.power(12, 3, 0.05, 1.5)), abs(te.power(4, 3, 0.05, 1.5)))

    def test_score_due_writes_result_once(self):
        with tempfile.TemporaryDirectory() as d:
            path = te.register("b", date(2026, 9, 1), date(2026, 11, 20), "rate <= -5", "", date(2026, 9, 1), d)
            done = te.score_due(model(slope_per_week=0.012, sd=0.003), TODAY, d)
            self.assertEqual([e["name"] for e in done], ["b"])
            self.assertEqual(json.loads(Path(path).read_text())["result"]["result"], "held")
            self.assertEqual(te.score_due(model(slope_per_week=0.012, sd=0.003), TODAY, d), [])


if __name__ == "__main__":
    unittest.main()
