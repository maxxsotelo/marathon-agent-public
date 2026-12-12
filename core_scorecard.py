"""
core_scorecard.py — the deterministic post-run scorecard (same data in, same text out, any model)
================================================================================================
One command builds the whole review so no AI has to re-derive numbers. Sections:

  1. Readiness        resting HR, body battery, HRV vs baseline, sleep
  2. Run vs intent    time in the athlete's REAL zones (CLAUDE.md / knowledge base section 2) from the
                      per-second HR, then the Rule 8/9 exception check for an under-zone Z2 run
  3. Run card         core_run_card.build_card, in full (CLAUDE.md Rule 6)
  4. Strides          per-second stride deep dive summary + fixed pass/fail checks
  5. Nutrition        energy availability (Rule 7: target >= 45, flag < 30) from live MFP diary +
                      Garmin exercise burn, falling back to Garmin sync / brain_nutrition_log.md if MFP is unavailable
  6. Coach's read     left EMPTY for the AI: it may only interpret, never change numbers above

Usage:
    python core_scorecard.py [YYYY-MM-DD|today|yesterday] [activityId]
Writes reports/scorecard_<date>.md and prints it. Read-only: it never schedules anything.
The thresholds below are the only judgement calls in this file; edit them here, once.
"""

import os
import re
import sys
from datetime import date, timedelta

from core_common import HR_MAX, HR_REST, LEAN_MASS_KG, RUN_TYPE_KEYS, ea_gap_line, today_pht

# ── thresholds (edit here) ──────────────────────────────────────────────────
ZONES = [("Z1", 0, 161), ("Z2", 162, 174), ("Z3", 175, 181), ("Z4", 182, 191), ("Z5", 192, 999)]  # Rule 9
Z2_LOW = 162
ACWR_FLUSH_VETO = 1.40            # Rule 9 exception 1
HEAT_INDEX_EXCEPTION_C = 35.0     # Rule 9 exception 2
FLUSH_PRIOR_TE = 4.0              # Rule 9 exception 3: day after a TE 4.0+ session
EA_TARGET, EA_FLAG = 45, 30       # Rule 7 / sensor_nutrition_audit.py
STRIDE_MIN_PEAK_KPH = 13.5        # a clean 15 s stride should reach at least this
STRIDE_MAX_GCT_MS = 235           # best ground contact in the stride
STRIDE_MIN_CAD = 180              # peak cadence in the stride


def hr_zone(hr):
    for name, lo, hi in ZONES:
        if lo <= hr <= hi:
            return name
    return "Z1"


def fmt_clock(secs):
    secs = int(round(secs))
    return f"{secs // 60}:{secs % 60:02d}"


def section_readiness(client, day):
    L = ["## 1. Readiness (morning of the day, Garmin)", ""]
    try:
        s = client.get_user_summary(day)
        L.append(f"- Resting HR {s.get('restingHeartRate', '?')} bpm | Body Battery now {s.get('bodyBatteryMostRecentValue', '?')}"
                 f" (high {s.get('bodyBatteryHighestValue', '?')}) | Steps {s.get('totalSteps', '?')}")
    except Exception as e:
        L.append(f"- Daily summary unavailable ({type(e).__name__}).")
    try:
        h = client.get_hrv_data(day).get("hrvSummary", {})
        base = h.get("baseline", {}) or {}
        L.append(f"- HRV last night {h.get('lastNightAvg', '?')} ms | 7-day avg {h.get('weeklyAvg', '?')} | "
                 f"balanced range {base.get('balancedLow', '?')}-{base.get('balancedUpper', '?')} | status {h.get('status', '?')}")
    except Exception as e:
        L.append(f"- HRV unavailable ({type(e).__name__}).")
    try:
        sl = client.get_sleep_data(day).get("dailySleepDTO", {})
        tot = (sl.get("sleepTimeSeconds") or 0) / 3600
        L.append(f"- Sleep {tot:.1f} h | deep {(sl.get('deepSleepSeconds') or 0) // 60} min, "
                 f"REM {(sl.get('remSleepSeconds') or 0) // 60} min")
    except Exception as e:
        L.append(f"- Sleep unavailable ({type(e).__name__}).")
    return L


