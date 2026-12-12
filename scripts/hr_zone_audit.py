"""Heart-rate zone audit: what the watch data says about LTHR and max HR (read-only, Garmin).

    python scripts/hr_zone_audit.py [--since YYYY-MM-DD] [--min-minutes 20] [--pause 0.4] [--no-pairs]
    python scripts/hr_zone_audit.py --durability [--since YYYY-MM-DD] [--min-minutes 75]   (HR drift: scripts/durability.py)

For every outdoor run of at least --min-minutes in the training ledger (data/ledger/activities.csv) it reads the
second-by-second HR, speed and cadence from Garmin, plus the recording device, and finds:
  best20      the highest 20-minute rolling average HR, the pace over that window, how steady the pace was (CV)
              and how much of it the HR sat within 3 of the cadence (cadence lock: the optical sensor reading
              the arm swing instead of the pulse)
  friel       Friel's field method applied to the fastest 30 continuous minutes: average HR of its last 20 minutes
  max5s       the highest 5-second average HR after the first 3 minutes (filters single-sample spikes)
  time in the current zones (Z2 162-174, Z3 175-181, Z4 182-191, Z5 192+)
It adds the post-run rating (RPE, feel) and Training Effect from the ledger. Unless --no-pairs, it also compares
every pair of run recordings that started within 10 minutes of each other on the same day (two watches on one run,
or one run imported twice), second by second over the time both cover.
Writes reports/zone_audit/<date>.md (tables) and .json (every run, every pair). It never changes a zone.

How to read best20: it is a ceiling for LTHR only when at least one of those runs was a maximal, sustained effort
(a 30-min all-out effort averages about LTHR over its last 20 min). Submaximal runs sit below LTHR; short maximal
efforts and interval sessions can sit above it.
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import statistics as st
import sys
import time
from collections import defaultdict
from datetime import date

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from core_common import today_pht  # noqa: E402

ZONES = {"Z1": (0, 161), "Z2": (162, 174), "Z3": (175, 181), "Z4": (182, 191), "Z5": (192, 250)}
RUN_TYPES = ("running", "track_running", "trail_running")
PAIR_TYPES = RUN_TYPES + ("virtual_run", "treadmill_running", "indoor_running")
LOCK_BPM = 3          # |HR - cadence| within this = possible cadence lock


def points(details: dict, absolute: bool = False) -> list[tuple[float, float, float, float]]:
    """(seconds, hr, speed m/s, cadence spm) from get_activity_details, HR > 0 only, sorted.
    Seconds start at 0 unless absolute (then epoch seconds). Cadence is steps per minute (0 when missing)."""
    idx = {m["key"]: m["metricsIndex"] for m in details.get("metricDescriptors", [])}
    t, h, v = idx.get("directTimestamp"), idx.get("directHeartRate"), idx.get("directSpeed")
    c = idx.get("directDoubleCadence", idx.get("directRunCadence"))
    out = []
    for row in details.get("activityDetailMetrics", []):
        m = row.get("metrics") or []
        try:
            ts, hr = m[t], m[h]
        except (TypeError, IndexError):
            continue
        sp = m[v] if v is not None and v < len(m) else None
        cad = m[c] if c is not None and c < len(m) else None
        if ts is None or not hr or hr < 40:
            continue
        out.append((ts / 1000.0, float(hr), float(sp or 0.0), float(cad or 0.0)))
    out.sort()
    if not out:
        return []
    cads = [p[3] for p in out if p[3] > 0]
    if cads and st.median(cads) < 120:            # one-foot cadence (strides per minute): make it steps per minute
        out = [(a, b, s, d * 2) for a, b, s, d in out]
    if absolute:
        return out
    t0 = out[0][0]
    return [(a - t0, b, s, d) for a, b, s, d in out]


def windows(pts, secs):
    """Yield (start_idx, end_idx) for every window of `secs` seconds (two pointers)."""
    j = 0
    for i in range(len(pts)):
        while j < len(pts) and pts[j][0] - pts[i][0] < secs:
            j += 1
        if j >= len(pts):
            break
        yield i, j


def pace(speed):
    if not speed:
        return None
    s = 1000 / speed
    return f"{int(s // 60)}:{int(round(s % 60)):02d}"


def cv(values):
    m = st.mean(values) if values else 0
    return round(st.pstdev(values) / m, 3) if m else None


def cadence_stats(seg) -> dict:
    """Median cadence and the share of samples where HR sits within LOCK_BPM of cadence."""
    with_cad = [p for p in seg if p[3] > 0]
    if not with_cad or len(with_cad) < 0.5 * len(seg):
        return {}
    lock = sum(1 for p in with_cad if abs(p[1] - p[3]) <= LOCK_BPM) / len(with_cad)
    return {"cad": round(st.median(p[3] for p in with_cad), 1), "lock": round(lock, 3)}


def analyse(pts) -> dict:
    res = {}
    if len(pts) < 50 or pts[-1][0] < 20 * 60:
        return res
    ch, cs = [0.0], [0.0]                       # prefix sums: window means in O(1)
    for p in pts:
        ch.append(ch[-1] + p[1])
        cs.append(cs[-1] + p[2])
    mean = lambda c, i, j: (c[j] - c[i]) / (j - i)
    best = max(((mean(ch, i, j), mean(cs, i, j), i, j) for i, j in windows(pts, 20 * 60)), default=None)
    if best:
        hr, sp, i, j = best
        seg = pts[i:j]
        res["best20_hr"], res["best20_speed"] = round(hr, 1), sp
        res["best20_start_min"] = round(pts[i][0] / 60, 1)
        res["best20_speed_cv"] = cv([p[2] for p in seg])
        cst = cadence_stats(seg)
        if cst:
            res["best20_cad"], res["best20_lock"] = cst["cad"], cst["lock"]
    fast = max(((mean(cs, i, j), i, j) for i, j in windows(pts, 30 * 60)), default=None)
    if fast:
        sp, i, j = fast
        start = pts[i][0] + 10 * 60
        k = next(n for n in range(i, j) if pts[n][0] >= start)
        res["friel_hr"] = round(mean(ch, k, j), 1)
        res["friel_speed"] = sp
        res["friel_speed_cv"] = cv([p[2] for p in pts[i:j]])
    first = next((n for n, p in enumerate(pts) if p[0] >= 180), None)
    if first is not None:
        res["max5s"] = _max5(pts[first:])
    cst = cadence_stats([p for p in pts if p[1] >= 150])
    if cst:
        res["lock_above150"] = cst["lock"]
    total = len(pts)
    res["zones_pct"] = {z: round(100 * sum(1 for p in pts if lo <= p[1] <= hi) / total, 1) for z, (lo, hi) in ZONES.items()}
    return res


def _max5(pts) -> float:
    c = [0.0]
    for p in pts:
        c.append(c[-1] + p[1])
    best = 0.0
    for i, j in windows(pts, 5):
        best = max(best, (c[j + 1] - c[i]) / (j + 1 - i))
    return round(best, 1)


def per_second(pts, max_gap: float = 5.0) -> dict[int, float]:
    """Absolute points -> {epoch second: hr}, holding each sample until the next one (gaps over max_gap left empty)."""
    out = {}
    for (t, hr, *_), nxt in zip(pts, pts[1:] + [None]):
        end = min(nxt[0], t + max_gap) if nxt else t + 1
        for s in range(int(t), int(end)):
            out[s] = hr
        out.setdefault(int(t), hr)
    return out


def compare_pair(a_pts, b_pts, max_lag: int = 30) -> dict:
    """Second-by-second HR difference (b minus a) over the time both recordings cover, at the clock lag
    (within +-max_lag s) where the two HR curves correlate best. Correlation ignores a constant offset, so a watch
    that reads high is not mistaken for a clock shift. Also the difference when either reads 175+."""
    A, B = per_second(a_pts), per_second(b_pts)
    flat = [k for k, X in (("a", A), ("b", B)) if len(set(X.values())) <= 1]
    if flat:                                   # one file holds only its average (no HR stream): nothing to compare
        return {"overlap_s": len(set(A) & set(B)), "flat": flat[0]}
    best = None
    for lag in range(-max_lag, max_lag + 1):
        common = [s for s in A if s + lag in B]
        if len(common) < 120:
            continue
        xa, xb = [A[s] for s in common], [B[s + lag] for s in common]
        try:
            r = st.correlation(xa, xb)
        except st.StatisticsError:          # a flat curve: fall back to no shift
            r = 1.0 if lag == 0 else -1.0
        if best is None or r > best[0]:
            best = (r, lag, common)
    if not best:
        return {"overlap_s": 0}
    r, lag, common = best
    d = [B[s + lag] - A[s] for s in common]
    mad = st.mean(abs(x) for x in d)
    hi = [B[s + lag] - A[s] for s in common if max(A[s], B[s + lag]) >= 175]
    return {"overlap_s": len(common), "lag_s": lag, "corr": round(r, 3), "mean_abs_diff": round(mad, 1),
            "mean_diff": round(st.mean(d), 1), "median_diff": round(st.median(d), 1),
            "identical_share": round(sum(1 for x in d if x == 0) / len(d), 3),
            "a_mean": round(st.mean(A[s] for s in common), 1), "b_mean": round(st.mean(B[s + lag] for s in common), 1),
            "a_max": max(A[s] for s in common), "b_max": max(B[s + lag] for s in common),
            "hi_n": len(hi), "hi_mean_diff": round(st.mean(hi), 1) if hi else None}


def ledger_rows() -> list[dict]:
    return list(csv.DictReader(open(os.path.join(ROOT, "data", "ledger", "activities.csv"), encoding="utf-8")))


def candidates(since: str, min_minutes: float, rows=None) -> list[dict]:
    out = []
    for r in rows if rows is not None else ledger_rows():
        try:
            mins = float(r.get("moving_min") or 0)
        except ValueError:
            continue
        if r.get("type") in RUN_TYPES and str(r.get("treadmill")) != "1" and mins >= min_minutes and r["date"] >= since:
            out.append(r)
    return sorted(out, key=lambda r: r["date"])


def _start_min(r):
    try:
        hh, mm = r["start"].split(":")
        return int(hh) * 60 + int(mm)
    except (KeyError, ValueError, AttributeError):
        return None


def find_pairs(rows, since: str, max_start_gap_min: int = 10) -> list[tuple[dict, dict]]:
    """Run recordings on the same day that started within max_start_gap_min of each other."""
    by_day = defaultdict(list)
    for r in rows:
        if r.get("type") in PAIR_TYPES and r.get("date", "") >= since and _start_min(r) is not None:
            by_day[r["date"]].append(r)
    out = []
    for day in sorted(by_day):
        rs = sorted(by_day[day], key=_start_min)
        for x in range(len(rs)):
            for y in range(x + 1, len(rs)):
                if _start_min(rs[y]) - _start_min(rs[x]) <= max_start_gap_min:
                    out.append((rs[x], rs[y]))
    return out


def meta(client, activity_id, devices: dict) -> dict:
    """Recording device of one activity (from the activity summary's metadata)."""
    a = client.get_activity(int(activity_id)) or {}
    md = a.get("metadataDTO") or {}
    dev = md.get("deviceMetaDataDTO") or {}
    did = dev.get("deviceId") or a.get("deviceId")
    return {"manufacturer": md.get("manufacturer") or a.get("manufacturer"), "device_id": did,
            "device": devices.get(str(did)), "file_format": (md.get("fileFormat") or {}).get("formatKey"),
            "uploaded": md.get("uploadedDate")}


def device_label(r) -> str:
    return r.get("device") or (r.get("manufacturer") or "?").title()


def report(results: list[dict], today: date, pairs: list[dict] | None = None) -> str:
    ok = [r for r in results if r.get("best20_hr")]
    L = [f"# Heart-rate zone audit ({today.isoformat()})", "",
         f"{len(ok)} outdoor runs of 20 min+ read second by second from Garmin. Read-only: no zone was changed. "
         f"Lock = share of the window where HR sat within {LOCK_BPM} bpm of cadence (possible cadence lock).", ""]
    by_dev = defaultdict(list)
    for r in ok:
        by_dev[device_label(r)].append(r["date"])
    L += ["## Recording devices", "", "| Device | Runs | First | Last |", "|---|---|---|---|"]
    for d, ds in sorted(by_dev.items(), key=lambda kv: min(kv[1])):
        L.append(f"| {d} | {len(ds)} | {min(ds)} | {max(ds)} |")
    L += ["", "## Highest 20-minute average HR (top 20)", "",
          "| Date | Run | Device | Best 20-min avg HR | Pace | Pace CV | Cadence | Lock | RPE | Feel |",
          "|---|---|---|---|---|---|---|---|---|---|"]
    for r in sorted(ok, key=lambda r: -r["best20_hr"])[:20]:
        lock = f"{100 * r['best20_lock']:.0f} %" if r.get("best20_lock") is not None else "-"
        L.append(f"| {r['date']} | {r['name'][:40]} | {device_label(r)} | {r['best20_hr']} | {pace(r['best20_speed'])} | "
                 f"{r.get('best20_speed_cv', '-')} | {r.get('best20_cad', '-')} | {lock} | {r.get('rpe') or '-'} | "
                 f"{r.get('feel') or '-'} |")
    L += ["", "## Friel estimate on continuous efforts (fastest 30 min with steady pace, speed CV < 0.10)", "",
          "| Date | Run | Device | Pace (30 min) | Avg HR, last 20 of those 30 min | RPE |", "|---|---|---|---|---|---|"]
    steady = [r for r in ok if r.get("friel_hr") and (r.get("friel_speed_cv") or 1) < 0.10]
    for r in sorted(steady, key=lambda r: -r["friel_speed"])[:15]:
        L.append(f"| {r['date']} | {r['name'][:40]} | {device_label(r)} | {pace(r['friel_speed'])} | {r['friel_hr']} | "
                 f"{r.get('rpe') or '-'} |")
    if pairs:
        L += ["", "## Same run, two recordings (second by second over the shared time; difference = second minus first)", "",
              "| Date | First (device, km, avg HR) | Second (device, km, avg HR) | Shared | Lag | Mean diff | "
              "Diff at 175+ | Identical | Max HR first / second |", "|---|---|---|---|---|---|---|---|---|"]
        for p in pairs:
            c = p.get("compare") or {}
            if c.get("flat"):
                L.append(f"| {p['date']} | {p['a']['label']}, {p['a']['km']} km, {p['a']['avg_hr']} | "
                         f"{p['b']['label']}, {p['b']['km']} km, {p['b']['avg_hr']} | no HR stream in the "
                         f"{'first' if c['flat'] == 'a' else 'second'} file: nothing to compare | | | | | |")
                continue
            if not c.get("overlap_s"):
                L.append(f"| {p['date']} | {p['a'].get('name', '')[:24]} | {p['b'].get('name', '')[:24]} | none | | | | | |")
                continue
            hi = f"{c['hi_mean_diff']:+} ({c['hi_n']} s)" if c["hi_mean_diff"] is not None else "-"
            L.append(f"| {p['date']} | {p['a']['label']}, {p['a']['km']} km, {p['a']['avg_hr']} | "
                     f"{p['b']['label']}, {p['b']['km']} km, {p['b']['avg_hr']} | {c['overlap_s'] // 60} min | "
                     f"{c['lag_s']} s (r {c['corr']}) | {c['mean_diff']:+} | {hi} | {100 * c['identical_share']:.0f} % | "
                     f"{c['a_max']:.0f} / {c['b_max']:.0f} |")
    L += ["", "## By month", "", "| Month | Runs | Highest 20-min avg HR | Highest 5-s max HR | Median % time in Z4+Z5 |",
          "|---|---|---|---|---|"]
    by = defaultdict(list)
    for r in ok:
        by[r["date"][:7]].append(r)
    for m in sorted(by):
        rs = by[m]
        z = st.median(r["zones_pct"]["Z4"] + r["zones_pct"]["Z5"] for r in rs)
        L.append(f"| {m} | {len(rs)} | {max(r['best20_hr'] for r in rs)} | {max(r.get('max5s') or 0 for r in rs)} | {z:.1f} % |")
    return "\n".join(L) + "\n"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--since", default="2025-08-01")
    ap.add_argument("--min-minutes", type=float, default=20)
    ap.add_argument("--pause", type=float, default=0.4)
    ap.add_argument("--no-pairs", action="store_true")
    ap.add_argument("--durability", action="store_true",
                    help="HR drift at the same speed on long runs instead of the zone audit (scripts/durability.py)")
    ap.add_argument("--stride", action="store_true",
                    help="step length vs cadence by speed from steady 10-s segments (scripts/stride_audit.py)")
    args = ap.parse_args(argv)
    from garmin_auth import get_client
    client = get_client()
    today = today_pht()
    if args.durability:
        from durability import run_audit
        return run_audit(client, candidates(args.since, args.min_minutes), args.pause, today)
    if args.stride:
        from stride_audit import run_audit as stride_run
        return stride_run(client, candidates(args.since, args.min_minutes), args.pause, today, args.since)
    try:
        devices = {str(d.get("deviceId")): d.get("productDisplayName") or d.get("displayName")
                   for d in (client.get_devices() or [])}
    except Exception:
        devices = {}
    rows = ledger_rows()
    results = []
    cands = candidates(args.since, args.min_minutes, rows)
    print(f"{len(cands)} candidate runs")
    for n, r in enumerate(cands, 1):
        base = {"date": r["date"], "activity_id": r["activity_id"], "name": r.get("name") or "", "km": r.get("km"),
                "avg_hr": r.get("avg_hr"), "max_hr": r.get("max_hr"), "heat_index_c": r.get("heat_index_c"),
                "rpe": r.get("rpe"), "feel": r.get("feel"), "aerobic_te": r.get("aerobic_te"),
                "anaerobic_te": r.get("anaerobic_te"), "avg_cadence": r.get("avg_cadence")}
        try:
            base.update(meta(client, r["activity_id"], devices))
        except Exception as e:
            base["meta_error"] = f"{type(e).__name__}: {e}"[:160]
        try:
            det = client.get_activity_details(int(r["activity_id"]), maxchart=10000, maxpoly=0)
            base.update(analyse(points(det)))
        except Exception as e:
            base["error"] = f"{type(e).__name__}: {e}"[:160]
        results.append(base)
        if n % 20 == 0:
            print(f"  {n}/{len(cands)} read")
        time.sleep(args.pause)
    pair_out = []
    if not args.no_pairs:
        for a, b in find_pairs(rows, args.since):
            p = {"date": a["date"], "a": {"name": a.get("name") or ""}, "b": {"name": b.get("name") or ""}}
            try:
                streams = []
                for key, r in (("a", a), ("b", b)):
                    m = meta(client, r["activity_id"], devices)
                    p[key] = {"activity_id": r["activity_id"], "name": r.get("name") or "", "type": r.get("type"),
                              "start": r.get("start"), "km": r.get("km"), "avg_hr": r.get("avg_hr"), **m,
                              "label": m.get("device") or (m.get("manufacturer") or "?").title()}
                    det = client.get_activity_details(int(r["activity_id"]), maxchart=10000, maxpoly=0)
                    streams.append(points(det, absolute=True))
                    time.sleep(args.pause)
                p["compare"] = compare_pair(*streams)
            except Exception as e:
                p["error"] = f"{type(e).__name__}: {e}"[:160]
            pair_out.append(p)
        print(f"{len(pair_out)} same-run pairs compared")
    out_dir = os.path.join(ROOT, "reports", "zone_audit")
    os.makedirs(out_dir, exist_ok=True)
    text = report(results, today, pair_out)
    with open(os.path.join(out_dir, f"{today.isoformat()}.md"), "w", encoding="utf-8") as fh:
        fh.write(text)
    with open(os.path.join(out_dir, f"{today.isoformat()}.json"), "w", encoding="utf-8") as fh:
        json.dump({"runs": results, "pairs": pair_out}, fh, indent=1, default=str)
    print(text)
    errs = [r for r in results if r.get("error")]
    print(f"{len(errs)} runs could not be read" + (f": first {errs[0]['error']}" if errs else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
