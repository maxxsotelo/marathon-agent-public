"""Stride audit: how the athlete gets faster, longer steps or quicker steps, from steady 10-s segments (read-only).

    python scripts/hr_zone_audit.py --stride [--since 2025-12-12] [--min-minutes 15]

Whole-run averages mix warm-ups, floats and cooldowns, so this reads each outdoor run second by second
(Garmin speed and cadence) and keeps only steady 10-s segments: speed varies under 5 %, cadence 140+ spm the whole
time, speed 2.2-7.5 m/s and step length 0.6-2.3 m (drops GPS spikes). Strides, threshold reps and long-run surges
all count, at their real speed. Outputs:
  - cadence and step length by speed band (8 km/h up to 20+ km/h);
  - the share of extra speed that comes from step length vs cadence (log-log slope), over all segments and over
    the fast range only (12 km/h+, the quality speeds);
  - long runs (16 km+): last third vs first third at the same speed band (what fatigue does).
Pre-registered reading (set before the run): fast-range cadence share >= 0.5 = cadence-driven at speed;
<= 0.35 = stride-driven; in between = mixed.
Writes reports/stride_audit/<date>.md and .json. It changes nothing.
"""

from __future__ import annotations

import json
import math
import os
import statistics as st
import time

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SEG_S = 10
BANDS = [(8, 9.5), (9.5, 10.5), (10.5, 11.5), (11.5, 12.5), (12.5, 13.5), (13.5, 15), (15, 17), (17, 20), (20, 27)]
FAST_KMH = 12.0
LONG_KM = 16.0


def per_second(pts) -> list[tuple[float, float]]:
    """(speed m/s, cadence spm) per whole second, from (t, hr, speed, cadence) points; gaps stay gaps (None)."""
    by = {}
    for t, _hr, v, c in pts:
        by[int(t)] = (v, c)
    if not by:
        return []
    t0, t1 = min(by), max(by)
    return [by.get(s) for s in range(t0, t1 + 1)]


def segments(pts) -> list[dict]:
    """Steady, non-overlapping 10-s segments: {'frac': position in run 0-1, 'v': m/s, 'cad': spm, 'step': m}."""
    sec = per_second(pts)
    n = len(sec)
    out = []
    for i in range(0, n - SEG_S + 1, SEG_S):
        w = sec[i:i + SEG_S]
        if any(x is None for x in w):
            continue
        vs = [x[0] for x in w]
        cs = [x[1] for x in w]
        if min(cs) < 140 or min(vs) <= 0:
            continue
        v, c = st.mean(vs), st.mean(cs)
        if not 2.2 <= v <= 7.5 or st.pstdev(vs) / v > 0.05:
            continue
        step = v * 60 / c
        if not 0.6 <= step <= 2.3:
            continue
        out.append({"frac": round(i / max(n - 1, 1), 3), "v": round(v, 3), "cad": round(c, 1), "step": round(step, 3)})
    return out


def cadence_share(segs) -> dict | None:
    """Slope of log(cadence) on log(speed): the share of extra speed from cadence (rest = step length)."""
    if len(segs) < 20:
        return None
    x = np.log([s["v"] for s in segs])
    y = np.log([s["cad"] for s in segs])
    if np.ptp(x) < 0.1:
        return None
    b, a = np.polyfit(x, y, 1)
    resid = y - (a + b * x)
    se = math.sqrt(float(np.sum(resid ** 2)) / (len(x) - 2) / float(np.sum((x - x.mean()) ** 2)))
    return {"cadence_share": round(float(b), 3), "step_share": round(1 - float(b), 3), "se": round(se, 3), "n": len(segs)}


def band_table(segs) -> list[dict]:
    rows = []
    for lo, hi in BANDS:
        b = [s for s in segs if lo <= s["v"] * 3.6 < hi]
        if b:
            rows.append({"band": f"{lo}-{hi}", "n": len(b), "cad": round(st.median(s["cad"] for s in b)),
                         "step": round(st.median(s["step"] for s in b), 2)})
    return rows


