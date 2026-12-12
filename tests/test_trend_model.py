import os
import sys
import unittest
from datetime import date, timedelta

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [ROOT, os.path.join(ROOT, "scripts")]
import trend_model as tm  # noqa: E402

START = date(2026, 1, 5)  # a Monday


def synth(weeks=30, per_week=2, rate=0.005, noise=0.02, gap=None, seed=1):
    rng = np.random.default_rng(seed)
    rows = []
    for w in range(weeks):
        if gap and gap[0] <= w < gap[1]:
            continue
        for k in range(per_week):
            day = START + timedelta(days=7 * w + 3 * k)
            heat, climb = rng.normal(29, 3), abs(rng.normal(4, 2))
            ef = 1.2 + rate * (7 * w + 3 * k) / 7 - 0.01 * (heat - 29) - 0.004 * (climb - 4) + rng.normal(0, noise)
            rows.append({"date": day.isoformat(), "ef": ef, "heat_index_c": heat, "climb_per_km": climb})
    return rows


class TrendModel(unittest.TestCase):
    def test_recovers_level_and_rate(self):
        rows = synth()
        m = tm.fit(rows, today=START + timedelta(weeks=30))
        self.assertIsNotNone(m)
        now = m["now"]
        self.assertLess(abs(now["rate"] - 0.005), 0.002)
        self.assertLess(abs(now["level"] - (1.2 + 0.005 * 29.5)), 0.05)
        self.assertEqual(tm.verdict(now["rate"], now["rate_sd"]), "improving")

    def test_flat_series_is_not_improving(self):
        m = tm.fit(synth(rate=0.0), today=START + timedelta(weeks=30))
        self.assertEqual(tm.verdict(m["now"]["rate"], m["now"]["rate_sd"]), "flat or unclear")

    def test_gap_widens_range(self):
        rows = synth(weeks=30, per_week=1, gap=(12, 18))
        today = START + timedelta(weeks=30)
        weeks = tm.weekly(tm.fit(rows, today=today), today)
        gap = [w for w in weeks if w["runs"] == 0]
        self.assertGreaterEqual(len(gap), 6)
        self.assertTrue(all(w["level"] is None for w in gap))
        before = [w for w in weeks if w["week_end"] < gap[0]["week_end"]][-1]
        self.assertGreater(gap[-1]["level_sd"], before["level_sd"])

    def test_too_few_and_missing(self):
        rows = synth(weeks=10)
        self.assertIsNone(tm.fit(rows[:19], today=START + timedelta(weeks=10)))
        rows = rows[:25]
        for r in rows[:6]:
            r["heat_index_c"] = None
        self.assertIsNone(tm.fit(rows, today=START + timedelta(weeks=10)))

    def test_units_and_description(self):
        self.assertAlmostEqual(tm.pace_s(1.0), 400.0)
        self.assertLess(tm.rate_s_per_month(0.005, 1.25), 0)
        m = tm.fit(synth(), today=START + timedelta(weeks=30))
        text = " ".join(tm.describe(m))
        self.assertIn("s/km per month", text)
        self.assertIn("at 150 bpm", text)
        self.assertTrue({"kalman", "line", "avg5", "n", "beats_line"} <= set(m["self_score"]))
        det = m["self_score"]["detail"]
        self.assertEqual(len(det), m["self_score"]["n"])
        self.assertTrue({"date", "actual", "kalman", "line", "avg5"} <= set(det[-1]))
        rms = np.sqrt(np.mean([(r["actual"] - r["kalman"]) ** 2 for r in det]))
        self.assertAlmostEqual(rms, m["self_score"]["kalman"], places=3)

    def test_change_over_window(self):
        today = START + timedelta(weeks=30)
        m = tm.fit(synth(rate=0.008, noise=0.01), today=today)
        c = tm.change(m, today - timedelta(weeks=12), today)
        self.assertLess(c["s_month"], 0)
        self.assertLessEqual(c["low"], c["s_month"])
        self.assertLessEqual(c["s_month"], c["high"])
        self.assertGreater(c["runs"], 15)
        self.assertIsNone(tm.change(m, today, today))
        self.assertIn("Last 12 weeks", " ".join(tm.describe(m)))

    def test_change_anchors_inside_the_block_after_a_gap(self):
        # a block that starts during a break must be scored from its own first run, not from the run before the break
        today = START + timedelta(weeks=36)
        m = tm.fit(synth(weeks=36, rate=0.008, noise=0.01, gap=(10, 19)), today=today)
        first_in_block = START + timedelta(weeks=19)
        in_gap = START + timedelta(weeks=15)
        a, b = tm.change(m, in_gap, today), tm.change(m, first_in_block, today)
        self.assertEqual(a["s_month"], b["s_month"])
        self.assertEqual(a["runs"], b["runs"])
        self.assertLessEqual(a["weeks"], 17)


if __name__ == "__main__":
    unittest.main()
