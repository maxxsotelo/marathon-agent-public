"""
ci_morning_check.py — the morning check with no AI (GitHub Actions or by hand)
==============================================================================
Runs the deterministic part of the daily routine and writes one short,
phone-readable report:

  1. HRV (option B), sleep, resting HR, readiness: from the gate itself.
  2. Today's planned session(s) through sensor_pre_schedule_check.py:
     CLEARED / BLOCKED / CONSULT, with the reasons and, for a blocked hard
     session, the easy alternative to do instead.
  3. Yesterday's activities, and the full run analysis report for a run.
  4. Yesterday's nutrition (energy availability flag).
  5. Garmin token age and the renewal reminder.
  6. Sundays: the progress tracker (brain_athlete_history.md), the Breakthrough Week check and the weekly
     retrain of the personal models (scripts/learn_weekly.py: efficiency, pace bands, habits).
  7. The 1st of a month: last month's yearbook PDF (reports/yearbook/YYYY-MM_monthly.pdf).
  Every day it first adds yesterday to the training ledger (scripts/ledger.py --morning, data/ledger/).

It never changes the Garmin calendar: no AI is deciding, so it only reports.
The report goes to reports/morning/YYYY-MM-DD.md and stdout. Exit code 1 only
for a Garmin auth error (so the GitHub Action fails and GitHub emails the athlete).

Which sessions to check comes from the week plan: a day's "gates" list, e.g.
    "gates": [{"type": "tempo", "duration": 60, "intensity": "threshold", "label": "Threshold 4x8"}]
Without "gates", the session is inferred from the day's label (marked "inferred").

Usage:
    python ci_morning_check.py [--date YYYY-MM-DD]
"""

import argparse
import json
import os
import re
import subprocess
import sys
import urllib.request
from datetime import date, timedelta

from core_common import today_pht

REPO = os.path.dirname(os.path.abspath(__file__))
TOKEN_CREATED = os.environ.get("GARMIN_TOKEN_CREATED") or "2026-10-07"   # unset repo variables arrive as ""
TOKEN_RENEW_BY = os.environ.get("GARMIN_TOKEN_RENEW_BY") or "2026-10-31"   # CLAUDE.md, Garmin token
TOKEN_WARN_DAYS = 3
DASH_DAYS = os.path.join(REPO, "data", "dashboard", "days.csv")   # yesterday's export (morning check)
SLEEP_DEBT_H = 6.5   # 7-night average below this: sleep-debt line (P37)
HARD_INTENSITIES = {"marathon", "threshold", "vo2max"}

# Label keywords -> gate arguments, used only when a plan day has no "gates" list.
INFER = [
    (r"long run", {"type": "long_run", "duration": 110, "intensity": "easy"}),
    (r"threshold|tempo|cruise", {"type": "tempo", "duration": 60, "intensity": "threshold"}),
    (r"vo2|interval", {"type": "intervals", "duration": 50, "intensity": "vo2max"}),
    (r"legs.*(heavy|strength)|heavy legs", {"type": "legs_heavy", "duration": 50}),
    (r"legs", {"type": "legs_light", "duration": 45}),
    (r"push|pull|upper", {"type": "upper_body", "duration": 50}),
    (r"bike|spin|skierg|flush", {"type": "easy_cardio", "duration": 30}),
    (r"recovery|shakeout|easy", {"type": "easy", "duration": 40, "intensity": "easy"}),
    (r"core", {"type": "core", "duration": 15}),
]


def run(cmd: list[str]) -> tuple[int, str]:
    p = subprocess.run([sys.executable, *cmd], cwd=REPO, capture_output=True, text=True)
    return p.returncode, (p.stdout or "") + (p.stderr or "")


def auth_failed(out: str) -> bool:
    return "[GARMIN AUTH ERROR]" in out


