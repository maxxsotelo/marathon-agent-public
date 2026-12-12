# Deep review playbook (any model: Claude, Gemini, others)

A deep review looks at everything the repo knows about the athlete (telemetry, history, plans, food, lifting, behaviour),
checks it against research, and ends with a short, ranked list of changes that are **impactful and sustainable**.
It complements the monthly block review (`docs/REVIEW_PROTOCOL.md`); its packet can feed that review too.
First one: `reviews/2026-11-deep/` (Claude, Nov 22, 2026).

## Cadence
On the athlete's request, and at least once a quarter (with the quarterly block review). Any model can run every step:
the packet needs no Garmin login.

## Steps
1. **Packet (deterministic, same for every model):**
   ```bash
   git pull --rebase origin main
   python scripts/telemetry_review.py            # writes reviews/<YYYY-MM>-deep/packet/
   ```
   Commit the packet before any analysis. If the packet for this month already exists, use it as it is: two
   models must analyse the same numbers. (Through the Cloud agent: `python scripts/telemetry_review.py` is allowlisted.)
2. **Independent analyses:** `reviews/<YYYY-MM>-deep/claude.md`, `reviews/<YYYY-MM>-deep/gemini.md`, ... Each model
   writes its own **without opening the others'** until its own is pushed.
3. **Cross-critique:** each model reads the others and writes `critique_by_<model>.md`: agree, disagree (with packet
   numbers), what the other missed.
4. **Decision:** the athlete picks; `decision.md` records it; the coach turns it into plans, rules (CLAUDE.md), principles
   (PRINCIPLES.md) and build tasks (`build_plan/TASKS.md`).

## What to read
- The packet: `rundown.md` (all sections and auto-flags), `weekly.csv`, `run_biomech.csv`, `adherence.csv`.
- `CLAUDE.md`, `brain_knowledge_base.md` (the athlete's Rules 1-14 win over the library; note a conflict once),
  `knowledge_base/PRINCIPLES.md`, `knowledge_base/RESEARCH_LOG.md`, `brain_decision_log.md`, the latest
  `brain_session_notes.md` entries, `brain_long_term_roadmap.md`, the last review's `decision.md`.

## Research rules
- `RESEARCH_LOG.md` first. Search only what it doesn't answer; log every new lookup there with sources.
- Grade evidence as PRINCIPLES.md does (A meta-analysis/consensus, B several studies or strong coaching consensus,
  C one source or plausible). Say when a study is small, observational, a preprint or on a different population.
- Never turn a correlation from the packet into a finding: the packet marks small samples.

## The behaviour lens (required)
Pattern recommendations on how the athlete actually behaves, from his own logs, not on an ideal athlete:
- **Name the habits plainly, good and bad**, with the numbers (e.g. "0 skipped, 3 extra runs, 3 extended by ~21 %, 1 shortened").
  No flattery, no scolding.
- **Don't comply by default.** If a request or habit would reinforce a pattern the data flags (doing more than
  planned, PR-chasing on long runs, short sleep, under-fuelling run days), say so and offer the version that uses
  the drive safely (bonus caps, benchmarks, process rewards).
- **Sustainable beats optimal.** A change the athlete won't keep is worth nothing: prefer changes that ride an existing habit,
  cost minutes not hours, and need no daily manual input (he rejected daily check-ins; weekly two numbers are fine).
- the athlete's motivation runs on novelty, structure and visible progress (PDFs, PRs, dashboard). Rewards fade (gamification
  effects shrink within weeks), so rotate them, and tie them to process, not only to speed.

## Analysis template
1. **Verdicts:** improving / plateau / declining per trend, with numbers (efficiency, VO2max, volume, long runs,
   recovery, strength).
2. **What worked and what didn't**, with evidence.
3. **Load and recovery:** ACWR, monotony, quality sessions per week, HRV, RHR, sleep.
4. **Injury and risk watch.**
5. **Fuel:** EA by day type, macros. Neutral wording; weight only as monthly or weekly fasted averages.
6. **Strength:** lifting days, sets, e1RM trends.
7. **Behaviour patterns:** strengths, habits not to reinforce, what in the system feeds each one.
8. **Research digest:** topic, finding, grade, how it applies to the athlete, source.
9. **Recommendations, ranked:** for each: the change, the data behind it, evidence grade, **impact (1-5)**,
   **sustainability (1-5: minutes a week, fits his routine, no daily input)**, the bad habit it could feed and how
   that is prevented, and whether it is a plan rule, a principle, or a build task (with an acceptance test).
   Start with the top 3; say what to drop if the athlete can only do one.
10. **Confidence and data gaps.**

## Prompts
**Gemini / Antigravity** (paste as is; replace `<YYYY-MM>`):
```text
Deep review for <YYYY-MM>. git pull --rebase origin main. Read CLAUDE.md, docs/DEEP_REVIEW.md, knowledge_base/PRINCIPLES.md
and knowledge_base/RESEARCH_LOG.md. If reviews/<YYYY-MM>-deep/packet/ exists, use it unchanged; otherwise run
python scripts/telemetry_review.py and commit the packet first. Using ONLY the packet plus the repo files docs/DEEP_REVIEW.md
lists, write reviews/<YYYY-MM>-deep/gemini.md with the template in docs/DEEP_REVIEW.md, including the behaviour lens and the
ranked, scored recommendations. Do not open claude.md (or any other model's review) until gemini.md is pushed. Search the
web only for what RESEARCH_LOG.md doesn't answer and log every new lookup there. Then read the other reviews and write
critique_by_gemini.md. Commit and push. No other changes.
```
**Claude:** the same prompt with `claude.md` / `critique_by_claude.md`.
