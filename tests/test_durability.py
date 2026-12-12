"""Durability (HR drift at the same speed): bins, stop handling and the pooled drift fit, on synthetic runs."""

import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import durability as du  # noqa: E402


def synth(minutes, speed_fn, drift_bpm_h=0.0, hinge_bpm_h=0.0, b=12.0, base=100.0, lag_s=30, grade_fn=None,
          k_grade=300.0, gaps=()):
    """Per-second (t, hr, speed, elev) points. HR = base + b*speed(t - lag) + k_grade*grade(t - lag)
    + drift*hours + hinge*max(0, hours - 2); elevation integrates grade * speed."""
    pts, elev = [], 10.0
    for t in range(int(minutes * 60)):
        v = speed_fn(t)
        g = grade_fn(t) if grade_fn else 0.0
        elev += g * v
        if any(a <= t < z for a, z in gaps):
            continue
        h = t / 3600
        tl = max(0, t - lag_s)
        g_lag = grade_fn(tl) if grade_fn else 0.0
        hr = base + b * speed_fn(tl) + k_grade * g_lag + drift_bpm_h * h + hinge_bpm_h * max(0.0, h - 2.0)
        pts.append((float(t), hr, v, elev))
    return pts


def surges(t):
    """Easy 3.0 m/s with a 2-min surge to 4.0 m/s every 10 minutes."""
    return 4.0 if (t // 60) % 10 in (5, 6) else 3.0


class BinTests(unittest.TestCase):
    def test_first_ten_minutes_and_slow_bins_dropped(self):
        pts = synth(40, lambda t: 1.2 if 1500 <= t < 1620 else 3.0)
        bs = du.bins(pts)
        self.assertTrue(all(x[0] * 60 >= 10 for x in bs))
        self.assertTrue(all(x[1] >= du.MIN_SPEED for x in bs))

    def test_bins_after_a_stop_dropped(self):
        pts = synth(40, lambda t: 3.0, gaps=[(1500, 1560)])     # 1-min stop (no samples) at 25 min
        mins = [x[0] * 60 for x in du.bins(pts)]
        # kept: bins starting at 10-23 min (before the stop reaches the HR window) and 28-38 min (2 min after it)
        self.assertEqual(len(mins), 14 + 11)
        self.assertFalse([m for m in mins if 24 < m < 27.5], "a bin in or within 2 min after the stop was kept")

    def test_grade_from_elevation(self):
        pts = synth(30, lambda t: 3.0, grade_fn=lambda t: 0.03)    # 3 % climb all the way
        gs = [x[3] for x in du.bins(pts)]
        self.assertAlmostEqual(sorted(gs)[len(gs) // 2], 0.03, places=3)


class FitTests(unittest.TestCase):
    def runs(self, **kw):
        out = []
        for n in range(6):
            sp = (lambda k: (lambda t: 2.8 + 0.1 * k + 0.4 * ((t // 300) % 3 == 0)))(n)
            out.append({"id": str(n), "bins": du.bins(synth(100, sp, base=100 + 3 * n, **kw))})
        return out

    def test_linear_drift_recovered(self):
        res = du.fit(self.runs(drift_bpm_h=6.0))
        self.assertAlmostEqual(res["b"], 12.0, delta=0.5)
        for r in res["runs"].values():
            self.assertAlmostEqual(r["c"], 6.0, delta=0.5)

    def test_hinge_recovered_only_for_long_runs(self):
        long_runs = [{"id": f"L{n}", "bins": du.bins(synth(160, lambda t: 3.0 + 0.4 * ((t // 300) % 3 == 0),
                                                        drift_bpm_h=4.0, hinge_bpm_h=10.0, base=95 + n))}
                     for n in range(3)]
        res = du.fit(self.runs(drift_bpm_h=4.0) + long_runs)
        for n in range(3):
            self.assertAlmostEqual(res["runs"][f"L{n}"]["d"], 10.0, delta=1.0)
            self.assertAlmostEqual(res["runs"][f"L{n}"]["c"], 4.0, delta=1.0)
        self.assertIsNone(res["runs"]["0"]["d"])

    def test_surges_give_no_drift(self):
        runs = [{"id": str(n), "bins": du.bins(synth(100, surges, base=100 + n))} for n in range(4)]
        res = du.fit(runs)
        self.assertAlmostEqual(res["b"], 12.0, delta=1.0)
        for r in res["runs"].values():
            self.assertAlmostEqual(r["c"], 0.0, delta=1.0)

    def test_grade_absorbed_not_drift(self):
        updown = lambda t: 0.03 if (t // 600) % 2 == 0 else -0.03      # 10 min up, 10 min down
        runs = [{"id": str(n), "bins": du.bins(synth(100, surges, base=100 + n, grade_fn=updown))} for n in range(4)]
        res = du.fit(runs)
        self.assertAlmostEqual(res["g"], 300.0, delta=15.0)
        for r in res["runs"].values():
            self.assertAlmostEqual(r["c"], 0.0, delta=0.5)

    def test_decoupling_sign(self):
        bs = du.bins(synth(90, lambda t: 3.0, drift_bpm_h=8.0))
        self.assertGreater(du.decoupling(bs), 0)
        self.assertAlmostEqual(du.decoupling(du.bins(synth(90, lambda t: 3.0))), 0.0, delta=0.2)

    def test_pace_equivalent(self):
        # 6 bpm/h at 12 bpm per m/s = 0.5 m/s per hour slower at the same HR, from 5:30/km
        s = du.pace_cost_s_per_km(6.0, 12.0, ref_pace_s=330)
        self.assertAlmostEqual(s, 1000 / (1000 / 330 - 0.5) - 330, places=3)


if __name__ == "__main__":
    unittest.main()


class PipelineTests(unittest.TestCase):
    def test_streams_from_garmin_details(self):
        det = {"metricDescriptors": [{"key": "directTimestamp", "metricsIndex": 0},
                                     {"key": "directHeartRate", "metricsIndex": 1},
                                     {"key": "directSpeed", "metricsIndex": 2},
                                     {"key": "directElevation", "metricsIndex": 3}],
               "activityDetailMetrics": [{"metrics": [1_000_000 + 1000 * i, 140 + i, 3.0, 12.0]} for i in range(5)]
               + [{"metrics": [2_000_000, None, 3.0, 12.0]}]}
        pts = du.streams(det)
        self.assertEqual(len(pts), 5)
        self.assertEqual(pts[0], (0.0, 140.0, 3.0, 12.0))
        self.assertEqual(pts[-1][0], 4.0)

    def test_report_scores_predictions(self):
        from datetime import date
        runs, meta = [], []
        for n in range(9):
            mins = 150 if n < 8 else 100
            bs = du.bins(synth(mins, surges, base=100 + n, drift_bpm_h=5.0, hinge_bpm_h=6.0))
            runs.append({"id": str(n), "bins": bs})
            meta.append({"activity_id": str(n), "date": f"2026-01-{n + 1:02d}", "name": f"Run {n}", "device": "FR",
                         "elapsed_min": mins, "decoupling": du.decoupling(bs), "n_bins": len(bs)})
        main = du.fit(runs)
        text = du.report(meta, main, {"No grade term": du.fit(runs, use_grade=False)}, date(2026, 12, 10))
        self.assertIn("| D0 | c > 0 in at least 70 % of runs | 100 % of 9 runs: held |", text)
        self.assertIn("8 qualified: personalise", text)
        self.assertIn("run not in the set", text)
        self.assertAlmostEqual(du.summarise(main)["d_median"], 6.0, delta=0.5)


class ClockTests(unittest.TestCase):
    def test_paused_time_not_counted(self):
        # 130 min recorded with a 30-min pause (no samples) at 60 min: 100 min of running, so no bin is past 2 h
        pts = synth(130, lambda t: 3.0 + 0.4 * ((t // 300) % 3 == 0), gaps=[(3600, 5400)])
        hs = [x[0] for x in du.bins(pts)]
        self.assertLess(max(hs) * 60, 101)
        self.assertGreater(max(hs) * 60, 98)