def planned_sessions(day: str) -> tuple[str, list[dict]]:
    sys.path.insert(0, REPO)
    from brain_current_week_plan import plan
    d = plan["days"].get(day)
    if not d:
        return "No day in the week plan (plan the new week).", []
    label = d.get("label", "")
    if d.get("gates"):
        return label, d["gates"]
    found = []
    for part in re.split(r"\+|->|,", label.split("|", 1)[-1]):
        for pattern, gate in INFER:
            if re.search(pattern, part, re.I):
                found.append({**gate, "label": part.strip() + " (inferred)"})
                break
    return label, found


def gate(day: str, g: dict) -> dict:
    cmd = ["sensor_pre_schedule_check.py", "--type", g["type"], "--duration", str(g["duration"]),
           "--date", day, "--json"]
    if g.get("intensity"):
        cmd += ["--intensity", g["intensity"]]
    if g.get("mp_minutes"):
        cmd += ["--mp-minutes", str(g["mp_minutes"])]
    code, out = run(cmd)
    if auth_failed(out):
        return {"auth_error": True, "out": out}
    last = out.strip().splitlines()[-1] if out.strip() else ""
    try:
        res = json.loads(last)
    except json.JSONDecodeError:
        res = {"verdict": f"ERROR (exit {code})", "code": code, "items": [], "raw": out[-800:]}
    return res


def alternative(g: dict) -> str:
    if g["type"] in ("tempo", "intervals", "long_run") or g.get("intensity") in HARD_INTENSITIES:
        return f"Do instead: easy run {g['duration']} min (HR in Zone 1), or easy bike/SkiErg."
    if g["type"] in ("legs_heavy", "hiit"):
        return "Do instead: upper body, core or an easy spin."
    return "Do instead: rest, easy walk or easy spin."


def ai_coach_analysis(deterministic_report: str, day: str) -> str:
    """If GEMINI_API_KEY is available, generate a short, nuanced AI coaching briefing."""
    api_key = (os.environ.get("GEMINI_API_KEY") or "").strip()
    if not api_key:
        return ""
    try:
        from brain_current_week_plan import plan
        day_plan = json.dumps(plan["days"].get(day, {}), indent=2)
    except Exception:
        day_plan = "{}"
    notes_head = ""
    notes_path = os.path.join(REPO, "brain_session_notes.md")
    if os.path.exists(notes_path):
        with open(notes_path, encoding="utf-8") as f:
            notes_head = "".join(f.readlines()[:35])

    prompt = (
        "You are Antigravity, the athlete's AI marathon coach. Write a concise, phone-readable "
        "## AI Coach Analysis (4-6 bullet points) to append to today's morning check.\n"
        "Rules:\n"
        "- Never invent numbers. Use ONLY the telemetry in the report and notes below.\n"
        "- Interpret how overnight vitals (HRV Option B, sleep, RHR, TRS) and yesterday's strain/fueling "
        "(intake, burn, net, EA) affect today's planned session.\n"
        "- Mention the specific shoe, pacing/HR zone target (Z2 162-174 default aerobic, Z1 <162 recovery), "
        "split-run timing rule (<=90 min gap if splitting), and watch points (left wrist Rule 14, right outer thigh, Boston 12 arch check).\n"
        "- Keep weight/food wording strictly neutral (describe numbers, no judgments).\n\n"
        f"--- DETERMINISTIC REPORT ({day}) ---\n{deterministic_report}\n\n"
        f"--- TODAY'S PLAN ({day}) ---\n{day_plan}\n\n"
        f"--- RECENT SESSION NOTES ---\n{notes_head}"
    )
    payload = json.dumps({"contents": [{"parts": [{"text": prompt}]}]}).encode("utf-8")
    last_err = None
    for model_name in ("gemini-2.5-flash", "gemini-flash-latest", "gemini-2.5-pro"):
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model_name}:generateContent"
        req = urllib.request.Request(url, data=payload, method="POST",
                                     headers={"Content-Type": "application/json", "x-goog-api-key": api_key})
        try:
            with urllib.request.urlopen(req, timeout=25) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            text = data["candidates"][0]["content"]["parts"][0]["text"].strip()
            if not text.startswith("##"):
                text = "## AI Coach Analysis (Antigravity)\n" + text
            return text
        except Exception as e:
            last_err = e
    return f"## AI Coach Analysis\n- *(Cloud AI summary skipped: {last_err})*"


