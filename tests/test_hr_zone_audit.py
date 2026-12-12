import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts"))
import hr_zone_audit as hz  # noqa: E402


def details(rows, cad_key="directDoubleCadence"):
    keys = ["directTimestamp", "directHeartRate", "directSpeed", cad_key]
    return {"metricDescriptors": [{"key": k, "metricsIndex": i} for i, k in enumerate(keys)],
            "activityDetailMetrics": [{"metrics": list(r)} for r in rows]}


class PointsTest(unittest.TestCase):
    def test_one_foot_cadence_is_doubled(self):
        rows = [(1_000_000 + 1000 * s, 150, 3.0, 85) for s in range(10)]
        pts = hz.points(details(rows, "directRunCadence"))
        self.assertEqual(pts[0][0], 0)
        self.assertEqual(pts[0][3], 170)

    def test_absolute_keeps_epoch_seconds(self):
        rows = [(1_000_000 + 1000 * s, 150, 3.0, 170) for s in range(10)]
        self.assertEqual(hz.points(details(rows), absolute=True)[0][0], 1000.0)


class AnalyseTest(unittest.TestCase):
    def run_pts(self, hr_fn, cad=176):
        return [(float(s), float(hr_fn(s)), 3.4, float(cad)) for s in range(0, 30 * 60, 2)]

    def test_lock_detected_when_hr_tracks_cadence(self):
        res = hz.analyse(self.run_pts(lambda s: 176 + (s % 3) - 1))
        self.assertGreater(res["best20_lock"], 0.9)
        self.assertEqual(res["best20_cad"], 176)

    def test_no_lock_when_hr_far_from_cadence(self):
        res = hz.analyse(self.run_pts(lambda s: 160))
        self.assertEqual(res["best20_lock"], 0)
        self.assertEqual(res["best20_hr"], 160)
        self.assertEqual(res["best20_speed_cv"], 0)


class PairTest(unittest.TestCase):
    def test_offset_and_lag_recovered(self):
        a = [(1000.0 + s, 150.0 + (s % 40), 3.0, 170.0) for s in range(0, 900)]
        b = [(t + 5, hr + 8, sp, c) for t, hr, sp, c in a]          # 5 s later, 8 bpm higher
        c = hz.compare_pair(a, b)
        self.assertEqual(c["lag_s"], 5)
        self.assertEqual(c["mean_diff"], 8)
        self.assertEqual(c["identical_share"], 0)

    def test_identical_copies(self):
        a = [(1000.0 + s, 150.0 + (s % 40), 3.0, 170.0) for s in range(0, 900, 2)]
        c = hz.compare_pair(a, list(a))
        self.assertEqual(c["mean_diff"], 0)
        self.assertEqual(c["identical_share"], 1)

    def test_flat_file_is_flagged(self):
        a = [(1000.0 + s, 180.0, 3.0, 170.0) for s in range(0, 900, 5)]
        b = [(1000.0 + s, 160.0 + (s % 30), 3.0, 170.0) for s in range(0, 900)]
        self.assertEqual(hz.compare_pair(a, b)["flat"], "a")

    def test_find_pairs(self):
        rows = [{"date": "2025-10-08", "start": "17:26", "type": "running", "activity_id": "1"},
                {"date": "2025-10-08", "start": "17:30", "type": "running", "activity_id": "2"},
                {"date": "2025-10-08", "start": "19:00", "type": "running", "activity_id": "3"},
                {"date": "2025-10-09", "start": "17:26", "type": "strength_training", "activity_id": "4"}]
        pairs = hz.find_pairs(rows, "2025-08-01")
        self.assertEqual([(a["activity_id"], b["activity_id"]) for a, b in pairs], [("1", "2")])


if __name__ == "__main__":
    unittest.main()
