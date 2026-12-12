"""
core_sleep_analysis.py
Sleep stages (Deep, Light, REM, Awake) and scores from Garmin Connect for a window of nights, with averages.

    python core_sleep_analysis.py [--days N] [--end YYYY-MM-DD]

Default: the 14 nights ending today (PHT). Nights the watch did not record are listed as "no data" and left out
of the averages (never counted as zero sleep). A night Garmin could not return is reported as a [DATA GAP] and the
rest still run. Exit code 1 only when no night at all could be read, so scripts that call this (the review
packet) can tell a failure from a result.
"""
import argparse
import sys
from datetime import date, timedelta

from dotenv import load_dotenv

from core_common import today_pht

load_dotenv()

TARGETS = {"deep": "15-25%", "light": "50-60%", "rem": "20-25%"}


def _secs(v):
    try:
        return int(v or 0)
    except (TypeError, ValueError):
        return 0


def night_row(data, day: str) -> dict:
    """One night from get_sleep_data(): seconds per stage and the score. has_data False when nothing was recorded.
    Garmin sends null (not 0) for fields it has no value for, so every field is read defensively."""
    dto = (data or {}).get("dailySleepDTO") or {}
    score = (((dto.get("sleepScores") or {}).get("overall") or {}).get("value"))
    row = {"date": dto.get("calendarDate") or day, "score": score if isinstance(score, (int, float)) else None,
           "sleep": _secs(dto.get("sleepTimeSeconds")), "deep": _secs(dto.get("deepSleepSeconds")),
           "light": _secs(dto.get("lightSleepSeconds")), "rem": _secs(dto.get("remSleepSeconds")),
           "awake": _secs(dto.get("awakeSleepSeconds"))}
    row["has_data"] = row["sleep"] > 0
    return row


def summarize(rows: list[dict]) -> dict | None:
    """Averages over the nights with data only; None when there are none."""
    nights = [r for r in rows if r["has_data"]]
    if not nights:
        return None
    n = len(nights)
    avg = {k: sum(r[k] for r in nights) / n for k in ("sleep", "deep", "light", "rem", "awake")}
    scores = [r["score"] for r in nights if r["score"] is not None]
    pct = lambda k: avg[k] / avg["sleep"] * 100 if avg["sleep"] else 0.0
    return {"nights": n, "avg": avg, "score": sum(scores) / len(scores) if scores else None,
            "pct": {"deep": pct("deep"), "light": pct("light"), "rem": pct("rem"),
                    "awake": avg["awake"] / (avg["sleep"] + avg["awake"]) * 100 if avg["sleep"] + avg["awake"] else 0.0},
            "under_7h": sum(1 for r in nights if r["sleep"] < 7 * 3600)}


def hm(seconds) -> str:
    seconds = int(seconds or 0)
    return f"{seconds // 3600}h {(seconds % 3600) // 60:02d}m"


def insights(s: dict) -> list[str]:
    out = []
    if s["score"] is not None:
        if s["score"] >= 80:
            out.append(" Overall sleep quality is EXCELLENT. Recovery is optimized.")
        elif s["score"] >= 70:
            out.append(" Overall sleep quality is GOOD. Adequate for maintenance.")
        else:
            out.append(" Overall sleep quality is POOR. Focus on sleep hygiene.")
    if s["avg"]["sleep"] < 7 * 3600:
        out.append(f" Average sleep is under 7 h ({hm(s['avg']['sleep'])}): the 7 h floor is the cheapest recovery lever (P37).")
    if s["pct"]["deep"] < 15:
        out.append(" WARNING: Deep sleep is low. This restricts physical (muscular) recovery.")
        out.append("  -> Fix: Avoid late meals, reduce room temperature, or delay evening workouts.")
    elif s["pct"]["deep"] > 25:
        out.append(" EXCELLENT: Deep sleep is high. Outstanding physical recovery.")
    if s["pct"]["rem"] < 20:
        out.append(" WARNING: REM sleep is low. This restricts cognitive recovery and CNS repair.")
        out.append("  -> Fix: Maintain consistent wake times, reduce evening screen time.")
    if s["pct"]["awake"] > 10:
        out.append(" WARNING: High awake time/restlessness detected. Sleep fragmentation is occurring.")
    return out


def analyze_sleep(days: int = 14, end: date | None = None, client=None) -> int:
    end = end or today_pht()
    start = end - timedelta(days=days - 1)
    if client is None:
        from garmin_auth import get_client
        client = get_client()          # exits with [GARMIN AUTH ERROR] on a bad token
    print(f"=== SLEEP ANALYSIS ({start} to {end}, {days} nights) ===")
    print("Fetching data from Garmin...\n")
    rows, gaps = [], []
    for i in range(days):
        d = (start + timedelta(days=i)).isoformat()
        try:
            rows.append(night_row(client.get_sleep_data(d), d))
        except Exception as e:      # one bad night must not lose the others
            gaps.append(f"{d}: {type(e).__name__}: {e}"[:160])
    print(f"{'Date':<12} | {'Score':<5} | {'Duration':<8} | {'Deep':<6} | {'Light':<6} | {'REM':<6} | {'Awake':<6}")
    print("-" * 65)
    for r in reversed(rows):
        if not r["has_data"]:
            print(f"{r['date']:<12} | no data (watch not worn or not synced)")
            continue
        score = str(r["score"]) if r["score"] is not None else "N/A"
        print(f"{r['date']:<12} | {score:<5} | {hm(r['sleep']):<8} | {hm(r['deep']):<6} | {hm(r['light']):<6} | "
              f"{hm(r['rem']):<6} | {hm(r['awake']):<6}")
    print("-" * 65)
    for g in gaps:
        print(f"[DATA GAP] {g}")
    s = summarize(rows)
    if s is None:
        print("No sleep data found in this date range.")
        return 1
    print(f"\n=== AVERAGES ({s['nights']} nights with data of {days}) ===")
    score_txt = "N/A" if s["score"] is None else f"{s['score']:.1f}"
    print(f"Avg Score   : {score_txt}")
    print(f"Avg Duration: {hm(s['avg']['sleep'])} ({s['under_7h']} of {s['nights']} nights under 7 h)")
    print(f"Avg Deep    : {hm(s['avg']['deep'])} ({s['pct']['deep']:.1f}%) -- [Target: {TARGETS['deep']}]")
    print(f"Avg Light   : {hm(s['avg']['light'])} ({s['pct']['light']:.1f}%) -- [Target: {TARGETS['light']}]")
    print(f"Avg REM     : {hm(s['avg']['rem'])} ({s['pct']['rem']:.1f}%) -- [Target: {TARGETS['rem']}]")
    print(f"Avg Awake   : {hm(s['avg']['awake'])} ({s['pct']['awake']:.1f}%)")
    print("\n=== INSIGHTS ===")
    print("\n".join(insights(s)))
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--days", type=int, default=14, help="number of nights (default 14)")
    ap.add_argument("--end", help="last night, YYYY-MM-DD (default: today, PHT)")
    args = ap.parse_args(argv)
    return analyze_sleep(args.days, date.fromisoformat(args.end) if args.end else None)


if __name__ == "__main__":
    sys.exit(main())