def tracker_lines(code: int, output: str) -> list[str]:
    """What the Sunday progress tracker did: updated, updated with Garmin data gaps, or failed."""
    if code != 0 or "[written]" not in output:
        tail = (output.strip().splitlines() or ["no output"])[-1][:200]
        return [f"- ⚠️ Progress tracker FAILED (exit {code}): brain_athlete_history.md was NOT updated. Last line: {tail}"]
    lines = ["- Progress tracker updated (brain_athlete_history.md). Plan next week: say where you'll be Thu-Sun."]
    for l in output.splitlines():
        if l.startswith("[DATA GAP]"):
            lines.append(f"- ⚠️ Garmin data gap: {l[len('[DATA GAP]'):].strip()} (last known values kept in the history file)")
    return lines


def breakthrough_lines(code: int, output: str) -> list[str]:
    """Sunday: does the week earn a Breakthrough PDF (reports/yearbook/README.md triggers)?"""
    lines = output.strip().splitlines()
    verdict = next((l for l in lines if l.startswith("VERDICT:")), None)
    if code != 0 or not verdict:
        return [f"- Breakthrough check could not run (exit {code})."]
    if "NORMAL WEEK" in verdict:
        return ["- Breakthrough check: normal week, no yearbook PDF."]
    icon = "🏆" if "QUALIFIES" in verdict else "🤔"
    out = [f"- {icon} Breakthrough check: {verdict[len('VERDICT:'):].strip()}"]
    out += [f"  - {l.strip()}" for l in lines if l.strip().startswith(("[CONFIRMED", "[CONFIRM?"))]
    out += [f"  - {l}" for l in lines if l.startswith(("Build it:", "CANDIDATE only"))]
    return out


def ledger_lines(code: int, output: str) -> list[str]:
    """The daily ledger upsert (scripts/ledger.py --morning): silent when it worked, one warning line if not."""
    if code == 0:
        return []
    tail = (output.strip().splitlines() or ["no output"])[-1][:200]
    return [f"- ⚠️ Training ledger not updated (exit {code}): {tail}. The models learn from it; rerun "
            "`python scripts/ledger.py --morning` through the Cloud agent."]


def model_lines(code: int, output: str) -> list[str]:
    """Sunday: what the weekly retrain (scripts/learn_weekly.py) learned, from its [MODELS] summary."""
    if code != 0 or "[MODELS]" not in output:
        tail = (output.strip().splitlines() or ["no output"])[-1][:200]
        return [f"- ⚠️ Weekly model retrain FAILED (exit {code}): {tail}. Last week's pace bands stay; "
                "after 14 days without a retrain workouts fall back to HR only."]
    summary = output.split("[MODELS]", 1)[1].strip().splitlines()
    return ["Models retrained on your own data (they never change a gate or a plan):"] + \
        [f"  {l}" for l in summary if l.startswith("- ")]


def review_lines(today: date) -> list[str]:
    """The open block review's next steps (scripts/review_calendar.py); nothing once decision.md exists."""
    try:
        sys.path.insert(0, os.path.join(REPO, "scripts"))
        import review_calendar
        lines = review_calendar.report_lines(today)
    except Exception as e:   # never let the reminder break the report
        return [f"## Block review", f"- Status unavailable ({type(e).__name__}).", ""]
    return (["## Block review"] + [l if l.startswith("  ") else f"- {l}" for l in lines] + [""]) if lines else []


def monthly_yearbook_due(today: date) -> str | None:
    """On the 1st of a month, the month whose yearbook is due ('YYYY-MM'); otherwise None."""
    if today.day != 1:
        return None
    return (today - timedelta(days=1)).strftime("%Y-%m")


