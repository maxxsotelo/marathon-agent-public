"""Block review calendar (training months) and the packet's status steps."""
import os
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import review_calendar as rc  # noqa: E402


class Calendar(unittest.TestCase):
    def test_training_month_follows_the_thursday(self):
        self.assertEqual(rc.training_month(date(2026, 11, 30)), (2026, 12))   # Mon Nov 30: Thursday is Dec 3
        self.assertEqual(rc.training_month(date(2026, 11, 1)), (2026, 10))    # Sun Nov 1 closes an October week
        self.assertEqual(rc.month_window((2026, 11)), (date(2026, 11, 2), date(2026, 11, 29)))

    def test_monthly_review_day_is_the_next_training_months_first_monday(self):
        r = rc.review_for(date(2026, 12, 9))
        self.assertEqual((r["id"], r["kind"], r["review_day"]), ("2026-11", "monthly", "2026-11-30"))
        self.assertEqual(rc.review_for(date(2026, 11, 29))["id"], "2026-10")
        self.assertEqual(rc.review_for(date(2026, 11, 30))["id"], "2026-11")

    def test_quarterly_replaces_the_january_review(self):
        r = rc.review_for(date(2027, 1, 4))
        self.assertEqual((r["id"], r["kind"], r["start"], r["end"]), ("2026-Q4", "quarterly", "2026-09-28", "2027-01-03"))
        self.assertEqual(rc.review_for(date(2027, 1, 3))["id"], "2026-11")

    def test_next_steps_follow_the_protocol(self):
        r = rc.review_for(date(2026, 12, 9))
        with tempfile.TemporaryDirectory() as d:
            folder = os.path.join(d, r["folder"])
            os.makedirs(os.path.join(folder, "packet"))
            self.assertIn("Packet", rc.next_steps(r, rc.status(r, d))[0])
            open(os.path.join(folder, "packet", "README.md"), "w").close()
            steps = " ".join(rc.next_steps(r, rc.status(r, d)))
            self.assertIn("antigravity.md", steps)
            self.assertIn("claude.md", steps)
            self.assertNotIn("critique", steps)
            for f in ("antigravity.md", "claude.md", "critique_by_antigravity.md", "critique_by_claude.md"):
                open(os.path.join(folder, f), "w").close()
            self.assertIn("the athlete", rc.next_steps(r, rc.status(r, d))[0])
            open(os.path.join(folder, "decision.md"), "w").close()
            self.assertEqual(rc.report_lines(date(2026, 12, 9), d), [])


if __name__ == "__main__":
    unittest.main()
