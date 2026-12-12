"""Weekly check-in: two numbers on Sunday, nothing daily (Oct 2026 review decision; P41).

    python scripts/checkin.py --enjoyment 7 --stress 4 [--date YYYY-MM-DD] [--note "short text"]
    python scripts/checkin.py --show

Enjoyment: how much the athlete enjoyed training this week (1-10). Life stress: work, sleep, everything
outside training (1-10). Stored in data/checkins/weekly.csv, one row per week (the Monday it
starts); recording the same week again replaces its row. Any model, or the athlete from his phone through
the Cloud agent, can run it.

The rule it checks (reviews/2026-10/decision.md): enjoyment under 5 for two weeks in a row ->
reduce structure and weekly km before adding any programming. High life stress (8+) for two weeks
-> hold volume, no new intensity.
"""

from __future__ import annotations

import argparse
import csv
import sys
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core_common import today_pht  # noqa: E402

PATH = ROOT / "data" / "checkins" / "weekly.csv"
COLUMNS = ["week_start", "date", "enjoyment", "life_stress", "note"]
LOW_ENJOYMENT, HIGH_STRESS = 5, 8


def week_start(d: date) -> str:
    return (d - timedelta(days=d.weekday())).isoformat()


def load(path: Path = PATH) -> list[dict]:
    if not path.exists():
        return []
    with open(path, newline="", encoding="utf-8") as fh:
        return sorted(csv.DictReader(fh), key=lambda r: r["week_start"])


def save(rows: list[dict], path: Path = PATH) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=COLUMNS, lineterminator="\n")
        w.writeheader()
        for r in sorted(rows, key=lambda r: r["week_start"]):
            w.writerow({c: r.get(c, "") for c in COLUMNS})


def validate(enjoyment, stress) -> list[str]:
    problems = []
    for name, v in (("enjoyment", enjoyment), ("stress", stress)):
        if v is None or not (1 <= v <= 10):
            problems.append(f"--{name} must be a whole number from 1 to 10")
    return problems


def record(rows: list[dict], d: date, enjoyment: int, stress: int, note: str = "") -> list[dict]:
    wk = week_start(d)
    rows = [r for r in rows if r["week_start"] != wk]
    rows.append({"week_start": wk, "date": d.isoformat(), "enjoyment": str(enjoyment),
                 "life_stress": str(stress), "note": note.replace("\n", " ").strip()})
    return sorted(rows, key=lambda r: r["week_start"])


def flags(rows: list[dict]) -> list[str]:
    """The two-week rules on the latest two consecutive weeks."""
    if len(rows) < 2:
        return []
    a, b = rows[-2], rows[-1]
    consecutive = (date.fromisoformat(b["week_start"]) - date.fromisoformat(a["week_start"])).days == 7
    if not consecutive:
        return []
    out = []
    if int(a["enjoyment"]) < LOW_ENJOYMENT and int(b["enjoyment"]) < LOW_ENJOYMENT:
        out.append("Enjoyment under 5 two weeks running: reduce structure and weekly km before adding any programming.")
    if int(a["life_stress"]) >= HIGH_STRESS and int(b["life_stress"]) >= HIGH_STRESS:
        out.append("Life stress 8+ two weeks running: hold volume, no new intensity, protect sleep.")
    return out


def summary_lines(rows: list[dict], weeks: int = 4) -> list[str]:
    if not rows:
        return ["- No weekly check-in yet: Sunday, two numbers (enjoyment and life stress, 1-10): "
                "`python scripts/checkin.py --enjoyment N --stress N`."]
    out = ["- Check-ins (enjoyment / life stress): " + ", ".join(
        f"{r['week_start']} {r['enjoyment']}/{r['life_stress']}" for r in rows[-weeks:])]
    out += [f"- ⚠️ {x}" for x in flags(rows)]
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--enjoyment", type=int, help="1-10: how much you enjoyed training this week")
    ap.add_argument("--stress", type=int, help="1-10: life stress outside training this week")
    ap.add_argument("--date", help="YYYY-MM-DD (default: today, PHT)")
    ap.add_argument("--note", default="", help="optional, one line")
    ap.add_argument("--show", action="store_true", help="print the last 8 weeks and the rules, change nothing")
    args = ap.parse_args(argv)
    rows = load()
    if args.show:
        print("\n".join(summary_lines(rows, 8)))
        return 0
    problems = validate(args.enjoyment, args.stress)
    if problems:
        print("[REQUEST ERROR] " + "; ".join(problems))
        return 2
    d = date.fromisoformat(args.date) if args.date else today_pht()
    rows = record(rows, d, args.enjoyment, args.stress, args.note)
    save(rows)
    print(f"[OK] Week of {week_start(d)}: enjoyment {args.enjoyment}, life stress {args.stress} -> "
          f"{PATH.relative_to(ROOT)}")
    print("\n".join(summary_lines(rows)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