def monthly_yearbook_lines(today: date, runner=None) -> list[str]:
    """Build last month's yearbook PDF once, on the 1st (reports/yearbook/README.md cadence)."""
    month = monthly_yearbook_due(today)
    if not month:
        return []
    rel = f"reports/yearbook/{month}_monthly.pdf"
    if os.path.exists(os.path.join(REPO, rel)):
        return ["## Monthly yearbook", f"- {rel} already exists.", ""]
    code, outp = (runner or run)(["scripts/build_achievement_pdf.py", "--mode", "monthly", "--month", month, "--out", rel])
    if code == 0:
        return ["## Monthly yearbook", f"- 📘 Built {rel} (last month's recap). Open it in the repo or the GitHub app.", ""]
    tail = (outp.strip().splitlines() or ["no output"])[-1][:200]
    return ["## Monthly yearbook", f"- ⚠️ Could not build {rel} (exit {code}): {tail}", ""]


def sleep_week_line(today: date, last_night_h: float | None, days_csv: str = DASH_DAYS) -> str | None:
    """Average sleep over the last 7 nights: the dashboard export for the previous six, Garmin for last
    night. None with fewer than 4 nights known (nothing is estimated)."""
    import csv
    nights = {}
    try:
        with open(days_csv, newline="", encoding="utf-8") as fh:
            for r in csv.DictReader(fh):
                d = r.get("date", "")
                if (today - timedelta(days=6)).isoformat() <= d < today.isoformat() and (r.get("sleep_h") or "").strip():
                    nights[d] = float(r["sleep_h"])
    except (OSError, ValueError):
        pass
    if last_night_h is not None:
        nights[today.isoformat()] = last_night_h
    if len(nights) < 4:
        return None
    avg = sum(nights.values()) / len(nights)
    short = sum(1 for h in nights.values() if h < 7)
    line = f"- Sleep, last {len(nights)} nights: average {avg:.1f} h, {short} under 7 h"
    if avg < SLEEP_DEBT_H:
        line += (" ⚠️ Sleep debt: aim for 7+ h tonight; a hard session costs more after short nights "
                 "and short sleep is linked to injury (P37).")
    return line


def checkin_lines() -> list[str]:
    """Sunday: the weekly check-in (two numbers) and its two-week rules."""
    try:
        sys.path.insert(0, os.path.join(REPO, "scripts"))
        import checkin
        return ["Weekly check-in (Sunday, two numbers 1-10: enjoyment, life stress):"] + checkin.summary_lines(checkin.load())
    except Exception as e:   # never let the check-in break the report
        return [f"- Weekly check-in unavailable ({type(e).__name__})."]


def short_label(label: str) -> str:
    """'Friday | the work city: Easy 4K + strides | 4.0 km Run' -> 'the work city: Easy 4K + strides'."""
    parts = [p.strip() for p in label.split("|")]
    return parts[1] if len(parts) > 1 and parts[1] else parts[0]


def week_target_km(plan: dict) -> float | None:
    m = re.search(r"(\d+(?:\.\d+)?)\s*km", str((plan.get("meta") or {}).get("load_target", "")))
    return float(m.group(1)) if m else None


def week_run_km(client, today: date) -> float | None:
    """Running km logged in Garmin from Monday through yesterday (None if it can't be read)."""
    monday = today - timedelta(days=today.weekday())
    if monday >= today:
        return 0.0
    try:
        acts = client.get_activities_by_date(monday.isoformat(), (today - timedelta(days=1)).isoformat()) or []
    except Exception:
        return None
    return sum((a.get("distance") or 0) / 1000 for a in acts
               if "running" in (a.get("activityType") or {}).get("typeKey", ""))


def tomorrow_info(plan: dict, today: date) -> tuple[str | None, bool]:
    d = (plan.get("days") or {}).get((today + timedelta(days=1)).isoformat())
    if not d:
        return None, False
    long_run = any(g.get("type") == "long_run" for g in d.get("gates") or []) or \
        bool(re.search(r"long run", d.get("label", ""), re.I))
    return short_label(d.get("label", "")), long_run


