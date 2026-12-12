"""Build the block-review packet for the open review (docs/REVIEW_PROTOCOL.md): the same data for both agents.

    python scripts/review_packet.py [--date YYYY-MM-DD] [--no-garmin]

Writes reviews/<id>/packet/ for the review that is open on --date (scripts/review_calendar.py: training months,
monthly or quarterly):
  tracker.txt, block_auditor.txt, nutrition_audit.txt, strength.txt, sleep.txt, plan_checks.txt
                      the protocol's script outputs (Garmin; a failure is listed as a data gap, never filled in)
  telemetry/          scripts/telemetry_review.py rundown as of the review day (repo files only)
  ledger/             activities, daily and plan rows of the review period (data/ledger/), runs.csv (runs only)
  week_plans/         the week plans of the period
  models.md           the latest weekly model report (reports/models/)
  previous_decision.md  the last review's decision.md, to score what was agreed
  README.md           period, contents, exit codes and data gaps; written last (its presence = packet done)
An existing packet is never rebuilt (both agents must analyse the same numbers), so the daily Block review workflow
can run it every morning: it builds once, on the first run on or after the review day.
"""

from __future__ import annotations

import argparse
import csv
import glob
import os
import runpy
import shutil
import subprocess
import sys
from datetime import date, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path[:0] = [HERE, ROOT]
import review_calendar as rc  # noqa: E402

RUN_TYPES = ("running", "treadmill_running", "trail_running", "indoor_running", "track_running")


def run(cmd: list[str], timeout: int = 600) -> tuple[int, str]:
    try:
        p = subprocess.run([sys.executable, *cmd], cwd=ROOT, capture_output=True, text=True, timeout=timeout)
        return p.returncode, (p.stdout + ("\n" + p.stderr if p.stderr.strip() else "")).strip()
    except subprocess.TimeoutExpired:
        return 124, f"timed out after {timeout} s"


def rows_in(path: str, start: str, end: str) -> tuple[list[str], list[dict]]:
    if not os.path.exists(path):
        return [], []
    with open(path, newline="", encoding="utf-8") as fh:
        r = csv.DictReader(fh)
        return list(r.fieldnames or []), [x for x in r if start <= (x.get("date") or "") <= end]


def write_csv(path: str, cols: list[str], rows: list[dict]) -> None:
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)


def plan_files(start: str, end: str) -> list[str]:
    out = []
    for f in sorted(glob.glob(os.path.join(ROOT, "archive", "week_plans", "*.py"))) + [os.path.join(ROOT, "brain_current_week_plan.py")]:
        try:
            days = [d for d in (runpy.run_path(f).get("plan") or {}).get("days", {}) if d[:2] == "20"]
        except Exception:
            continue
        if days and min(days) <= end and max(days) >= start and f not in out:
            out.append(f)
    return out


def previous_review_folder(rid: str) -> str | None:
    folders = sorted(d for d in glob.glob(os.path.join(ROOT, "reviews", "*")) if os.path.isdir(d)
                     and "-deep" not in d and "calories" not in d and os.path.basename(d) < rid)
    return folders[-1] if folders else None


