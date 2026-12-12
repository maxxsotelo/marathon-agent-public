"""Durability audit: how much heart rate drifts up at the same speed as a run goes on (read-only).

    python scripts/hr_zone_audit.py --durability [--since 2025-08-01] [--min-minutes 75]

Each outdoor run's second-by-second HR, speed and elevation is cut into 60-s bins. HR is read 30 s later than speed
(HR lags speed), the first 10 minutes are dropped (HR still rising), and so are bins under 1.8 m/s and bins in or
within 2 minutes after a stop. One regression over all runs:

    HR = run intercept + b * speed + g * grade + c_run * hours + d_run * max(0, hours - 2)

b (HR cost of speed) and g (of grade) are shared; c is each run's drift in bpm per hour at the same speed and grade;
d is the extra drift after 2 hours of running (timer time: a paused watch does not count), fitted only for runs
with 20+ clean minutes past 2 h. Run intercepts absorb a
watch that reads high or low. c / b turns drift into pace: seconds per km slower per hour at the same HR.
Friel decoupling (speed/HR, first half vs second half of the clean bins) is a second, independent read.
Writes reports/durability/<date>.md and .json (the bins too, so later analyses need no Garmin pull). It changes nothing.
"""

from __future__ import annotations

import json
import math
import os
import statistics as st
import time

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

BIN_S = 60
LAG_S = 30              # HR window starts this much later than the speed window
SKIP_S = 600            # first 10 minutes dropped
MIN_SPEED = 1.8         # m/s; slower bins are walking or stopping
STOP_SPEED = 1.8        # m/s; slower seconds (or no samples) count as stopped or walking
STOP_MIN_S = 15         # a stop is at least this long
AFTER_STOP_S = 120      # bins this close after a stop are dropped (HR recovering, not drift)
MAX_GAP_S = 5           # a sample is held at most this long
MIN_COVER_S = 45        # seconds with data needed in a bin's speed and HR windows
HINGE_H = 2.0
MIN_HINGE_BINS = 20
MIN_RUN_BINS = 20
GRADE_CLIP = 0.15
REF_PACE_S = 330        # 5:30/km, for the pace equivalent


def streams(details: dict) -> list[tuple[float, float, float, float]]:
    """(seconds from start, hr, speed m/s, elevation m or nan) from Garmin get_activity_details, sorted."""
    idx = {m["key"]: m["metricsIndex"] for m in details.get("metricDescriptors", [])}
    t, h, v, e = (idx.get(k) for k in ("directTimestamp", "directHeartRate", "directSpeed", "directElevation"))
    out = []
    for row in details.get("activityDetailMetrics", []):
        m = row.get("metrics") or []
        get = lambda i: m[i] if i is not None and i < len(m) else None
        ts, hr, sp, el = get(t), get(h), get(v), get(e)
        if ts is None or not hr or hr < 40 or sp is None:
            continue
        out.append((ts / 1000.0, float(hr), float(sp), float(el) if el is not None else math.nan))
    out.sort()
    if not out:
        return []
    t0 = out[0][0]
    return [(a - t0, b, c, d) for a, b, c, d in out]


def _per_second(pts, max_gap=MAX_GAP_S):
    n = int(pts[-1][0]) + 1
    hr, sp, el = (np.full(n, np.nan) for _ in range(3))
    for (t, h, v, e), nxt in zip(pts, list(pts[1:]) + [None]):
        a = int(t)
        z = min(int(nxt[0]), a + max_gap) if nxt else a + 1
        z = max(z, a + 1)
        hr[a:z], sp[a:z], el[a:z] = h, v, e
    return hr, sp, el


def _bad_seconds(sp):
    """Seconds inside a stop or within AFTER_STOP_S after one."""
    stopped = np.isnan(sp) | (sp < STOP_SPEED)
    bad = np.zeros(len(sp), dtype=bool)
    i = 0
    while i < len(sp):
        if stopped[i]:
            j = i
            while j < len(sp) and stopped[j]:
                j += 1
            if j - i >= STOP_MIN_S:
                bad[i:min(len(sp), j + AFTER_STOP_S)] = True
            i = j
        else:
            i += 1
    return bad