def section_intent(client, day, run, pts):
    from core_run_card import TEMP_BIAS_C, heat_index_c
    L = ["## 2. Run vs intent (the athlete's real HR zones: Z1 <162, Z2 162-174, Z3 175-181, Z4 182-191, Z5 192+)", ""]
    name = run.get("activityName", "")
    intent_z2 = bool(re.search(r"\bZ2\b|zone 2", name, re.I))
    secs = {z[0]: 0.0 for z in ZONES}
    hrpts = [p for p in pts if p.get("hr") and p.get("t")]
    for a, b in zip(hrpts, hrpts[1:]):
        dt = min((b["t"] - a["t"]) / 1000, 5)          # cap gaps (pauses) at 5 s
        if dt > 0:
            secs[hr_zone(a["hr"])] += dt
    total = sum(secs.values()) or 1
    L.append(f"- Session: {name} | planned intent: {'Zone 2' if intent_z2 else 'not Zone 2 (no Z2 in the name)'}")
    L.append("- Time in zone (per-second HR, whole activity): " + " | ".join(
        f"{z} {fmt_clock(secs[z])} ({100 * secs[z] / total:.0f}%)" for z, _, _ in ZONES))
    avg_hr = run.get("averageHR")
    L.append(f"- Avg HR {avg_hr:.0f} / max {run.get('maxHR', 0):.0f} bpm | Z2 floor is {Z2_LOW}" if avg_hr else "- HR missing")

    z2_plus = sum(secs[z] for z in ("Z2", "Z3", "Z4", "Z5")) / total
    if not intent_z2:
        L.append("- Verdict: no Zone 2 target in the session name, so no zone compliance check.")
        return L, secs
    if z2_plus >= 0.5:
        L.append(f"- Verdict: ON TARGET. {100 * z2_plus:.0f}% of the run was Z2 or higher.")
        return L, secs

    L.append(f"- Verdict: UNDER TARGET. Only {100 * z2_plus:.0f}% of the run reached Z2 (the HR floor is {Z2_LOW}).")
    L.append("- Rule 9 exceptions (Zone 1 is allowed only under one of these):")
    # 1. ACWR
    try:
        from actuator_workout_generator import calculate_current_acwr
        acwr = calculate_current_acwr(client)
        L.append(f"  1. ACWR > {ACWR_FLUSH_VETO}: {'YES' if acwr > ACWR_FLUSH_VETO else 'no'} (km-based ACWR now {acwr:.2f})")
    except Exception as e:
        L.append(f"  1. ACWR > {ACWR_FLUSH_VETO}: could not compute ({type(e).__name__}); run sensor_pre_schedule_check.py")
    # 2. heat index
    temps = [p["temp"] for p in pts if p.get("temp")]
    if temps:
        amb = sum(temps) / len(temps) - TEMP_BIAS_C
        hi = heat_index_c(amb)
        L.append(f"  2. Heat index > {HEAT_INDEX_EXCEPTION_C:.0f} C: {'YES' if hi > HEAT_INDEX_EXCEPTION_C else 'no'} (about {hi:.0f} C)")
    else:
        L.append("  2. Heat index: no temperature data")
    # 3. recovery flush day
    try:
        prev = (date.fromisoformat(day) - timedelta(days=1)).isoformat()
        te = max([a.get("aerobicTrainingEffect") or 0 for a in client.get_activities_by_date(prev, prev)] or [0])
        L.append(f"  3. Day after a TE {FLUSH_PRIOR_TE}+ session: {'YES' if te >= FLUSH_PRIOR_TE else 'no'} (yesterday's top aerobic TE {te:.1f})")
    except Exception as e:
        L.append(f"  3. Recovery flush: could not check ({type(e).__name__})")
    L.append("  4. Rule 8 (tired legs are the limiter): CANNOT BE MEASURED. ASK MAX whether his legs were heavy "
             "(a gym or leg session earlier that day counts). If yes, Zone 1 was correct.")
    return L, secs