def hrv_glance(h: dict) -> str:
    if h.get("missing"):
        return "no overnight HRV (hard sessions need it)"
    if h.get("trips"):
        return f"HRV low ({h.get('last_night')} ms): no Zone 4/5 today"
    if h.get("low_night"):
        return f"HRV {h.get('last_night')} ms, one low night (warning only)"
    return f"HRV OK ({h.get('last_night')} ms)"


def glance_lines(*, label: str, results: list, hrv: dict, trs: float | None, sleep_h: float | None,
                 yesterday: list[str], ea: float | None, week_done: float | None, week_target: float | None,
                 tomorrow: str | None, tomorrow_long: bool, token_days_left: int | None) -> list[str]:
    """A 5-8 line summary for a phone glance (and Claude Duet's morning brief). Facts from the report only."""
    names = {0: "✅ cleared", 1: "⛔ BLOCKED", 2: "🤔 your call (consult)"}
    if results:
        bits = []
        for g, r in results:
            v = names.get(r.get("code"), f"⚠️ {r.get('verdict', '?')}")
            bit = f"{g.get('label') or g['type']}: {v}"
            if r.get("code") == 1:
                bit += f" ({alternative(g)})"
            bits.append(bit)
        today_line = "; ".join(bits)
    else:
        today_line = f"{short_label(label)} (nothing to gate)"
    out = ["## At a glance", f"- **Today:** {today_line}"]

    body = [hrv_glance(hrv)]
    if trs is not None:
        body.append(f"readiness {trs:.0f}" + (" (below 50: Zone 2 cap)" if trs < 50 else ""))
    if sleep_h:
        body.append(f"sleep {sleep_h:.1f} h")
    out.append(f"- **Body:** {', '.join(body)}")

    runs = [l[2:] for l in yesterday if "/km" in l]
    if runs:
        y = runs[0] if len(runs) == 1 else f"{len(runs)} runs; {runs[0]}"
    elif yesterday and "Rest day" in yesterday[0]:
        y = "rest day"
    else:
        y = f"no run ({len(yesterday)} other activit{'y' if len(yesterday) == 1 else 'ies'})"
    out.append(f"- **Yesterday:** {y}")

    if ea is not None:
        tag = "LOW, eat more carbs today" if ea < 30 else ("OK" if ea < 45 else "good")
        out.append(f"- **Fuel:** energy availability {ea:.1f} yesterday ({tag}; target 45)")
    if week_done is not None and week_target:
        out.append(f"- **Week:** {week_done:.1f} of {week_target:g} km run so far (the plan is the ceiling)")
    if tomorrow:
        out.append(f"- **Tomorrow:** {tomorrow}" + (" → long run: carb-forward day today, sleep early" if tomorrow_long else ""))
    if token_days_left is not None and token_days_left <= TOKEN_WARN_DAYS:
        when = "overdue" if token_days_left < 0 else "due"
        out.append(f"- **Heads-up:** Garmin token renewal {when}: renew it on your PC.")
    return out + [""]


def glance_subject(day: date, results: list, tomorrow_long: bool) -> str:
    if not results:
        state = "rest / nothing to gate"
    elif any(r.get("code") == 1 for _, r in results):
        state = "⛔ session blocked"
    elif any(r.get("code") == 2 for _, r in results):
        state = "🤔 consult"
    else:
        state = "✅ cleared"
    return f"Marathon {day:%a %b %d}: {state}" + (" | long run tomorrow" if tomorrow_long else "")


def yesterday_lines(client, day: date) -> list[str]:
    acts = client.get_activities_by_date(day.isoformat(), day.isoformat())
    lines = []
    for a in sorted(acts, key=lambda a: a.get("startTimeLocal", "")):
        kind = a.get("activityType", {}).get("typeKey", "")
        if kind == "walking":
            continue
        km = (a.get("distance") or 0) / 1000
        mins = (a.get("duration") or 0) / 60
        bits = [f"{a.get('activityName', kind)}", f"{mins:.0f} min"]
        if km >= 0.5:
            bits.append(f"{km:.2f} km")
            if "running" in kind:
                pace = round(mins * 60 / km)
                bits.append(f"{pace // 60}:{pace % 60:02d}/km")
        if a.get("averageHR"):
            bits.append(f"avg HR {a['averageHR']:.0f}")
        if a.get("aerobicTrainingEffect"):
            bits.append(f"TE {a['aerobicTrainingEffect']:.1f}")
        lines.append("- " + " | ".join(bits))
    return lines or ["- Rest day (no activity logged)."]