def bins(pts, lag_s: int = LAG_S) -> list[list[float]]:
    """[hours at the middle of the speed window, speed m/s, HR (lagged window), grade] per clean 60-s bin.
    Hours run on the watch's timer (seconds with samples), so time with the watch paused is not counted."""
    if len(pts) < 2:
        return []
    hr, sp, el = _per_second(pts)
    bad = _bad_seconds(sp)
    run_s = np.cumsum(~np.isnan(sp))        # timer clock: seconds with samples (a paused watch records none)
    out = []
    s = SKIP_S
    while s + lag_s + BIN_S <= len(sp):
        vw, hw = sp[s:s + BIN_S], hr[s + lag_s:s + lag_s + BIN_S]
        span_bad = bad[s:s + lag_s + BIN_S].any()
        if (not span_bad and np.count_nonzero(~np.isnan(vw)) >= MIN_COVER_S
                and np.count_nonzero(~np.isnan(hw)) >= MIN_COVER_S):
            v = float(np.nanmean(vw))
            if v >= MIN_SPEED:
                e0, e1 = el[s:s + 10], el[s + BIN_S - 10:s + BIN_S]
                dist = float(np.nansum(sp[s + 5:s + BIN_S - 5]))
                g = 0.0
                if np.count_nonzero(~np.isnan(e0)) >= 5 and np.count_nonzero(~np.isnan(e1)) >= 5 and dist > 0:
                    g = (float(np.nanmean(e1)) - float(np.nanmean(e0))) / dist
                    g = max(-GRADE_CLIP, min(GRADE_CLIP, g))
                out.append([round(float(run_s[s + BIN_S // 2]) / 3600, 4), round(v, 3), round(float(np.nanmean(hw)), 2),
                            round(g, 4)])
        s += BIN_S
    return out


def fit(runs: list[dict], use_grade: bool = True, hinge_at: float = HINGE_H,
        min_hinge_bins: int = MIN_HINGE_BINS, min_bins: int = MIN_RUN_BINS) -> dict:
    """Pooled regression; runs = [{"id", "bins"}]. Returns b, g, residual SD and per-run c, d (bpm per hour)."""
    runs = [r for r in runs if len(r["bins"]) >= min_bins]
    if not runs:
        return {"b": None, "g": None, "runs": {}, "n_bins": 0}
    shared = 2 if use_grade else 1
    cols, layout = shared, []
    for r in runs:
        hinge = sum(1 for x in r["bins"] if x[0] > hinge_at) >= min_hinge_bins
        layout.append((cols, hinge))
        cols += 3 if hinge else 2
    rows = sum(len(r["bins"]) for r in runs)
    X, y = np.zeros((rows, cols)), np.zeros(rows)
    k = 0
    for r, (c0, hinge) in zip(runs, layout):
        for h, v, hr, g in r["bins"]:
            X[k, 0] = v
            if use_grade:
                X[k, 1] = g
            X[k, c0], X[k, c0 + 1] = 1.0, h
            if hinge:
                X[k, c0 + 2] = max(0.0, h - hinge_at)
            y[k] = hr
            k += 1
    beta, *_ = np.linalg.lstsq(X, y, rcond=None)
    resid = y - X @ beta
    out = {"b": float(beta[0]), "g": float(beta[1]) if use_grade else None, "n_bins": rows,
           "resid_sd": float(np.sqrt(np.mean(resid ** 2))), "runs": {}}
    for r, (c0, hinge) in zip(runs, layout):
        hs = [x[0] for x in r["bins"]]
        out["runs"][r["id"]] = {"c": float(beta[c0 + 1]), "d": float(beta[c0 + 2]) if hinge else None,
                                "n_bins": len(hs), "bins_past_2h": sum(1 for h in hs if h > hinge_at),
                                "first_h": hs[0], "last_h": hs[-1]}
    return out


def decoupling(bs: list[list[float]]) -> float | None:
    """Friel decoupling, %: efficiency (speed/HR) of the first half of the clean bins minus the second, over the first.
    Positive = HR cost of speed rose."""
    if len(bs) < 10:
        return None
    half = len(bs) // 2
    ef = lambda part: st.mean(x[1] for x in part) / st.mean(x[2] for x in part)
    a, b = ef(bs[:half]), ef(bs[half:])
    return 100 * (a - b) / a


def pace_cost_s_per_km(c_bpm_h: float, b_bpm_per_mps: float, ref_pace_s: float = REF_PACE_S) -> float:
    """Seconds per km slower per hour at the same HR, starting from ref_pace_s."""
    v0 = 1000 / ref_pace_s
    return 1000 / (v0 - c_bpm_h / b_bpm_per_mps) - ref_pace_s


def _pace(s):
    return f"{int(s // 60)}:{int(round(s % 60)):02d}"


def summarise(res: dict) -> dict:
    cs = [r["c"] for r in res["runs"].values()]
    ds = [r["d"] for r in res["runs"].values() if r["d"] is not None]
    if not cs:
        return {"n": 0}
    q = np.percentile(cs, [25, 50, 75])
    return {"n": len(cs), "c_median": float(q[1]), "c_q1": float(q[0]), "c_q3": float(q[2]),
            "c_pos_share": sum(1 for c in cs if c > 0) / len(cs), "n_hinge": len(ds),
            "d_median": float(st.median(ds)) if ds else None,
            "d_pos_share": (sum(1 for d in ds if d > 0) / len(ds)) if ds else None}


def verdicts(main: dict, s: dict, nov21_c: float | None) -> list[tuple[str, str, str]]:
    """The pre-registered predictions, scored mechanically: (id, rule, result)."""
    out = [("D0", "c > 0 in at least 70 % of runs",
            f"{100 * s['c_pos_share']:.0f} % of {s['n']} runs: " + ("held" if s["c_pos_share"] >= 0.70 else "failed"))]
    if s["n_hinge"]:
        ok = s["d_pos_share"] >= 0.60 and s["d_median"] > 0
        out.append(("D1", "after 2 h, d > 0 in at least 60 % and median d > 0",
                    f"{s['n_hinge']} runs, {100 * s['d_pos_share']:.0f} % positive, median {s['d_median']:+.1f} bpm/h: "
                    + ("held" if ok else "failed")))
    else:
        out.append(("D1", "after 2 h, d > 0 in at least 60 % and median d > 0", "no run qualified: not testable"))
    out.append(("D2", "median c between 2 and 12 bpm per hour",
                f"{s['c_median']:+.1f}: " + ("held" if 2 <= s["c_median"] <= 12 else "failed")))
    out.append(("D3", "the Nov 21 surge long run has c <= 0",
                "run not in the set" if nov21_c is None else f"{nov21_c:+.1f}: " + ("held" if nov21_c <= 0 else "failed")))
    hold = s["n_hinge"] < 8
    out.append(("Hold", "fewer than 8 runs qualify for d: keep the textbook value for the after-2-h term",
                f"{s['n_hinge']} qualified: " + ("HOLD (not personalised)" if hold else "personalise")))
    return out


def report(meta: list[dict], main: dict, sens: dict, today) -> str:
    s = summarise(main)
    by_id = {m["activity_id"]: m for m in meta}
    nov = next((main["runs"][m["activity_id"]]["c"] for m in meta
                if m["date"] == "2026-11-21" and m["activity_id"] in main["runs"]), None)
    L = [f"# Durability audit ({today.isoformat()})", "",
         f"{s['n']} outdoor runs of 75 min+ with second-by-second data, {main['n_bins']} clean 60-s bins. Read-only.",
         "Drift c = bpm per hour at the same speed and grade (run intercepts absorb watch offsets). Pre-registered "
         "predictions are scored below exactly as written before the data was pulled.", "",
         "## Shared terms", "",
         f"- HR cost of speed b: {main['b']:.1f} bpm per m/s" + (f"; of grade g: {main['g']:.0f} bpm per unit grade "
                                                                 f"({main['g'] / 100:.1f} bpm per 1 %)" if main.get('g') is not None else ""),
         f"- Residual SD {main['resid_sd']:.1f} bpm",
         f"- Median drift c {s['c_median']:+.1f} bpm/h (IQR {s['c_q1']:+.1f} to {s['c_q3']:+.1f}); "
         f"pace equivalent at 5:30/km: {pace_cost_s_per_km(s['c_median'], main['b']):+.1f} s/km per hour at the same HR",
         "", "## Pre-registered predictions", "", "| ID | Rule | Result |", "|---|---|---|"]
    for i, rule, res in verdicts(main, s, nov):
        L.append(f"| {i} | {rule} | {res} |")
    L += ["", "## Sensitivity (median c, share of runs with c > 0)", "", "| Variant | Runs | Median c | c > 0 | b |",
          "|---|---|---|---|---|"]
    for name, r in [("Main (grade, 30-s lag)", main)] + list(sens.items()):
        ss = summarise(r)
        if ss.get("n"):
            L.append(f"| {name} | {ss['n']} | {ss['c_median']:+.1f} | {100 * ss['c_pos_share']:.0f} % | {r['b']:.1f} |")
    L += ["", "## Per run", "",
          "| Date | Run | Device | Elapsed | Clean bins | Past 2 h | c (bpm/h) | d after 2 h | Decoupling | Temp |",
          "|---|---|---|---|---|---|---|---|---|---|"]
    for aid, r in sorted(main["runs"].items(), key=lambda kv: by_id[kv[0]]["date"]):
        m = by_id[aid]
        d = f"{r['d']:+.1f}" if r["d"] is not None else "-"
        dec = f"{m['decoupling']:+.1f} %" if m.get("decoupling") is not None else "-"
        temp = f"{m.get('temp_min_c') or '?'}-{m.get('temp_max_c') or '?'} °C"
        L.append(f"| {m['date']} | {m['name'][:34]} | {m.get('device') or '?'} | {m.get('elapsed_min')} min | "
                 f"{r['n_bins']} | {r['bins_past_2h']} | {r['c']:+.1f} | {d} | {dec} | {temp} |")
    decs = [m["decoupling"] for m in meta if m.get("decoupling") is not None and m["activity_id"] in main["runs"]]
    if decs:
        L += ["", f"Friel decoupling (independent read): median {st.median(decs):+.1f} %, positive in "
                  f"{100 * sum(1 for x in decs if x > 0) / len(decs):.0f} % of {len(decs)} runs."]
    skipped = [m for m in meta if m["activity_id"] not in main["runs"]]
    if skipped:
        L += ["", "Not fitted (under 20 clean bins or unreadable): " +
              ", ".join(f"{m['date']} ({m.get('error') or str(m.get('n_bins', 0)) + ' bins'})" for m in skipped)]
    return "\n".join(L) + "\n"


def run_audit(client, cands: list[dict], pause: float, today) -> int:
    """Garmin pull for the candidate runs, fit, write the report. Read-only."""
    devices = {}
    za = os.path.join(ROOT, "reports", "zone_audit")
    if os.path.isdir(za):
        for f in sorted(os.listdir(za)):
            if f.endswith(".json"):
                try:
                    for r in json.load(open(os.path.join(za, f), encoding="utf-8")).get("runs", []):
                        devices[str(r.get("activity_id"))] = r.get("device") or r.get("manufacturer")
                except (OSError, ValueError):
                    pass
    meta, runs, runs_nolag = [], [], []
    print(f"{len(cands)} candidate runs")
    for n, r in enumerate(cands, 1):
        aid = str(r["activity_id"])
        m = {k: r.get(k) for k in ("date", "start", "name", "km", "moving_min", "elapsed_min", "avg_hr",
                                   "temp_min_c", "temp_max_c", "heat_index_c", "climb_per_km")}
        m["activity_id"], m["device"], m["name"] = aid, devices.get(aid), m.get("name") or ""
        try:
            pts = streams(client.get_activity_details(int(aid), maxchart=10000, maxpoly=0))
            bs, bs0 = bins(pts), bins(pts, lag_s=0)
            m["n_bins"], m["decoupling"] = len(bs), decoupling(bs)
            m["has_elevation"] = any(not math.isnan(p[3]) for p in pts)
            m["bins"], m["bins_nolag"] = bs, bs0
            runs.append({"id": aid, "bins": bs})
            runs_nolag.append({"id": aid, "bins": bs0})
        except Exception as e:
            m["error"] = f"{type(e).__name__}: {e}"[:160]
        meta.append(m)
        if n % 10 == 0:
            print(f"  {n}/{len(cands)} read")
        time.sleep(pause)
    main = fit(runs)
    not_strava = {m["activity_id"] for m in meta if (m.get("device") or "").upper() != "STRAVA"}
    sens = {"No grade term": fit(runs, use_grade=False),
            "No HR lag": fit(runs_nolag),
            "Without the Strava (Apple Watch) run": fit([r for r in runs if r["id"] in not_strava])}
    out_dir = os.path.join(ROOT, "reports", "durability")
    os.makedirs(out_dir, exist_ok=True)
    text = report(meta, main, sens, today)
    with open(os.path.join(out_dir, f"{today.isoformat()}.md"), "w", encoding="utf-8") as fh:
        fh.write(text)
    params = {k: globals()[k] for k in ("BIN_S", "LAG_S", "SKIP_S", "MIN_SPEED", "STOP_SPEED", "STOP_MIN_S",
                                        "AFTER_STOP_S", "MIN_COVER_S", "HINGE_H", "MIN_HINGE_BINS", "MIN_RUN_BINS")}
    with open(os.path.join(out_dir, f"{today.isoformat()}.json"), "w", encoding="utf-8") as fh:
        json.dump({"params": params, "bin_columns": ["hours", "speed_mps", "hr", "grade"], "fit": main,
                   "sensitivity": sens, "runs": meta}, fh, indent=1, default=str)
    print(text)
    errs = [m for m in meta if m.get("error")]
    print(f"{len(errs)} runs could not be read" + (f": first {errs[0]['error']}" if errs else ""))
    return 0
