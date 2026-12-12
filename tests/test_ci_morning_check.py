"""Session inference for ci_morning_check.py (used when a plan day has no "gates")."""

import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("GARMIN_TOKENS", "")

import ci_morning_check as ci  # noqa: E402


def plan_with(day, **fields):
    return {"meta": {}, "days": {day: {"label": "", "session": "", "run_km": 0, **fields}}}


class TestPlannedSessions(unittest.TestCase):
    def sessions(self, plan, day="2026-10-20"):
        fake = mock.MagicMock(plan=plan)
        with mock.patch.dict(sys.modules, {"brain_current_week_plan": fake}):
            return ci.planned_sessions(day)[1]

    def test_explicit_gates_win(self):
        gates = [{"type": "tempo", "duration": 60, "intensity": "threshold"}]
        self.assertEqual(self.sessions(plan_with("2026-10-20", label="x | Long Run", gates=gates)), gates)

    def test_inference_from_label(self):
        got = self.sessions(plan_with("2026-10-20", label="Tuesday | Easy 10K + Upper Pull"))
        self.assertEqual([g["type"] for g in got], ["easy", "upper_body"])
        self.assertTrue(all("inferred" in g["label"] for g in got))

    def test_easy_bike_is_cardio_not_a_run(self):
        got = self.sessions(plan_with("2026-10-20", label="Thursday | Push -> optional easy bike"))
        self.assertEqual([g["type"] for g in got], ["upper_body", "easy_cardio"])

    def test_threshold_and_long_run(self):
        self.assertEqual(self.sessions(plan_with("2026-10-20", label="Wed | Threshold 4 x 8 min"))[0]["intensity"],
                         "threshold")
        self.assertEqual(self.sessions(plan_with("2026-10-20", label="Sat | Long Run 20K"))[0]["type"], "long_run")

    def test_day_missing_from_plan(self):
        self.assertEqual(self.sessions(plan_with("2026-10-20"), day="2026-10-27"), [])


class TestTrackerLines(unittest.TestCase):
    def test_updated(self):
        lines = ci.tracker_lines(0, "...\n[written] brain_athlete_history.md\n")
        self.assertEqual(len(lines), 1)
        self.assertIn("updated", lines[0])

    def test_data_gap_is_surfaced(self):
        lines = ci.tracker_lines(0, "[DATA GAP] VO2max: ConnectionError: 429\n[written] x\n")
        self.assertEqual(len(lines), 2)
        self.assertIn("VO2max: ConnectionError: 429", lines[1])

    def test_failure_is_not_reported_as_updated(self):
        lines = ci.tracker_lines(1, "Traceback ...\nKeyError: 'startTimeLocal'\n")
        self.assertIn("FAILED", lines[0])
        self.assertIn("KeyError", lines[0])
        self.assertNotIn("Progress tracker updated", lines[0])


class TestLearningLines(unittest.TestCase):
    def test_ledger_silent_on_success_and_loud_on_failure(self):
        self.assertEqual(ci.ledger_lines(0, "activities: added 2, updated 0"), [])
        self.assertIn("not updated", ci.ledger_lines(1, "RuntimeError: activities: 429")[0])

    def test_models_summary(self):
        out = "# report\n...\n[MODELS]\n- Efficiency: heat ~+2 s/km per +1 C.\n- Pace bands (secondary to HR): easy 5:33-5:48.\n"
        lines = ci.model_lines(0, out)
        self.assertEqual(len(lines), 3)
        self.assertIn("never change a gate", lines[0])
        self.assertIn("FAILED", ci.model_lines(1, "Traceback\nValueError: x")[0])


class TestMonthlyYearbook(unittest.TestCase):
    def test_due_only_on_the_first(self):
        from datetime import date
        self.assertEqual(ci.monthly_yearbook_due(date(2026, 12, 1)), "2026-11")
        self.assertEqual(ci.monthly_yearbook_due(date(2027, 1, 1)), "2026-12")
        self.assertIsNone(ci.monthly_yearbook_due(date(2026, 12, 2)))
        self.assertEqual(ci.monthly_yearbook_lines(date(2026, 12, 2)), [])

    def test_builds_once_and_reports(self):
        from datetime import date
        calls = []

        def runner(cmd):
            calls.append(cmd)
            return 0, "Wrote PDF"
        with mock.patch.object(ci.os.path, "exists", return_value=False):
            lines = ci.monthly_yearbook_lines(date(2026, 12, 1), runner)
        self.assertIn("--month", calls[0])
        self.assertEqual(calls[0][calls[0].index("--month") + 1], "2026-11")
        self.assertIn("Built reports/yearbook/2026-11_monthly.pdf", lines[1])
        with mock.patch.object(ci.os.path, "exists", return_value=True):
            self.assertIn("already exists", ci.monthly_yearbook_lines(date(2026, 12, 1), runner)[1])
        self.assertEqual(len(calls), 1)

    def test_failure_is_reported(self):
        from datetime import date
        with mock.patch.object(ci.os.path, "exists", return_value=False):
            lines = ci.monthly_yearbook_lines(date(2026, 12, 1), lambda cmd: (1, "FileNotFoundError: no Chrome"))
        self.assertIn("Could not build", lines[1])
        self.assertIn("no Chrome", lines[1])


