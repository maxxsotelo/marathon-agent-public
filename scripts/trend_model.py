"""Fitness trend: a changing-trend (Kalman filter) model of heat- and hill-corrected efficiency (spec 2026-12-12).

Each steady outdoor run gives one efficiency number (EF = metres per minute per heartbeat). The model follows it from run
to run instead of forcing one straight line through a year:

    ef_i  = level + b_heat * (heat_i - 29) + b_climb * (climb_i - 4) + noise        (level = EF in typical conditions)
    level <- level + rate * dt,  rate <- rate + small drift                        (dt = weeks since the previous run)

so both the fitness level and the speed of improvement may change slowly. Heat and hill costs are estimated inside the
same filter. Noise sizes are chosen by maximum likelihood; a backward (RTS) smoother gives the history, the forward
filter gives "now". Every estimate carries a 95 % range, and the verdict comes from the range, never the point alone.

    fit(rows, today) -> model | None      rows: {"date", "ef", "heat_index_c", "climb_per_km"} (model_utils.steady_runs)
    weekly(model, today) -> one row per Mon-Sun week (weeks without runs: level None, range still shown)
    verdict(rate, rate_sd), pace_s(ef), rate_s_per_month(rate, level), describe(model), save(model), load()

The model describes; it never changes a gate, a limit, a rule or a plan.
"""

from __future__ import annotations

import json
import os
from datetime import date, timedelta

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
MODEL_FILE = os.path.join(os.path.dirname(HERE), "data", "models", "fitness_trend.json")
MIN_RUNS = 20
REF_HEAT, REF_CLIMB, REF_HR = 29.0, 4.0, 150
BURN_IN = 5                    # the likelihood skips the first runs while the prior settles
SCORE_N = 20                   # self-score on the newest runs
Z95 = 1.96
GRID = {"q_level": np.logspace(-6, -2, 5), "q_rate": np.logspace(-9, -4, 6), "r": np.logspace(-4, -2, 5)}


def pace_s(ef: float, hr: float = REF_HR) -> float:
    """Seconds per km at heart rate hr for an efficiency of ef metres per minute per beat."""
    return 1000.0 / (ef * hr) * 60.0


def rate_s_per_month(rate: float, level: float) -> float:
    """EF per week -> seconds per km per month at 150 bpm (negative = getting faster)."""
    return -60000.0 / (REF_HR * level ** 2) * rate * 4.35


def verdict(rate: float, rate_sd: float) -> str:
    lo, hi = rate - Z95 * rate_sd, rate + Z95 * rate_sd
    if lo > 0:
        return "improving"
    if hi < 0:
        return "declining"
    return "flat or unclear"


def _clean(rows):
    out = []
    for r in rows:
        try:
            d = date.fromisoformat(str(r.get("date"))[:10])
            vals = [float(r[k]) for k in ("ef", "heat_index_c", "climb_per_km")]
        except (TypeError, ValueError, KeyError):
            continue
        out.append((d, *vals))
    return sorted(out)


def _matrices(dt, q_level, q_rate):
    F = np.eye(4)
    F[0, 1] = dt
    Q = np.zeros((4, 4))
    Q[0, 0] = q_level * dt + q_rate * dt ** 3 / 3
    Q[0, 1] = Q[1, 0] = q_rate * dt ** 2 / 2
    Q[1, 1] = q_rate * dt
    return F, Q


def _filter(t, y, X, q_level, q_rate, r):
    n = len(y)
    x = np.array([y[0], 0.0, 0.0, 0.0])
    P = np.diag([0.05, 1e-4, 1e-3, 1e-3])
    ll, out = 0.0, {"xp": [], "Pp": [], "F": [], "xf": [], "Pf": [], "pred": []}
    for i in range(n):
        F, Q = _matrices(t[i] - t[i - 1] if i else 0.0, q_level, q_rate)
        x, P = F @ x, F @ P @ F.T + Q
        H = np.array([1.0, 0.0, X[i, 0], X[i, 1]])
        S = H @ P @ H + r
        v = y[i] - H @ x
        out["xp"].append(x.copy()); out["Pp"].append(P.copy()); out["F"].append(F); out["pred"].append(H @ x)
        if i >= BURN_IN:
            ll += -0.5 * (np.log(2 * np.pi * S) + v * v / S)
        K = P @ H / S
        x = x + K * v
        P = P - np.outer(K, H @ P)
        P = (P + P.T) / 2
        out["xf"].append(x.copy()); out["Pf"].append(P.copy())
    return ll, out


def _smooth(f):
    xs, Ps = list(f["xf"]), list(f["Pf"])
    for i in range(len(xs) - 2, -1, -1):
        C = f["Pf"][i] @ f["F"][i + 1].T @ np.linalg.pinv(f["Pp"][i + 1])
        xs[i] = f["xf"][i] + C @ (xs[i + 1] - f["xp"][i + 1])
        Ps[i] = f["Pf"][i] + C @ (Ps[i + 1] - f["Pp"][i + 1]) @ C.T
    return xs, Ps