def fatigue(runs) -> list[dict]:
    """Long runs: last third vs first third, same speed band, pooled (medians)."""
    rows = []
    for lo, hi in BANDS:
        early = [s for r in runs for s in r["segs"] if s["frac"] < 1 / 3 and lo <= s["v"] * 3.6 < hi]
        late = [s for r in runs for s in r["segs"] if s["frac"] > 2 / 3 and lo <= s["v"] * 3.6 < hi]
        if len(early) >= 10 and len(late) >= 10:
            rows.append({"band": f"{lo}-{hi}", "n_early": len(early), "n_late": len(late),
                         "cad_early": round(st.median(s["cad"] for s in early)),
                         "cad_late": round(st.median(s["cad"] for s in late)),
                         "step_early": round(st.median(s["step"] for s in early), 2),
                         "step_late": round(st.median(s["step"] for s in late), 2)})
    return rows


def verdict(share: dict | None) -> str:
    if not share:
        return "not enough fast segments to say"
    c = share["cadence_share"]
    if c >= 0.5:
        return "cadence-driven at speed"
    if c <= 0.35:
        return "stride-driven at speed"
    return "mixed at speed"


def summarise(runs) -> dict:
    allsegs = [s for r in runs for s in r["segs"]]
    fast = [s for s in allsegs if s["v"] * 3.6 >= FAST_KMH]
    longs = [r for r in runs if (r.get("km") or 0) >= LONG_KM]
    fs = cadence_share(fast)
    return {"runs": len(runs), "segments": len(allsegs), "bands": band_table(allsegs),
            "all": cadence_share(allsegs), "fast": fs, "verdict": verdict(fs),
            "fatigue": fatigue(longs), "long_runs": len(longs)}


def report(s: dict, since: str, today) -> str:
    L = [f"# Stride audit ({today.isoformat()})", "",
         f"{s['runs']} outdoor runs since {since}, {s['segments']} steady 10-s segments (strides, reps and surges at "
         "their real speed). Read-only.", "",
         "| Speed (km/h) | Segments | Cadence (spm) | Step length (m) |", "|---|---|---|---|"]
    L += [f"| {b['band']} | {b['n']} | {b['cad']} | {b['step']} |" for b in s["bands"]]
    L.append("")
    for key, label in (("all", "All speeds"), ("fast", f"Fast range ({FAST_KMH:g} km/h+)")):
        x = s[key]
        L.append(f"- **{label}:** " + (f"{x['step_share'] * 100:.0f} % of extra speed from step length, "
                                       f"{x['cadence_share'] * 100:.0f} % from cadence (± {x['se'] * 100:.0f}, "
                                       f"{x['n']} segments)" if x else "not enough segments"))
    L += [f"- **Verdict (pre-registered cut-offs):** {s['verdict']}", "",
          f"## Long runs ({s['long_runs']} of {LONG_KM:g} km+): last third vs first third, same speed", "",
          "| Speed (km/h) | Segments early / late | Cadence early -> late | Step early -> late |", "|---|---|---|---|"]
    L += [f"| {f['band']} | {f['n_early']} / {f['n_late']} | {f['cad_early']} -> {f['cad_late']} | "
          f"{f['step_early']} -> {f['step_late']} |" for f in s["fatigue"]]
    return "\n".join(L) + "\n"


def run_audit(client, cands: list[dict], pause: float, today, since: str) -> int:
    from hr_zone_audit import points
    runs = []
    print(f"{len(cands)} candidate runs")
    for n, r in enumerate(cands, 1):
        try:
            det = client.get_activity_details(int(r["activity_id"]), maxchart=10000, maxpoly=0)
            km = float(r.get("km") or 0)
            runs.append({"date": r["date"], "activity_id": r["activity_id"], "name": r.get("name") or "", "km": km,
                         "segs": segments(points(det))})
        except Exception as e:
            print(f"  skip {r['date']} {r['activity_id']}: {type(e).__name__}: {e}"[:160])
        if n % 20 == 0:
            print(f"  {n}/{len(cands)} read")
        time.sleep(pause)
    s = summarise(runs)
    out = os.path.join(ROOT, "reports", "stride_audit")
    os.makedirs(out, exist_ok=True)
    text = report(s, since, today)
    with open(os.path.join(out, f"{today.isoformat()}.md"), "w", encoding="utf-8") as fh:
        fh.write(text)
    with open(os.path.join(out, f"{today.isoformat()}.json"), "w", encoding="utf-8") as fh:
        json.dump({"summary": s, "runs": runs}, fh, default=str)
    print(text)
    return 0