class TestSidecar(unittest.TestCase):
    def test_codes_map_to_verdicts(self):
        results = [
            ({"type": "easy", "label": "A"}, {"code": 0}),
            ({"type": "tempo", "label": "B"}, {"code": 1}),
            ({"type": "legs_heavy", "label": "C"}, {"code": 2}),
            ({"type": "core"}, {"verdict": "ERROR (exit 3)", "code": 3}),
        ]
        got = ci.sidecar("2026-12-11", results, 82)
        self.assertEqual([g["verdict"] for g in got["gates"]], ["cleared", "blocked", "consult", "error"])
        self.assertEqual(got["gates"][-1]["label"], "core")
        self.assertEqual(got["sleep_score"], 82)
        self.assertEqual(got["v"], 1)
        self.assertEqual(got["date"], "2026-12-11")

    def test_no_sessions_no_sleep(self):
        self.assertEqual(ci.sidecar("2026-12-13", [], None),
                         {"v": 1, "date": "2026-12-13", "sleep_score": None, "gates": []})


if __name__ == "__main__":
    unittest.main()


class TestGlance(unittest.TestCase):
    """The 'At a glance' block at the top of the morning report (phone / Claude Duet)."""

    def base(self, **kw):
        args = dict(label="Saturday | the home town: 16K Canova Waves | 16 km Run",
                    results=[({"type": "long_run", "label": "Long run"}, {"code": 0, "verdict": "CLEARED"})],
                    hrv={"missing": False, "trips": False, "low_night": False, "last_night": 125},
                    trs=74, sleep_h=7.2,
                    yesterday=["- Run | 33 min | 6.47 km | 5:04/km | avg HR 151 | TE 3.3", "- Strength | 37 min"],
                    ea=34.5, week_done=24.8, week_target=42.0, tomorrow="Rest", tomorrow_long=False,
                    token_days_left=30)
        args.update(kw)
        return "\n".join(ci.glance_lines(**args))

    def test_cleared_day(self):
        g = self.base()
        self.assertIn("**Today:** Long run: ✅ cleared", g)
        self.assertIn("HRV OK (125 ms), readiness 74, sleep 7.2 h", g)
        self.assertIn("**Yesterday:** Run | 33 min | 6.47 km | 5:04/km", g)
        self.assertIn("energy availability 34.5 yesterday (OK; target 45)", g)
        self.assertIn("24.8 of 42 km", g)
        self.assertNotIn("Heads-up", g)

    def test_blocked_shows_alternative(self):
        g = self.base(results=[({"type": "tempo", "duration": 60, "intensity": "threshold", "label": "Tempo"},
                                {"code": 1})])
        self.assertIn("Tempo: ⛔ BLOCKED (Do instead: easy run 60 min", g)

    def test_flags(self):
        g = self.base(hrv={"missing": False, "trips": True, "low_night": True, "last_night": 98}, ea=25.0,
                      tomorrow="17.5K long run", tomorrow_long=True, token_days_left=-13, yesterday=["- Rest day (no activity logged)."])
        self.assertIn("HRV low (98 ms): no Zone 4/5 today", g)
        self.assertIn("LOW, eat more carbs today", g)
        self.assertIn("carb-forward day today", g)
        self.assertIn("token renewal overdue", g)
        self.assertIn("**Yesterday:** rest day", g)

    def test_missing_hrv_and_no_plan(self):
        g = self.base(results=[], hrv={"missing": True}, trs=None, sleep_h=None, ea=None, week_done=None)
        self.assertIn("(nothing to gate)", g)
        self.assertIn("no overnight HRV", g)
        self.assertNotIn("Fuel", g)
        self.assertNotIn("Week:", g)

    def test_subject_and_helpers(self):
        from datetime import date
        res = [({"type": "long_run"}, {"code": 0})]
        self.assertEqual(ci.glance_subject(date(2026, 12, 12), res, False), "Marathon Sat Dec 12: ✅ cleared")
        self.assertIn("blocked", ci.glance_subject(date(2026, 12, 12), [({"type": "x"}, {"code": 1})], True))
        self.assertEqual(ci.short_label("Friday | the work city: Easy 4K | 4.0 km Run"), "the work city: Easy 4K")
        self.assertEqual(ci.week_target_km({"meta": {"load_target": "42.0 km running (4.0 + 2.0)"}}), 42.0)
        plan = {"days": {"2026-12-12": {"label": "Sat | 16K Waves", "gates": [{"type": "long_run"}]}}}
        self.assertEqual(ci.tomorrow_info(plan, date(2026, 12, 11)), ("16K Waves", True))