def section_strides(client, day, run_id):
    from sensor_stride_analysis import build
    text = build(client, day, run_id)
    if "## Rep summary" not in text:
        return ["## 4. Strides", "", "No strides or work reps found in this activity."]
    summary = text[text.index("## Rep summary"):]
    if "timed surges found" in text:
        # Stride pass checks (peak speed, GCT, cadence) are for 10-30 s strides, not ~7/10 surges of a minute.
        return ["## 4. Surges (per-second detail: reports/stride_analysis_" + day + ".md)", "",
                "Timed surges, measured over each whole rep window. The stride pass checks apply to strides only.", "",
                summary]
    L = ["## 4. Strides (per-second detail: reports/stride_analysis_" + day + ".md)", ""]
    L.append(f"Pass checks per stride: peak speed >= {STRIDE_MIN_PEAK_KPH} kph, best GCT <= {STRIDE_MAX_GCT_MS} ms, "
             f"peak cadence >= {STRIDE_MIN_CAD} spm.\n")
    L.append("| stride | peak kph | best GCT | peak cad | result |")
    L.append("|---|---|---|---|---|")
    rows = [r for r in summary.splitlines() if re.match(r"\| \d+ \|", r)]
    for r in rows:
        c = [x.strip() for x in r.strip("|").split("|")]
        try:
            peak = float(c[4].split()[0])
            gct_min = float(c[12].split("/")[1])
            cad_max = float(c[11].split("/")[1])
        except (IndexError, ValueError):
            L.append(f"| {c[0]} | ? | ? | ? | could not parse |")
            continue
        fails = []
        if peak < STRIDE_MIN_PEAK_KPH:
            fails.append("speed")
        if gct_min > STRIDE_MAX_GCT_MS:
            fails.append("GCT")
        if cad_max < STRIDE_MIN_CAD:
            fails.append("cadence")
        L.append(f"| {c[0]} | {peak:.1f} | {gct_min:.0f} | {cad_max:.0f} | {'PASS' if not fails else 'FLAG: ' + ', '.join(fails)} |")
    L += ["", summary]
    return L


def _default_mfp_reader(day):
    try:
        from actuator_mfp_logger import read_mfp_diary_direct
    except Exception as e:
        return None, f"MFP reader unavailable ({type(e).__name__})"
    return read_mfp_diary_direct(day)


