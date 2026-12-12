"""
scripts/detect_breakthrough.py — does this week earn a Breakthrough PDF?
========================================================================
Checks the Breakthrough Week triggers in reports/yearbook/README.md against files already in
the repo (no Garmin login, no AI), so a qualifying week is never missed and a normal week
never gets a PDF by enthusiasm:

  week plan              brain_current_week_plan.py or archive/week_plans/*.py
  brain_athlete_history  Garmin personal records (dates) and the milestone ledger
  brain_strength_records "**PR**" rows of the week
  reports/scorecard_*    long-run control (decoupling, time in zone) and stride checks

Each trigger is reported as one of:
  CONFIRMED   the files prove it
  CONFIRM?    the files point to it, but the README asks for proof the repo cannot hold
              (Strava leaderboard, calibrated equipment, a 15K/10-mile best): the athlete confirms
  no          not met

Verdict (README rule: 1 Tier-1 event, or 2+ Tier-2 events):
  QUALIFIES   on confirmed triggers alone
  CANDIDATE   only if the "CONFIRM?" items are confirmed
  NORMAL WEEK no PDF: the week stays in the scorecards and the history file

Usage:
    python scripts/detect_breakthrough.py [--week-plan PATH] [--json]
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

import build_achievement_pdf as bap  # noqa: E402

REPO_ROOT = bap.REPO_ROOT

# Tier 1 thresholds (reports/yearbook/README.md)
RACE_PR_LABELS = ("5 km", "10 km", "Half marathon", "Marathon")      # Garmin's own PR types
MILESTONE_BANDS = ("32 km+", "35 km+", "Marathon+")
BENCH_KG, DEADLIFT_KG, PULLUP_REPS = 100.0, 140.0, 20
# Tier 2 thresholds
LONG_RUN_KM, MAX_DECOUPLING_PCT, HEAT_INDEX_C = 16.0, 2.5, 30.0
PR_CLUSTER = 2

CONFIRMED, MAYBE, NO = "CONFIRMED", "CONFIRM?", "no"


is_pr_note = bap.is_pr_note


def week_dates(wp: dict[str, Any]) -> list[str]:
    return sorted(d for d in wp["days"] if re.fullmatch(r"\d{4}-\d{2}-\d{2}", d))


def parse_garmin_prs(history_text: str) -> list[tuple[str, str, str]]:
    """(record, value, date) rows of the "Garmin personal records" table."""
    rows, lines = [], history_text.splitlines()
    for i, line in enumerate(lines):
        if line.startswith("| Record | Value | Date |"):
            for row in lines[i + 2:]:
                if not row.startswith("|"):
                    break
                cells = [c.strip() for c in row.strip().strip("|").split("|")]
                if len(cells) >= 3:
                    rows.append((cells[0], cells[1], cells[2]))
    return rows


def parse_milestones(history_text: str) -> dict[str, str]:
    """{band: date of the first run in that band, or 'never'} from the milestone ledger."""
    out, lines = {}, history_text.splitlines()
    for i, line in enumerate(lines):
        if line.startswith("| Distance | Runs | First |"):
            for row in lines[i + 2:]:
                if not row.startswith("|"):
                    break
                cells = [c.strip() for c in row.strip().strip("|").split("|")]
                if len(cells) >= 3:
                    out[cells[0]] = cells[2]
    return out


def top_set(sets_text: str) -> tuple[float, int]:
    """Heaviest weight and most reps among sets written like '90x5, 95x3' or 'BWx16'."""
    best_w, best_r = 0.0, 0
    for w, r in re.findall(r"(BW|\d+(?:\.\d+)?)\s*[x×]\s*(\d+)", sets_text):
        best_r = max(best_r, int(r))
        if w != "BW":
            best_w = max(best_w, float(w))
    return best_w, best_r


def _pct(text: str) -> float | None:
    m = re.search(r"([\d.]+)\s*%", text or "")
    return float(m.group(1)) if m else None


def _heat_index_max(text: str) -> float | None:
    nums = [float(x) for x in re.findall(r"\d+(?:\.\d+)?", text or "")]
    return max(nums) if nums else None


def detect(repo_root: Path, week_plan_path: Path) -> dict[str, Any]:
    wp = bap.parse_week_plan(week_plan_path)
    dates = week_dates(wp)
    in_week = set(dates)
    history_text = (repo_root / "brain_athlete_history.md").read_text(encoding="utf-8")
    strength = [r for r in bap.parse_strength_records(repo_root / "brain_strength_records.md")
                if r.get("Date") in in_week]
    scorecards = []
    for d in dates:
        path = bap.find_scorecard_for_date(repo_root, d)
        if path:
            scorecards.append(bap.parse_scorecard(path))

    triggers: list[dict[str, str]] = []

    def add(tier: int, name: str, status: str, evidence: str):
        triggers.append({"tier": str(tier), "name": name, "status": status, "evidence": evidence})

    # ── Tier 1 ────────────────────────────────────────────────────────────
    race_prs = [f"{rec} {val} ({day})" for rec, val, day in parse_garmin_prs(history_text)
                if rec in RACE_PR_LABELS and day in in_week]
    pr_names = [f"{sc['date']} \"{sc['session_title'].strip(' ,')}\"" for sc in scorecards
                if re.search(r"\bPRs?\b|\bPB\b", sc.get("session_title", ""))]
    # Strava renames don't reach Garmin's title: also look at the week plan's done days (e.g. Nov 21:
    # "... | Strava 15K & 10-Mile PRs"), at a race distance only.
    for d in dates:
        label = str((wp["days"].get(d) or {}).get("label") or "")
        if any(n.startswith(d) for n in pr_names):          # a scorecard title already named it
            continue
        if re.search(r"\bPRs?\b|\bPB\b", label) and re.search(r"\b(5K|10K|15K|10[- ]?mile|half|marathon)\b", label, re.I):
            pr_names.append(f"{d} \"{label.strip()[:90]}\" (week plan)")
    if race_prs:
        add(1, "All-time distance PR", CONFIRMED, "Garmin personal record this week: " + "; ".join(race_prs))
    elif pr_names:
        add(1, "All-time distance PR", MAYBE,
            "Run named as a PR: " + "; ".join(pr_names) +
            ". Garmin keeps no 15K / 10-mile record, so confirm the time against Strava or the previous best.")
    else:
        add(1, "All-time distance PR", NO, "No Garmin 5K / 10K / half / marathon record dated in this week.")

    firsts = [f"first {band} run on {day}" for band, day in parse_milestones(history_text).items()
              if band in MILESTONE_BANDS and day in in_week]
    add(1, "Distance milestone (32 / 35 / 42.2 km)", CONFIRMED if firsts else NO,
        "; ".join(firsts) or "No first 32 km+, 35 km+ or marathon run in the milestone ledger this week.")

    landmarks = []
    for r in strength:
        lift, (w, reps) = r.get("Lift", "").lower(), top_set(r.get("Sets (weight x reps)", ""))
        if "bench" in lift and "db" not in lift and "dumbbell" not in lift and w >= BENCH_KG:
            landmarks.append(f"{r['Lift']} {w:g} kg ({r['Date']})")
        if ("deadlift" in lift or "rdl" in lift) and w >= DEADLIFT_KG:
            landmarks.append(f"{r['Lift']} {w:g} kg ({r['Date']})")
        if "pull-up" in lift and "weighted" not in lift and reps >= PULLUP_REPS:
            landmarks.append(f"{r['Lift']} BW x {reps} ({r['Date']})")
    add(1, "Major strength landmark", MAYBE if landmarks else NO,
        ("; ".join(landmarks) + ". The README asks for a calibrated barbell / strict reps: confirm.") if landmarks
        else f"No bench >= {BENCH_KG:g} kg, deadlift/RDL >= {DEADLIFT_KG:g} kg or {PULLUP_REPS} pull-ups logged this week.")

    # ── Tier 2 ────────────────────────────────────────────────────────────
    mastery = []
    for sc in scorecards:
        try:
            km = float(sc["distance_km"])
        except ValueError:
            continue
        dec = _pct(sc.get("decoupling", ""))
        hot_zone_pct = sum(z["pct"] for z in sc.get("zones", []) if z["zone"] in ("Z3", "Z4", "Z5"))
        if km < LONG_RUN_KM or dec is None or not sc.get("zones"):
            continue
        day = wp["days"].get(sc["date"], {})
        heat = _heat_index_max(sc.get("heat_index", ""))
        loaded = bool(day.get("gym")) or (heat is not None and heat > HEAT_INDEX_C)
        if dec < MAX_DECOUPLING_PCT and hot_zone_pct == 0 and loaded:
            why = "gym session the same day" if day.get("gym") else f"heat index up to {heat:g} C"
            mastery.append(f"{sc['date']}: {km:g} km, decoupling {dec:g}%, 0% in Z3-Z5, {why}")
    add(2, "Pre-fatigued or heat long-run mastery", CONFIRMED if mastery else NO,
        "; ".join(mastery) or f"No {LONG_RUN_KM:g} km+ scorecard with decoupling < {MAX_DECOUPLING_PCT}% and 0% Z3-Z5 "
                              "after lifting or in heat.")

    prs = [f"{r['Lift']} ({r['Date']})" for r in strength if is_pr_note(r.get("Notes", ""))]
    add(2, "Multi-lift PR cluster", CONFIRMED if len(prs) >= PR_CLUSTER else NO,
        (f"{len(prs)} lifts marked **PR**: " + ", ".join(prs)) if prs else "No **PR** rows in the strength log this week.")

    speed = []
    for sc in scorecards:
        strides = sc.get("strides", [])
        if strides and all(s.get("result") == "PASS" for s in strides) and \
                sc.get("terrain_label", "").lower() in ("rolling", "hilly"):
            speed.append(f"{sc['date']}: {len(strides)}/{len(strides)} strides PASS on {sc['terrain_label']} terrain")
    add(2, "Quality speed + leaderboard proof", MAYBE if speed else NO,
        ("; ".join(speed) + ". Needs a Top-5 all-time Strava segment finish too: confirm.") if speed
        else "No scorecard with a 100% stride pass rate on rolling or hilly terrain.")

    add(2, "Grit turnaround", NO,
        "Not measurable from the files: the athlete and the coach decide (count it by hand if it applies).")

    def count(tier: int, statuses: tuple[str, ...]) -> int:
        return sum(1 for t in triggers if t["tier"] == str(tier) and t["status"] in statuses)

    sure = count(1, (CONFIRMED,)) >= 1 or count(2, (CONFIRMED,)) >= 2
    maybe = count(1, (CONFIRMED, MAYBE)) >= 1 or count(2, (CONFIRMED, MAYBE)) >= 2
    verdict = "QUALIFIES" if sure else "CANDIDATE" if maybe else "NORMAL WEEK"
    # Issues are numbered by training week ("Week 21" in the plan's phase), as in 2026-W21.
    wk = re.search(r"\bWeek\s+(\d+)\b", str(wp["meta"].get("phase", "")))
    year = dates[0][:4] if dates else ""
    issue_id = f"{year}-W{int(wk.group(1)):02d}" if (wk and year) else ""
    return {
        "week": wp["meta"].get("week") or (f"{dates[0]} to {dates[-1]}" if dates else "?"),
        "issue_id": issue_id,
        "verdict": verdict,
        "tier1_confirmed": count(1, (CONFIRMED,)),
        "tier2_confirmed": count(2, (CONFIRMED,)),
        "scorecards": [sc["date"] for sc in scorecards],
        "week_plan": str(week_plan_path.relative_to(repo_root)) if week_plan_path.is_relative_to(repo_root)
        else str(week_plan_path),
        "triggers": triggers,
    }


def render(res: dict[str, Any]) -> str:
    lines = [f"Breakthrough check: {res['week']}",
             f"VERDICT: {res['verdict']} (Tier 1 confirmed: {res['tier1_confirmed']}, "
             f"Tier 2 confirmed: {res['tier2_confirmed']}; rule: 1 Tier-1 or 2+ Tier-2)"]
    for t in res["triggers"]:
        lines.append(f"  [{t['status']:<9}] Tier {t['tier']} {t['name']}: {t['evidence']}")
    if not res["scorecards"]:
        lines.append("  Note: no scorecards for this week, so the run triggers could not be checked.")
    if res["verdict"] == "NORMAL WEEK":
        lines.append("No PDF: this week stays in the scorecards and the history file.")
    else:
        issue = res["issue_id"] or "<issue>"
        lines.append(f"Build it: python scripts/build_achievement_pdf.py --mode breakthrough --week-plan {res['week_plan']} "
                     f"--spec reports/yearbook/specs/{issue}_breakthrough.json --out reports/yearbook/{issue}_breakthrough.pdf")
        if res["verdict"] == "CANDIDATE":
            lines.append("CANDIDATE only: confirm the 'CONFIRM?' items with the athlete first.")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Check the Breakthrough Week triggers for a week plan.")
    ap.add_argument("--week-plan", default="brain_current_week_plan.py")
    ap.add_argument("--json", action="store_true", help="print the result as JSON")
    args = ap.parse_args(argv)
    path = Path(args.week_plan)
    if not path.is_absolute():
        path = REPO_ROOT / path
    res = detect(REPO_ROOT, path)
    print(json.dumps(res, indent=2) if args.json else render(res))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
