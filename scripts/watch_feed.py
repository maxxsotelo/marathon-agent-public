"""Watch-face feed: the small JSON the Garmin watch face reads (FR165 M1).

    python scripts/watch_feed.py [--root PATH] [--now ISO] [--out PATH]

Reads (from --root, default the repo root; no Garmin login, standard library only):
  brain_current_week_plan.py     the week plan: days, gates, load target
  data/ledger/plan.csv           the coach's morning snapshot of each day's planned km
  data/ledger/activities.csv     what was actually done (km per day, lifts, last workout)
  reports/morning/<today>.json   the morning check's gate verdicts and sleep score (may be missing)

Writes compact ASCII JSON (stdout, or --out) of at most MAX_BYTES: week block, today, tomorrow, last
workout, sleep. A verdict is never invented: no sidecar for today = "pending", a gate the morning check
did not see = "recheck". Exit 1 with "[FEED TOO BIG]" on stderr when over the cap. All dates are PHT.
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import runpy
import sys
import unicodedata
from datetime import date, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core_common import PHT, RUN_TYPE_KEYS, now_pht  # noqa: E402

MAX_BYTES = 2048
STALE_AFTER_H = 20
TOL = 0.10
MAX_SESSIONS = 4
LABEL_MAX = 28
STARS = {"easy": 2, "hard": 4, "long": 5, "lift": 0, "rest": 0}

RUN_GATES = {"easy", "recovery", "long_run", "tempo", "intervals"}
LIFT_GATES = {"upper_body", "legs_heavy", "legs_light", "core"}
HARD_INTENSITY = {"marathon", "threshold", "vo2max"}
NOT_WORKOUTS = {"walking", "breathwork"}


def clean_label(s: str, limit: int = LABEL_MAX) -> str:
    s = re.sub(r"^\s*W\d+D\d+:\s*", "", s)
    s = re.sub(r"\s*\[(Mon|Tue|Wed|Thu|Fri|Sat|Sun)\]\s*$", "", s)
    s = s.replace("—", "-").replace("–", "-")
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode("ascii")
    s = re.sub(r"\s+", " ", s).strip()
    return s[:limit].rstrip()


def session_kind(gate_type: str) -> str:
    if gate_type in RUN_GATES:
        return "run"
    return "lift" if gate_type in LIFT_GATES else "other"


def day_type(gates: list[dict]) -> str:
    runs = [g for g in gates if session_kind(g.get("type", "")) == "run"]
    if any(g.get("type") == "long_run" for g in gates):
        return "long"
    if any(g.get("type") in ("tempo", "intervals") or g.get("intensity") in HARD_INTENSITY for g in runs):
        return "hard"
    if runs:
        return "easy"
    if any(session_kind(g.get("type", "")) == "lift" for g in gates):
        return "lift"
    return "easy" if gates else "rest"


def _read_csv(path: Path) -> list[dict]:
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def load_inputs(root: Path, today: date) -> dict:
    root = Path(root)
    side = root / "reports" / "morning" / f"{today.isoformat()}.json"
    return {
        "plan_mod": runpy.run_path(str(root / "brain_current_week_plan.py")),
        "plan_rows": _read_csv(root / "data" / "ledger" / "plan.csv"),
        "activities": _read_csv(root / "data" / "ledger" / "activities.csv"),
        "sidecar": json.loads(side.read_text(encoding="utf-8")) if side.exists() else None,
    }


def _num(v) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0


def _plan_km(iso: str, day: dict, rows: dict) -> float:
    row = rows.get(iso)
    if row and row.get("plan_source") == "snapshot" and row.get("planned_km", "") != "":
        return float(row["planned_km"])
    return float(day.get("run_km", 0.0))


def _week_block(plan: dict, rows: dict, acts: list[dict], today: date) -> dict:
    days = []
    for iso in sorted(plan["days"]):
        day = plan["days"][iso]
        gates = day.get("gates", [])
        d = date.fromisoformat(iso)
        lift = any(session_kind(g.get("type", "")) == "lift" for g in gates)
        past = d < today
        same = [a for a in acts if a["date"] == iso]
        # Past days: the coach's number from plan.csv (split runs merged); blank = the ledger does not cover the day yet.
        actual = (rows.get(iso) or {}).get("actual_km", "")
        covered = past and actual not in ("", None)
        days.append({
            "d": d.strftime("%a"), "type": day_type(gates), "plan_km": _plan_km(iso, day, rows),
            "km": round(float(actual), 2) if covered else None,
            "lift": lift,
            "lift_done": any(a["type"] == "strength_training" for a in same) if covered and lift else None,
        })
    m = re.search(r"([\d.]+)\s*km", plan.get("meta", {}).get("load_target", ""))
    target = float(m.group(1)) if m else round(sum(d["plan_km"] for d in days), 2)
    return {"target_km": target, "tol": TOL, "days": days}


def _day_block(iso: str, plan: dict, rows: dict, verdict_of) -> dict:
    day = plan["days"].get(iso)
    if day is None:
        return {"date": iso, "type": "pending"}
    gates = day.get("gates", [])
    typ = day_type(gates)
    sessions, first_run = [], True
    for g in gates[:MAX_SESSIONS]:
        kind = session_kind(g.get("type", ""))
        s = {"kind": kind, "label": clean_label(g.get("label") or g.get("type", "")),
             "min": g.get("duration"), "verdict": verdict_of(g)}
        if kind == "run" and first_run:
            s["km"] = _plan_km(iso, day, rows)
            first_run = False
        sessions.append(s)
    return {"date": iso, "type": typ, "stars": STARS[typ], "sessions": sessions}


def _last(acts: list[dict], today: date) -> dict | None:
    done = [a for a in acts if a["date"] < today.isoformat() and a["type"] not in NOT_WORKOUTS]
    if not done:
        return None
    a = max(done, key=lambda x: (x["date"], x["start"]))
    name = a["name"]
    if not re.match(r"W\d+D\d+:", name):
        name = re.sub(r"^[^:]{1,20}? - ", "", name, count=1)
    out = {"date": a["date"], "label": clean_label(name), "min": round(_num(a["moving_min"]))}
    km = _num(a["km"])
    if a["type"] in RUN_TYPE_KEYS and km > 0:
        secs = round(_num(a["moving_min"]) / km * 60)
        out["km"] = km
        out["pace"] = f"{secs // 60}:{secs % 60:02d}"
    return out


def build_feed(plan_mod: dict, plan_rows: list[dict], activities: list[dict],
               sidecar: dict | None, now: datetime) -> dict:
    plan = plan_mod["plan"]
    today = now.date()
    t_iso, tm_iso = today.isoformat(), (today + timedelta(days=1)).isoformat()
    rows = {r["date"]: r for r in plan_rows}
    fresh = sidecar if sidecar and sidecar.get("date") == t_iso else None
    by_label = {g.get("label"): g.get("verdict") for g in (fresh or {}).get("gates", [])}

    def today_verdict(g: dict) -> str:
        if g.get("verdict") == "downgraded":
            return "downgraded"
        if fresh is None:
            return "pending"
        return by_label.get(g.get("label") or g.get("type"), "recheck")

    return {
        "v": 1,
        "gen": now.astimezone(PHT).strftime("%Y-%m-%dT%H:%M+08:00"),
        "stale_after_h": STALE_AFTER_H,
        "week": {"start": plan_mod["week_start"], **_week_block(plan, rows, activities, today)},
        "today": _day_block(t_iso, plan, rows, today_verdict),
        "tomorrow": _day_block(tm_iso, plan, rows, lambda g: "provisional"),
        "last": _last(activities, today),
        "sleep": fresh.get("sleep_score") if fresh else None,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Build the watch-face feed JSON.")
    ap.add_argument("--root", default=str(ROOT))
    ap.add_argument("--now", default=None, help="ISO time, e.g. 2026-12-11T07:30+08:00")
    ap.add_argument("--out", default=None)
    args = ap.parse_args(argv)
    now = datetime.fromisoformat(args.now) if args.now else now_pht()
    now = now.replace(tzinfo=PHT) if now.tzinfo is None else now.astimezone(PHT)
    inp = load_inputs(Path(args.root), now.date())
    text = json.dumps(build_feed(inp["plan_mod"], inp["plan_rows"], inp["activities"], inp["sidecar"], now),
                      separators=(",", ":"), ensure_ascii=True)
    size = len(text.encode("utf-8"))
    if size > MAX_BYTES:
        print(f"[FEED TOO BIG] {size} bytes", file=sys.stderr)
        return 1
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
    else:
        print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