def build(day: date, garmin: bool = True) -> str:
    r = rc.review_for(day)
    out = os.path.join(ROOT, r["folder"], "packet")
    os.makedirs(out, exist_ok=True)
    start, end = r["start"], r["end"]
    days = (date.fromisoformat(end) - date.fromisoformat(start)).days + 1
    lines, gaps = [], []
    late = (day - date.fromisoformat(r["review_day"])).days
    if late > 0:
        gaps.append(f"Built {late} days after the review day: the tracker, block audit and strength outputs run "
                    f"up to {day.isoformat()}, not {end}. The ledger, week plans, nutrition audit and sleep are cut at {end}.")

    if garmin:
        jobs = [("tracker.txt", ["core_progress_tracker.py", "--no-write"], "progress tracker"),
                ("block_auditor.txt", ["core_block_auditor.py"], "3-week block audit (ends today)"),
                ("nutrition_audit.txt", ["sensor_nutrition_audit.py", str(days), end], f"nutrition audit, {days} days to {end}"),
                ("strength.txt", ["core_strength_progression.py", "--days", str(max(days, 90))], "strength progression"),
                ("sleep.txt", ["core_sleep_analysis.py", "--days", str(days), "--end", end], f"sleep analysis, {days} nights to {end}"),
                ("plan_checks.txt", ["core_plan_checks.py"], "plan checks")]
        for name, cmd, label in jobs:
            code, text = run(cmd)
            with open(os.path.join(out, name), "w", encoding="utf-8") as fh:
                fh.write(text + "\n")
            lines.append(f"| `{name}` | {label} | exit {code} |")
            if code != 0:
                gaps.append(f"{label}: exit {code} ({(text.splitlines() or ['no output'])[-1][:150]})")
            if "[GARMIN AUTH ERROR]" in text:
                gaps.append("Garmin token rejected: the Garmin outputs above are missing. Renew the token (CLAUDE.md).")
                break
    else:
        gaps.append("Built without Garmin (--no-garmin): tracker, audits, strength and sleep outputs are missing.")

    code, text = run(["scripts/telemetry_review.py", "--today", r["review_day"], "--out", os.path.join(out, "telemetry")])
    lines.append(f"| `telemetry/` | telemetry and history rundown as of {r['review_day']} (repo files) | exit {code} |")
    if code != 0:
        gaps.append(f"telemetry rundown: exit {code}")

    os.makedirs(os.path.join(out, "ledger"), exist_ok=True)
    for name in ("activities.csv", "daily.csv", "plan.csv"):
        cols, rows = rows_in(os.path.join(ROOT, "data", "ledger", name), start, end)
        if cols:
            write_csv(os.path.join(out, "ledger", name), cols, rows)
            lines.append(f"| `ledger/{name}` | {len(rows)} rows, {start} to {end} | |")
            if name == "activities.csv":
                runs = [x for x in rows if x.get("type") in RUN_TYPES]
                write_csv(os.path.join(out, "ledger", "runs.csv"),
                          ["date", "start", "name", "km", "moving_min", "avg_hr", "aerobic_te", "anaerobic_te",
                           "heat_index_c", "climb_per_km", "rpe", "feel", "treadmill"], runs)
                lines.append(f"| `ledger/runs.csv` | {len(runs)} runs (shoe and location are in the week plans) | |")
        else:
            gaps.append(f"data/ledger/{name} missing")

    os.makedirs(os.path.join(out, "week_plans"), exist_ok=True)
    plans = plan_files(start, end)
    for f in plans:
        shutil.copy(f, os.path.join(out, "week_plans", os.path.basename(f)))
    lines.append(f"| `week_plans/` | {len(plans)} week plans overlapping the period | |")

    reports = sorted(f for f in glob.glob(os.path.join(ROOT, "reports", "models", "*.md"))
                     if os.path.basename(f)[:10] <= r["review_day"])
    if reports:
        shutil.copy(reports[-1], os.path.join(out, "models.md"))
        lines.append(f"| `models.md` | weekly model report {os.path.basename(reports[-1])[:10]} | |")
    prev = previous_review_folder(r["id"])
    if prev and os.path.exists(os.path.join(prev, "decision.md")):
        shutil.copy(os.path.join(prev, "decision.md"), os.path.join(out, "previous_decision.md"))
        lines.append(f"| `previous_decision.md` | {os.path.basename(prev)} decision: score what was agreed | |")
    else:
        gaps.append("no previous decision.md found")

    readme = [f"# {r['kind'].capitalize()} review {r['id']}: packet", "",
              f"Training weeks {start} to {end} ({', '.join(r['months'])}); review day {r['review_day']}. Built "
              f"{rc.today_pht().isoformat()} by `scripts/review_packet.py`. Both agents analyse exactly these files "
              "(docs/REVIEW_PROTOCOL.md); never rebuild it once an analysis has started.", "",
              "Also read: CLAUDE.md, brain_knowledge_base.md (injuries, Rule 14 wrist), brain_decision_log.md, "
              "knowledge_base/PRINCIPLES.md, knowledge_base/RESEARCH_LOG.md.", "",
              "| File | Contents | Run |", "|---|---|---|", *lines, "", "## Data gaps"]
    readme += [f"- {g}" for g in gaps] or ["- none"]
    with open(os.path.join(out, "README.md"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(readme) + "\n")
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--date", help="YYYY-MM-DD (default: today, PHT)")
    ap.add_argument("--no-garmin", action="store_true", help="repo files only (tests, or a broken token)")
    args = ap.parse_args(argv)
    day = date.fromisoformat(args.date) if args.date else rc.today_pht()
    r = rc.review_for(day)
    if rc.status(r)["packet"]:
        print(f"{r['folder']}/packet already exists: not rebuilt (both agents analyse the same numbers).")
        return 0
    print(f"Building {r['folder']}/packet/ ({r['kind']}, {r['start']} to {r['end']})")
    out = build(day, garmin=not args.no_garmin)
    print(open(os.path.join(out, "README.md"), encoding="utf-8").read())
    return 0


if __name__ == "__main__":
    sys.exit(main())