def sidecar(day: str, results: list[tuple[dict, dict]], sleep_score: int | None) -> dict:
    """Machine-readable twin of the report (read by scripts/watch_feed.py)."""
    verdicts = {0: "cleared", 1: "blocked", 2: "consult"}
    gates = [{"label": g.get("label") or g["type"], "type": g["type"],
              "verdict": verdicts.get(r.get("code"), "error")} for g, r in results]
    return {"v": 1, "date": day, "sleep_score": sleep_score, "gates": gates}


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description="Morning check without AI.")
    ap.add_argument("--date", default=None, help="YYYY-MM-DD (default: today, PHT)")
    args = ap.parse_args()
    today = date.fromisoformat(args.date) if args.date else today_pht()
    day, yday = today.isoformat(), today - timedelta(days=1)

    from garmin_auth import get_client
    client = get_client()     # exits with [GARMIN AUTH ERROR] on a bad token

    out = [f"# Morning check {day} ({today:%a})", ""]

    # Training ledger (build_plan T15): yesterday's activities with the athlete's ratings, vitals, today's plan snapshot.
    # First, so the Sunday retrain below learns from yesterday too.
    ledger_warn = ledger_lines(*run(["scripts/ledger.py", "--morning", "--date", day]))

    # Today's sessions through the gate
    label, sessions = planned_sessions(day)
    results = [(g, gate(day, g)) for g in sessions]
    if any(r.get("auth_error") for _, r in results):
        print("[GARMIN AUTH ERROR] during the gate check: renew the token.")
        sys.exit(1)

    # Readiness: the same helpers the gate uses
    from core_common import describe_hrv, hrv_status, readiness
    h = hrv_status(client, today)
    r = readiness(client, today)
    trs = r.get("trs")
    out += ["## Readiness", f"- HRV (option B): {describe_hrv(h)}"]
    sleep = (client.get_sleep_data(day) or {}).get("dailySleepDTO", {}) or {}
    secs, score = sleep.get("sleepTimeSeconds"), ((sleep.get("sleepScores") or {}).get("overall") or {}).get("value")
    if secs:
        out.append(f"- Sleep {secs / 3600:.1f} h" + (f", score {score}" if score else ""))
    week = sleep_week_line(today, secs / 3600 if secs else None)
    if week:
        out.append(week)
    if r.get("trs") is not None:
        out.append(f"- Readiness (TRS) {r['trs']:.0f}" + (" (below 50: Zone 2 cap)" if r["trs"] < 50 else ""))
    out.append("")

    out += ["## Today", f"Plan: {label}"]
    if not sessions:
        out.append("- Nothing to gate today.")
    for g, r in results:
        name = g.get("label") or g["type"]
        verdict = r.get("verdict", "?")
        icon = {0: "✅", 1: "⛔", 2: "🤔"}.get(r.get("code"), "⚠️")
        out.append(f"- {icon} **{name}**: {verdict}")
        for i in r.get("items", []):
            if i["level"] in ("BLOCK", "CONSULT", "WARN"):
                out.append(f"  - {i['level'].lower()}: {i['message']}")
        if r.get("code") == 1:
            out.append(f"  - {alternative(g)}")
        if r.get("code") == 2:
            out.append("  - Your call (consult): take the easier option if unsure, or ask the coach.")
    out.append("")

    # Yesterday
    yest = yesterday_lines(client, yday)
    out += [f"## Yesterday ({yday:%a %b %d})"] + yest
    code, ra = run(["core_run_analysis.py", yday.isoformat()])
    summary = [l for l in ra.splitlines() if l.startswith("[OK]")]
    out += [f"- Run analysis: {l[5:]}" for l in summary]
    if "## Run card —" in ra:
        card_text = "## Run card —" + ra.split("## Run card —", 1)[1].strip()
        out += ["", card_text]
    out.append("")

    # Also generate run analysis for today if a run has already been completed today
    run(["core_run_analysis.py", day])

    # Nutrition
    code, nut = run(["sensor_nutrition_audit.py", "1", yday.isoformat()])
    row = next((l for l in nut.splitlines() if l.startswith(yday.isoformat())), None)
    out.append("## Food (yesterday)")
    ea = None
    if row:
        cols = row.split()
        try:
            ea = float(cols[5])
        except (ValueError, IndexError):
            pass
        out.append(f"- Eaten {cols[1]} kcal, burned {cols[2]}, net {cols[3]}, energy availability {cols[5]} (target 45, flag < 30)")
        try:
            if float(cols[5]) < 30:
                out.append("- ⚠️ LOW energy availability: eat more today, especially carbs around training.")
        except (ValueError, IndexError):
            pass
    else:
        out.append("- No food logged in Garmin for yesterday.")
    out.append("")

    # Token
    age = (today - date.fromisoformat(TOKEN_CREATED)).days
    renew = date.fromisoformat(TOKEN_RENEW_BY)
    out.append("## Garmin token")
    out.append(f"- {age} days old; planned renewal by {renew:%a %b %d}.")
    if (renew - today).days <= TOKEN_WARN_DAYS:
        out.append("- 🔔 Renew it on your PC this week (CLAUDE.md, Garmin token), then update the "
                   "GARMIN_TOKENS secret and the GARMIN_TOKEN_CREATED / GARMIN_TOKEN_RENEW_BY variables.")
    out.append("")

    # Sundays: progress tracker
    if today.weekday() == 6:
        code, tr = run(["core_progress_tracker.py"])
        out += ["## Sunday"] + tracker_lines(code, tr)
        code, bt = run(["scripts/detect_breakthrough.py"])   # reads repo files only, after the tracker
        out += breakthrough_lines(code, bt)
        out += model_lines(*run(["scripts/learn_weekly.py", "--today", day]))   # ledger only, no Garmin
        out += checkin_lines() + [""]

    # Block review (docs/REVIEW_PROTOCOL.md): whose turn it is, until the athlete's decision.md is in
    out += review_lines(today)

    # 1st of the month: last month's yearbook
    out += monthly_yearbook_lines(today)
    if ledger_warn:
        out += ["## Data"] + ledger_warn + [""]

    # At a glance (top of the report; also the email Claude Duet reads for the morning brief)
    sys.path.insert(0, REPO)
    from brain_current_week_plan import plan as week_plan
    tmr, tmr_long = tomorrow_info(week_plan, today)
    glance = glance_lines(label=label, results=results, hrv=h, trs=trs, sleep_h=secs / 3600 if secs else None,
                          yesterday=yest, ea=ea, week_done=week_run_km(client, today),
                          week_target=week_target_km(week_plan), tomorrow=tmr, tomorrow_long=tmr_long,
                          token_days_left=(renew - today).days)
    out[2:2] = glance
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as f:
            f.write(f"subject={glance_subject(today, results, tmr_long)}\n")

    base_report = "\n".join(out)
    ai_section = ai_coach_analysis(base_report, day)
    if ai_section:
        out += [ai_section, ""]

    report = "\n".join(out)
    os.makedirs(os.path.join(REPO, "reports", "morning"), exist_ok=True)
    with open(os.path.join(REPO, "reports", "morning", f"{day}.md"), "w", encoding="utf-8") as f:
        f.write(report + "\n")
    with open(os.path.join(REPO, "reports", "morning", f"{day}.json"), "w", encoding="utf-8") as f:
        json.dump(sidecar(day, results, score), f, indent=1)
    print(report)


if __name__ == "__main__":
    main()
