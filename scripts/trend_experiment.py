"""Pre-registered training experiments, scored by the fitness trend model (spec 2026-12-12, section 6).

Write down what a training block should do to fitness BEFORE it starts; the Sunday retrain scores it after it ends.

    python scripts/trend_experiment.py --register --name strides-3x --start 2026-12-14 --end 2027-02-07 \\
        --predict "rate <= -5" [--note "strides 3x a week"]
    python scripts/trend_experiment.py --power --weeks 8      # smallest change an 8-week block could show
    python scripts/trend_experiment.py --score-due            # score finished blocks (learn_weekly runs this)
    python scripts/trend_experiment.py --list

Rule: "rate <op> NUMBER" in s/km per month at 150 bpm (negative = getting faster), op one of <= >= < >.
Scoring uses the smoothed fitness level at the start and end of the block (trend_model.change) with a conservative
95 % range: held = the whole range meets the rule, failed = none of it does, otherwise unclear; fewer than 4 steady runs
in the block = not enough data. A block can't start in the past, and a result is written once.

The coach proposes an experiment at planning, the athlete agrees, then it is registered. A headless run never registers one.
Results inform planning like any other evidence; they never change a gate, a limit or the athlete's rules.
"""

from __future__ import annotations

import argparse
import json
import math
import operator
import os
import re
import sys
from datetime import date, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
for _p in (HERE, os.path.dirname(HERE)):
    if _p not in sys.path:
        sys.path.insert(0, _p)
import trend_model as tm  # noqa: E402

EXP_DIR = os.path.join(os.path.dirname(HERE), "data", "experiments")
MIN_BLOCK_RUNS = 4
OPS = {"<=": operator.le, ">=": operator.ge, "<": operator.lt, ">": operator.gt}
RULE = re.compile(r"^\s*rate\s*(<=|>=|<|>)\s*([+-]?\d+(?:\.\d+)?)\s*$")


def parse_rule(rule: str) -> tuple[str, float]:
    m = RULE.match(rule or "")
    if not m:
        raise ValueError(f"rule must look like 'rate <= -5' (s/km per month), got {rule!r}")
    return m.group(1), float(m.group(2))


def register(name: str, start: date, end: date, rule: str, note: str, today: date, folder: str = EXP_DIR) -> str:
    if not re.fullmatch(r"[A-Za-z0-9_-]+", name or ""):
        raise ValueError("name: letters, digits, - and _ only")
    if start < today:
        raise ValueError("an experiment can't start in the past: register it before the block begins")
    if end <= start:
        raise ValueError("end must be after start")
    parse_rule(rule)
    path = os.path.join(folder, f"{name}.json")
    if os.path.exists(path):
        raise ValueError(f"{name} is already registered")
    saved = tm.load()
    exp = {"name": name, "start": start.isoformat(), "end": end.isoformat(), "rule": rule.strip(), "note": note,
           "registered": today.isoformat(), "model_now": saved["now"] if saved else None}
    os.makedirs(folder, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(exp, fh, indent=1)
        fh.write("\n")
    return path


def score(exp: dict, model: dict) -> dict:
    op, threshold = parse_rule(exp["rule"])
    c = tm.change(model, date.fromisoformat(exp["start"]), date.fromisoformat(exp["end"]))
    if c is None or c["runs"] < MIN_BLOCK_RUNS:
        return {"result": "not enough data", "runs": c["runs"] if c else 0}
    meets = [OPS[op](v, threshold) for v in (c["low"], c["high"])]
    result = "held" if all(meets) else "failed" if not any(meets) else "unclear"
    return {"result": result, "runs": c["runs"], "rate_s_month": round(c["s_month"], 1),
            "low": round(c["low"], 1), "high": round(c["high"], 1)}


def power(weeks: int, runs_per_week: float, resid_sd: float, level: float) -> float:
    """Smallest change in s/km per month between two blocks of `weeks` that the data could show (80 % power,
    two-sided 5 %), for runs_per_week steady runs and run-to-run noise resid_sd (EF units)."""
    se = resid_sd / math.sqrt(runs_per_week * weeks ** 3 / 12)
    return abs(tm.rate_s_per_month(2.8 * math.sqrt(2) * se, level))


def _all(folder):
    if not os.path.isdir(folder):
        return []
    out = []
    for fn in sorted(os.listdir(folder)):
        if fn.endswith(".json"):
            with open(os.path.join(folder, fn), encoding="utf-8") as fh:
                out.append((os.path.join(folder, fn), json.load(fh)))
    return out


def score_due(model: dict, today: date, folder: str = EXP_DIR) -> list[dict]:
    done = []
    for path, exp in _all(folder):
        if exp.get("result") or date.fromisoformat(exp["end"]) >= today:
            continue
        exp["result"] = score(exp, model)
        exp["scored"] = today.isoformat()
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(exp, fh, indent=1)
            fh.write("\n")
        done.append(exp)
    return done


def main(argv=None) -> int:
    from core_common import today_pht
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--register", action="store_true")
    g.add_argument("--power", action="store_true")
    g.add_argument("--score-due", action="store_true")
    g.add_argument("--list", action="store_true")
    ap.add_argument("--name"); ap.add_argument("--start"); ap.add_argument("--end")
    ap.add_argument("--predict", help='e.g. "rate <= -5" (s/km per month)')
    ap.add_argument("--note", default="")
    ap.add_argument("--weeks", type=int, default=8)
    args = ap.parse_args(argv)
    today = today_pht()
    model = tm.load()
    if args.register:
        try:
            path = register(args.name, date.fromisoformat(args.start), date.fromisoformat(args.end), args.predict,
                            args.note, today)
        except (TypeError, ValueError) as e:
            print(f"[EXPERIMENT] Not registered: {e}")
            return 1
        print(f"[EXPERIMENT] Registered {path}")
        return 0
    if model is None:
        print("[EXPERIMENT] No fitness trend model yet: run scripts/learn_weekly.py first.")
        return 1
    if args.power:
        recent = [r for r in model["runs"] if r["date"] > (today - timedelta(weeks=12)).isoformat()]
        rpw = max(len(recent) / 12, 0.5)
        x = power(args.weeks, rpw, math.sqrt(model["params"]["r"]), model["now"]["level"])
        print(f"[EXPERIMENT] A {args.weeks}-week block at {rpw:.1f} steady runs a week can show a change of about "
              f"{x:.1f} s/km per month or more; smaller effects will score 'unclear'.")
        return 0
    if args.score_due:
        for exp in score_due(model, today):
            print(f"[EXPERIMENT] {exp['name']}: {exp['result']['result']} {exp['result']}")
        return 0
    for _, exp in _all(EXP_DIR):
        print(f"- {exp['name']}: {exp['start']}..{exp['end']} {exp['rule']} -> {exp.get('result', 'pending')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
