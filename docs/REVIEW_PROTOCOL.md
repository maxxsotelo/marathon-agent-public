# Block reviews and Claude hand-offs (the athlete, Oct 31, 2026)

Antigravity runs the marathon agent day to day. Claude (Claude Code) is reserved for the athlete's day job and is used only for:
1. **Monthly and quarterly block reviews** (both agents, head to head, see below).
2. **Unusual code changes**: anything touching the gate (`sensor_pre_schedule_check.py`), `core_common.py`, the uploaders, `CLAUDE.md`, or more than ~3 files at once.
3. **New project implementations**: a new tool, dashboard, data source or system.

## When Antigravity should suggest Claude
Say it once, in one line ("This is a Claude job: <reason>. Want me to prepare the hand-off?"), when:
- a monthly or quarterly review step is Claude's and the scheduled task has not done it (schedule below);
- a requested change matches item 2 or 3 above;
- Antigravity has tried to fix the same bug twice and it still fails.
Never for the daily briefing, logging, scheduling, run cards or ordinary deep run analysis: Antigravity owns those.

**Hand-off note:** add a `[Antigravity -> Claude]` entry at the top of `brain_session_notes.md`: the task, the files involved, what "done" means, and any data Claude needs. Commit and push. The athlete then opens a fresh Claude session and pastes the Claude prompt below:

```text
Block review for <YYYY-MM>. git pull, read CLAUDE.md and docs/REVIEW_PROTOCOL.md, then use ONLY reviews/<YYYY-MM>/packet/ plus the repo files it lists. Write reviews/<YYYY-MM>/claude.md with the protocol's template. Do not open antigravity.md until claude.md is pushed. Then read antigravity.md and write critique_by_claude.md. Commit and push. Keep it to this task; no other changes.
```

## Review schedule (PHT): automatic, by training month (the athlete, Dec 9, 2026)
- **Training months, not calendar months.** Training weeks run Monday to Sunday, and a week belongs to the month of its
  Thursday (the month holding most of its days). November 2026 = the weeks of Nov 2 to Nov 29; the week of Mon Nov 30
  is December's first.
- **Review day:** the Monday that starts the next training month (November 2026 -> Mon Nov 30). `python
  scripts/review_calendar.py` prints the open review, its period, its folder and whose turn it is.
- **Quarterly:** when the new training month is January, April, July or October, the review covers the three training
  months before (`reviews/YYYY-Qn/`) and replaces that monthly review. The first: 2026-Q4, review day Mon Jan 4, 2027.

## Who does what, automatically
1. **Packet (GitHub Actions, no AI):** the `Block review packet` workflow runs every morning before 7:00 and, on the
   first run on or after the review day, builds `reviews/<id>/packet/` (`scripts/review_packet.py`: the protocol's script
   outputs, the telemetry rundown, the period's ledger rows and week plans, the latest model report and the last
   decision), commits it and opens a `block-review` issue. It never rebuilds a packet.
2. **Antigravity (its daily 7:00 routine, CLAUDE.md step 8):** when `review_calendar.py` lists an Antigravity step, it
   writes `antigravity.md` from the packet without opening `claude.md`, and once both analyses exist,
   `critique_by_antigravity.md`.
3. **Claude (a scheduled task, Mondays and Thursdays ~12:35 PHT):** the same for `claude.md` and `critique_by_claude.md`.
   Nothing to do = no changes.
4. **The athlete:** the morning check's "Block review" section says when the decision is his: `decision.md`. Antigravity turns
   it into week plans. The section stays until `decision.md` exists.
Manual hand-off below still works (e.g. if a scheduled run failed).

## The head-to-head review
Fair test: both agents get the **same data packet** and the **same template**, and each writes its analysis **without reading the other's**.

1. **Packet (Antigravity, before the review weekend)** in `reviews/YYYY-MM/packet/`:
   - `core_progress_tracker.py` and `core_block_auditor.py` output; `sensor_nutrition_audit.py 30` (90 for quarterly); `core_strength_progression.py`; `core_sleep_analysis.py`; `core_plan_checks.py` for the last 4 weeks.
   - The period's week plans (`archive/week_plans/`), `brain_decision_log.md` entries, injury and wrist notes, weigh-ins (fasted mornings only), and a CSV of all runs (date, km, time, avg HR, TE, shoe, location).
   - `README.md` listing what is in the packet and any data gaps.
   Commit and push the packet before either analysis starts.
2. **Analyses (independent):** `reviews/YYYY-MM/antigravity.md` and `reviews/YYYY-MM/claude.md`. Neither agent opens the other's file before its own is pushed.
3. **Cross-critique:** each agent then reads the other's file and writes `reviews/YYYY-MM/critique_by_<agent>.md`: where it agrees, where it disagrees and why (with numbers from the packet), what the other missed.
4. **Decision:** the athlete writes or dictates `reviews/YYYY-MM/decision.md`: the plan for the next block. Antigravity turns it into week plans.

## Analysis template (both agents use exactly this)
1. **Verdicts:** improving / plateau / declining for each tracker trend, with the numbers.
2. **What worked** and **what didn't** (sessions, weekly volume, quality, long runs, strength), with evidence.
3. **Load and recovery:** ACWR range, hard sessions per week, HRV and RHR trend, sleep.
4. **Injury and risk watch:** left wrist (Rule 14), right outer thigh, Achilles, anything new.
5. **Fuel:** energy availability and intake vs burn averages. Neutral wording; weight as fasted-morning averages only.
6. **Strength:** progress on the main lifts, weekly sets per muscle, repeats or gaps.
7. **Next block plan:** goal, weekly km targets, long-run progression (P8), quality sessions (P15), strength split, one recovery week, cited PRINCIPLES IDs.
8. **Confidence and data gaps:** what the numbers can't tell, and what to measure next.