def _best(t, y, X, grid):
    best = None
    for ql in grid["q_level"]:
        for qr in grid["q_rate"]:
            for r in grid["r"]:
                ll, _ = _filter(t, y, X, ql, qr, r)
                if best is None or ll > best[0]:
                    best = (ll, ql, qr, r)
    return best


def _self_score(t, y, X, f, b, dates=None):
    """Each of the newest SCORE_N runs predicted from earlier runs only (plus that day's heat and hills); score =
    root-mean-square miss in EF units. `detail` keeps every prediction so the score can be shown, not just stated."""
    n = len(y)
    idx = range(max(BURN_IN + 3, n - SCORE_N), n)
    kal, line, avg, detail = [], [], [], []
    z = y - X @ b
    for i in idx:
        A = np.c_[np.ones(i), X[:i], t[:i]]
        coef, *_ = np.linalg.lstsq(A, y[:i], rcond=None)
        guess = {"kalman": float(f["pred"][i]), "line": float(np.r_[1.0, X[i], t[i]] @ coef),
                 "avg5": float(z[max(0, i - 5):i].mean() + X[i] @ b)}
        kal.append(y[i] - guess["kalman"])
        line.append(y[i] - guess["line"])
        avg.append(y[i] - guess["avg5"])
        detail.append({"date": dates[i] if dates else None, "actual": float(y[i]), **guess})
    rmse = lambda e: float(np.sqrt(np.mean(np.square(e))))  # noqa: E731
    k, li, a = rmse(kal), rmse(line), rmse(avg)
    return {"kalman": round(k, 4), "line": round(li, 4), "avg5": round(a, 4), "n": len(kal), "beats_line": k < li,
            "detail": detail}


def _edge_matters(t, y, X, best) -> bool:
    """True only if a point one decade beyond a grid edge the best point sits on improves the log-likelihood by > 1."""
    names = ("q_level", "q_rate", "r")
    for i, k in enumerate(names):
        for end, factor in ((GRID[k][0], 0.1), (GRID[k][-1], 10.0)):
            if np.isclose(best[i + 1], end):
                p = list(best[1:])
                p[i] = end * factor
                if _filter(t, y, X, *p)[0] - best[0] > 1.0:
                    return True
    return False


def change(model: dict, start: date, end: date) -> dict | None:
    """Fitness change inside a window, from the smoothed levels at its first and last runs, in s/km per month at
    150 bpm (negative = faster), with a conservative 95 % range (the two levels' variances are added). Anchoring on
    the window's own first run keeps a break before the window from diluting the rate."""
    runs = model["runs"]
    inside_runs = [r for r in runs if start.isoformat() <= r["date"] <= end.isoformat()]
    if len(inside_runs) < 2:
        return None
    ra, rb = inside_runs[0], inside_runs[-1]
    weeks = (date.fromisoformat(rb["date"]) - date.fromisoformat(ra["date"])).days / 7
    if weeks <= 0:
        return None
    lv = (ra["level"] + rb["level"]) / 2
    slope = (rb["level"] - ra["level"]) / weeks
    sd = float(np.sqrt(ra["level_sd"] ** 2 + rb["level_sd"] ** 2)) / weeks
    lo, hi = sorted((rate_s_per_month(slope + Z95 * sd, lv), rate_s_per_month(slope - Z95 * sd, lv)))
    return {"s_month": rate_s_per_month(slope, lv), "low": lo, "high": hi, "weeks": round(weeks, 1),
            "runs": len(inside_runs),
            "verdict": verdict(slope, sd)}


def fit(rows: list[dict], today: date | None = None) -> dict | None:
    data = _clean(rows)
    if len(data) < MIN_RUNS:
        return None
    d0 = data[0][0]
    t = np.array([(d - d0).days / 7 for d, *_ in data])
    y = np.array([v[1] for v in data])
    X = np.array([[v[2] - REF_HEAT, v[3] - REF_CLIMB] for v in data])
    coarse = _best(t, y, X, GRID)
    edge = _edge_matters(t, y, X, coarse)
    step = 10 ** 0.5
    fine = {k: np.array([coarse[i + 1] / step, coarse[i + 1], coarse[i + 1] * step])
            for i, k in enumerate(("q_level", "q_rate", "r"))}
    _, ql, qr, r = max(coarse, _best(t, y, X, fine), key=lambda b: b[0])
    _, f = _filter(t, y, X, ql, qr, r)
    xs, Ps = _smooth(f)
    xn, Pn = f["xf"][-1], f["Pf"][-1]
    sd = lambda P, k: float(np.sqrt(max(P[k, k], 0.0)))  # noqa: E731
    runs = [{"date": d.isoformat(), "ef": round(float(y[i]), 4), "level": float(xs[i][0]), "level_sd": sd(Ps[i], 0),
             "rate": float(xs[i][1]), "rate_sd": sd(Ps[i], 1)} for i, (d, *_) in enumerate(data)]
    return {"kind": "fitness_trend", "params": {"q_level": float(ql), "q_rate": float(qr), "r": float(r)},
            "on_edge": bool(edge), "n": len(y), "first_date": d0.isoformat(),
            "ref_date": (today or data[-1][0]).isoformat(), "runs": runs,
            "now": {"level": float(xn[0]), "level_sd": sd(Pn, 0), "rate": float(xn[1]), "rate_sd": sd(Pn, 1),
                    "b_heat": float(xn[2]), "b_climb": float(xn[3]), "date": data[-1][0].isoformat()},
            "self_score": _self_score(t, y, X, f, xn[2:], [d.isoformat() for d, *_ in data])}


