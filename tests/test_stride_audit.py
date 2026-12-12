import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts"))
import stride_audit as sa  # noqa: E402


def run(speed, cad, secs, t0=0):
    return [(t0 + i, 150.0, speed, cad) for i in range(secs)]


class TestStrideAudit(unittest.TestCase):
    def test_segments_keep_steady_and_drop_spikes(self):
        pts = run(3.0, 170, 30) + run(9.0, 170, 10, 30) + run(3.0, 120, 10, 40)
        segs = sa.segments(pts)
        self.assertEqual(len(segs), 3)                       # 9 m/s and low-cadence windows dropped
        self.assertAlmostEqual(segs[0]["step"], 3.0 * 60 / 170, places=2)

    def test_stride_driven_runner(self):
        segs = [{"frac": 0.5, "v": v, "cad": 170 * (v / 3.0) ** 0.15, "step": 0} for v in
                [3.0 + 0.02 * i for i in range(100)]]
        sh = sa.cadence_share(segs)
        self.assertAlmostEqual(sh["cadence_share"], 0.15, places=2)
        self.assertEqual(sa.verdict(sh), "stride-driven at speed")

    def test_cadence_driven_and_mixed(self):
        self.assertEqual(sa.verdict({"cadence_share": 0.6}), "cadence-driven at speed")
        self.assertEqual(sa.verdict({"cadence_share": 0.4}), "mixed at speed")
        self.assertEqual(sa.verdict(None), "not enough fast segments to say")

    def test_fatigue_compares_same_band(self):
        early = [{"frac": 0.1, "v": 3.5, "cad": 172, "step": 1.22}] * 10
        late = [{"frac": 0.9, "v": 3.5, "cad": 179, "step": 1.17}] * 10
        rows = sa.fatigue([{"segs": early + late}])
        self.assertEqual(rows[0]["cad_early"], 172)
        self.assertEqual(rows[0]["cad_late"], 179)


if __name__ == "__main__":
    unittest.main()