def section_nutrition(client, day, end_of_day_pht_hour=21, mfp_reader=None):
    L = ["## 5. Nutrition (Rule 7: energy availability = (eaten - exercise kcal, walking excluded) / lean mass)", ""]
    try:
        s = client.get_user_summary(day)
        garmin_eaten = float(s.get("consumedKilocalories") or 0)
        burned = float(s.get("totalKilocalories") or 0)
        ex = 0.0
        names = []
        for a in client.get_activities_by_date(day, day):
            t = a.get("activityType", {}).get("typeKey", "")
            if t == "walking":
                continue
            ex += a.get("calories") or 0
            names.append(f"{t.replace('_', ' ')} {a.get('calories') or 0:.0f}")
    except Exception as e:
        return L + [f"- Garmin nutrition data unavailable ({type(e).__name__})."]

    mfp_diary, mfp_err = (mfp_reader or _default_mfp_reader)(day)
    totals = (mfp_diary or {}).get("totals") or {}
    meals = (mfp_diary or {}).get("meals") or {}
    mfp_kcal = float(totals.get("calories") or 0) if mfp_diary is not None else 0.0
    has_mfp_items = bool(mfp_diary is not None and any(meals.get(slot) for slot in ("Breakfast", "Lunch", "Dinner", "Snacks")))
    eaten = mfp_kcal if mfp_kcal > 0 else garmin_eaten

    partial = day == today_pht().isoformat()
    if not eaten:
        if mfp_diary is not None:
            L.append(f"- No food logged in MyFitnessPal yet for {day} (checked live MFP diary and Garmin sync).")
        else:
            L.append(f"- No food synced to Garmin for {day} (live MFP diary unavailable: {mfp_err}).")
    else:
        ea = (eaten - ex) / LEAN_MASS_KG
        status = "BELOW FLAG" if ea < EA_FLAG else ("BELOW TARGET" if ea < EA_TARGET else "OK")
        L.append(f"- Eaten {eaten:.0f} kcal | Garmin burn so far {burned:.0f} | exercise kcal {ex:.0f} ({', '.join(names) or 'none'})")
        L.append(f"- **Energy availability {ea:.1f} kcal/kg lean** (target >= {EA_TARGET}, flag < {EA_FLAG}): **{status}**")
        gap = ea_gap_line(eaten, ex)
        if gap and partial:
            L.append(f"- {gap}")
        L.append("- Judge fuelling by EA, not by the MFP goal number (brain_nutrition_log.md). Reference intake: "
                 "easy-run days 2,700-2,800 kcal, 20K+ or threshold days about 3,000.")
        if partial:
            L.append("- Today is still in progress: both numbers can still move (late meals, Garmin's end-of-day burn).")

    if mfp_diary is not None and (mfp_kcal > 0 or has_mfp_items):
        p = float(totals.get("protein_g") or 0)
        c = float(totals.get("carbs_g") or 0)
        f = float(totals.get("fat_g") or 0)
        L.append(f"- **Live MFP macros ({day}):** {mfp_kcal:.0f} kcal | **Protein {p:.1f} g** (target 110-130 g) | "
                 f"**Carbs {c:.1f} g** (target 330-465 g run days) | **Fat {f:.1f} g** (target >= 55 g)")
        slot_parts = []
        for slot in ("Breakfast", "Lunch", "Dinner", "Snacks"):
            items = meals.get(slot) or []
            if not items:
                continue
            sk = sum(float(it.get("calories") or 0) for it in items)
            sp = sum(float(it.get("protein_g") or 0) for it in items)
            sc_ = sum(float(it.get("carbs_g") or 0) for it in items)
            sf = sum(float(it.get("fat_g") or 0) for it in items)
            slot_parts.append(f"{slot} {sk:.0f} kcal ({sp:.1f}g P / {sc_:.1f}g C / {sf:.1f}g F)")
        if slot_parts:
            L.append("- **MFP meals logged:** " + " | ".join(slot_parts))
    elif mfp_diary is not None:
        L.append(f"- **Live MFP macros ({day}):** 0 kcal | Protein 0.0 g | Carbs 0.0 g | Fat 0.0 g "
                 "(nothing logged yet; targets: protein 110-130 g, carbs 330-465 g on run days, fat >= 55 g).")
    else:
        try:
            with open("brain_nutrition_log.md", encoding="utf-8") as fh:
                hits = [ln.strip() for ln in fh if ln.lstrip("| ").startswith(day)]
        except OSError:
            hits = []
        if hits:
            L.append(f"- Logged macros for {day} (from brain_nutrition_log.md; live MFP unavailable: {mfp_err}): {hits[0]}")
        else:
            L.append(f"- Live MFP diary unavailable ({mfp_err}); no row in brain_nutrition_log.md for {day}. "
                     "Targets: protein 110-130 g, carbs 330-465 g on run days, fat >= 55 g.")
    return L


def main():
    from garmin_auth import get_client
    arg = sys.argv[1] if len(sys.argv) > 1 else "today"
    day = {"today": today_pht().isoformat(),
           "yesterday": (today_pht() - timedelta(days=1)).isoformat()}.get(arg, arg)
    aid = sys.argv[2] if len(sys.argv) > 2 else None
    client = get_client()

    out = [f"# Scorecard {day}", "",
           "*Deterministic: generated by core_scorecard.py. The AI may add the Coach's read at the bottom only.*", ""]
    out += section_readiness(client, day) + [""]

    from core_run_card import build_card, load
    loaded = load(client, day, aid)
    if not loaded:
        out += ["## Run", "", f"No running activity found on {day}."]
        run = None
    else:
        run, pts, _ = loaded
        intent, _secs = section_intent(client, day, run, pts)
        out += intent + [""]
        out += ["## 3. Run card", "", build_card(client, day, run["activityId"]), ""]
        out += section_strides(client, day, run["activityId"]) + [""]
    out += section_nutrition(client, day) + [""]
    out += ["## 6. Coach's read (AI: 5 lines max, interpret only, do not change any number above; "
            "ask the athlete the Rule 8 question if it is open)", "", "_pending_", ""]

    text = "\n".join(out)
    os.makedirs("reports", exist_ok=True)
    with open(f"reports/scorecard_{day}.md", "w", encoding="utf-8") as fh:
        fh.write(text + "\n")
    print(text)


if __name__ == "__main__":
    main()