def weekly(model: dict, today: date) -> list[dict]:
    """One row per Mon-Sun week from the first run to today. A week without runs gets level None (Rule 1); its range
    is the prediction from the last run before it, so it widens across a gap."""
    runs = model["runs"]
    q = model["params"]
    start = date.fromisoformat(runs[0]["date"])
    week_end = start + timedelta(days=6 - start.weekday())
    rows, j, last = [], 0, None
    while week_end - timedelta(days=6) <= today:
        inweek = []
        while j < len(runs) and date.fromisoformat(runs[j]["date"]) <= week_end:
            inweek.append(runs[j]); j += 1
        if inweek:
            last = inweek[-1]
            rows.append({"week_end": week_end.isoformat(), "level": last["level"], "level_sd": last["level_sd"],
                         "rate": last["rate"], "rate_sd": last["rate_sd"], "runs": len(inweek)})
        elif last:
            dt = (week_end - date.fromisoformat(last["date"])).days / 7
            F, Q = _matrices(dt, q["q_level"], q["q_rate"])
            P = np.diag([last["level_sd"] ** 2, last["rate_sd"] ** 2])
            P = F[:2, :2] @ P @ F[:2, :2].T + Q[:2, :2]
            rows.append({"week_end": week_end.isoformat(), "level": None, "level_sd": float(np.sqrt(P[0, 0])),
                         "rate": last["rate"], "rate_sd": float(np.sqrt(P[1, 1])), "runs": 0})
        week_end += timedelta(days=7)
    return rows


def _mmss(s: float) -> str:
    s = int(round(s))
    return f"{s // 60}:{s % 60:02d}"


def describe(model: dict) -> list[str]:
    now, sc = model["now"], model["self_score"]
    lv, lsd, rt, rsd = now["level"], now["level_sd"], now["rate"], now["rate_sd"]
    pace, fast, slow = pace_s(lv), pace_s(lv + Z95 * lsd), pace_s(lv - Z95 * lsd)
    m, a, b = (rate_s_per_month(v, lv) for v in (rt, rt + Z95 * rsd, rt - Z95 * rsd))
    lines = [f"Fitness now: {_mmss(pace)}/km at 150 bpm in typical conditions (29 C heat index, 4 m climb per km); "
             f"95 % range {_mmss(fast)} to {_mmss(slow)}.",
             f"Improvement rate: {m:+.1f} s/km per month (95 % range {a:+.1f} to {b:+.1f}; negative = getting faster): "
             f"**{verdict(rt, rsd)}**.",
             f"From {model['n']} steady outdoor runs since {model['first_date']}; heat and hill costs are fitted in the same "
             "model, and the level and the rate may both drift (noise sizes chosen by maximum likelihood"
             + ("; the best point is on the search grid's edge, so read the range with care" if model["on_edge"] else "")
             + ").",
             f"Self-check on the newest {sc['n']} runs, each predicted before it happened (smaller miss = better): trend "
             f"model {sc['kalman']:.3f}, straight line {sc['line']:.3f}, 5-run average {sc['avg5']:.3f} (EF units)."]
    recent = change(model, date.fromisoformat(now["date"]) - timedelta(weeks=12), date.fromisoformat(now["date"]))
    if recent:
        lines.insert(2, f"Last 12 weeks: {recent['s_month']:+.1f} s/km per month (95 % range {recent['low']:+.1f} to "
                        f"{recent['high']:+.1f}): **{recent['verdict']}**. The rate line above is the long-run slope; "
                        "this one is the recent stretch.")
    if not sc["beats_line"]:
        lines.append("The trend model did not beat a straight line on the newest runs: read it with care.")
    return lines


def save(model: dict, path: str = MODEL_FILE) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(model, fh, indent=1)
        fh.write("\n")


def load(path: str = MODEL_FILE) -> dict | None:
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return None
