# FR165 "Celestial Quest" watch face: design

Date: 2026-12-10 · Status: **approved by the athlete, 2026-12-10** · Author: Claude (brainstorm with the athlete)

## 1. Intent: why this exists

The athlete looks at his watch mainly to answer one question: **what does today ask of me?** The answer drives three decisions:

1. **Can I head out freely?** Yes on a rest day or a light day.
2. **Do I need to plan around it?** Yes on long or hard days, or when there's run + lift.
3. **Do I need to charge first?** Yes when the battery won't cover the session.

The marathon coach (Antigravity plus the morning check) already decides every day's sessions and gate verdicts. A stock or store face can't see any of that. This face puts the coach's plan on the wrist. It's dressed in a fantasy-RPG look the athlete enjoys, and it rewards following the plan, not beating it.

## 2. Goals, non-goals, anti-goals

**Goals**
- The current session, day type, total time and coach verdict are readable in under a second.
- the athlete's original nine items are all on the face: time, heart rate, steps, calories, battery, date and day, last workout, upcoming workout, and weekly run km.
- Over and under plan are visible per day and for the week.
- It never shows stale coach data as if it were current.
- Build and install need no PC (headless, matching the athlete's preference).

**Non-goals**
- No workout control on the watch. The face only displays; Garmin's workout app still runs sessions.
- No editing the plan from the watch.
- No phone app.

**Anti-goals (a failure even if it "works")**
- Game mechanics that reward running more than planned (P41, "the plan is the ceiling").
- The face showing yesterday's plan or verdict as today's without saying so.
- Coach data or keys readable by anyone on the internet.
- Burn-in or noticeable battery cost from the face itself.

## 3. Verified constraints

| Constraint | Source / status |
|---|---|
| FR165: 390×390 round AMOLED, Connect IQ API 5.2 | Garmin compatible-devices table (verified) |
| Custom faces can't read sleep score (needs API 6.0.2), Garmin calendar workouts or training readiness | Garmin `Complications` API docs (verified) |
| Native data feeds exist for heart rate, steps, calories, battery, weekly run distance, recovery time and Body Battery | Same docs (verified) |
| On-watch activity history gives only start time, distance, duration and sport | Developer forum (verified) |
| Background jobs run at most every 5 min, for at most 30 s | Developer forum, Garmin staff-level answer (verified) |
| **iPhone:** the response's content type must match exactly; a text/plain reply fails with error -400 when JSON is requested | Forum reports plus an open Garmin ticket (verified as a reported behaviour) |
| GitHub raw file links serve `text/plain` even for `.json` | Tested 2026-12-10 (verified) |
| FR165 battery: 11 days smartwatch, 19 h GPS-only, 17 h all-systems, ~4 days with always-on | Garmin specs and DC Rainmaker (verified) |
| CI builds are possible with `connect-iq-sdk-manager-cli` (SDK and device download plus a Garmin login) | GitHub README (verified exists; **not yet tested** with SDK 8.x and fr165) |

## 4. Approaches considered (feed transport)

The face itself has one sensible route: a Connect IQ watch face in Monkey C. Face It and store face-builder apps can't show custom data. The choice was how the coach's plan gets to the watch.

| | How | Result |
|---|---|---|
| A · Public static file | Workflow publishes feed JSON to GitHub Pages | Works technically, but **fails privacy**: the plan, sleep score and verdicts would be public |
| B · Private repo plus read-only GitHub token on the watch | Face fetches from GitHub with a token | **Falsified as first described.** Raw links are `text/plain`, so it fails on iPhone. The API route needs base64 decoding plus a hand-written parser on the watch, which is a degenerating workaround |
| **C · Cloudflare Worker relay (chosen)** | Workflow pushes the feed to Cloudflare KV; a Worker serves it as `application/json` to requests carrying a per-face key | **Holds.** We control the content type, and no GitHub token sits on the phone or in Garmin settings |

Chosen: **C**. A Garmin-side failure (the phone app not relaying from iOS in the background) hits all three equally. The stale state in §6.6 covers it.

## 5. What the athlete decided (the look and behaviour)

- **Style:** fantasy-RPG UI inspired by the time-of-day dial, achievement and craft screens of a game the athlete enjoys. The look is borrowed, not the assets: all icons are original, with no game logos, characters or element emblems.
- **Layout:** the "celestial dial" (mockup in chat, final consolidated version):
  - **Rim:** a 24-hour dial with a gold daylight arc, a diamond needle at the current time of day, and sun, sunrise and sunset markers.
  - **Top:** date in a Cinzel-style serif, then **12-hour time** with a **rising sun for AM and a setting sun for PM**. Heart rate sits beside the time.
  - **Centre (layout "A"):** an item tile for the session that's showing, coloured by day type with a gold line icon and a cream name strip. To its right: session name, difficulty stars, duration and **coach verdict**. A second session gets a small chip underneath.
  - **Week row:** diamonds Mon–Sun, with a **small horned crest on the long-run day** (never the word "boss"), then the km counter.
  - **Pills:** battery (shown as stamina), sleep score, steps, calories.
  - **Bottom line:** last workout.
- **Day-type palette:** rest = blue/moon, easy = teal/feather, hard = coral/flame, long = amber/mountain, lift = violet/barbell. Stars: easy ★★, hard ★★★★, long ★★★★★.
- **Switching rule:** show today until all of today's sessions are done, then show **TOMORROW**. Backstop: flip at a cutoff of **9 pm** (a setting) even if not done. Rest days show REST, then follow the same cutoff.
- **Done tick:** the tile becomes a trophy when today is cleared.
- **Charge warning:** the battery pill turns amber with "charge" when the battery won't cover the session that's showing (rule in §6.5).
- **Coach verdict states:** ✓ Cleared (green), ⚠ Consult (amber), ↓ Downgraded (coral), ✕ Blocked (red), ? No update (grey, when the feed is stale).
- **Over or under plan:** the athlete wants to see both, per day and for the week (rule in §6.4).

## 6. The design

### 6.1 Components

```
marathon-agent (GitHub)                          Cloudflare                     Phone + FR165
┌─────────────────────────────┐   KV write   ┌──────────────────┐  HTTPS   ┌────────────────────────┐
│ scripts/watch_feed.py        │ ───────────► │ KV: feed.json     │ ◄─────── │ Face background job    │
│  (plan + ledger + morning    │  (API token  │ Worker: GET /feed │  X-Face- │  every 30 min          │
│   check → feed JSON)         │   KV-write   │  checks key,      │  Key     │  → Application.Storage │
│ .github/workflows/           │   only)      │  returns JSON     │          │ Face foreground: draw, │
│  watch_feed.yml              │              └──────────────────┘          │  on-watch done/km      │
│ watchface/ (Monkey C source) │ ── CI build → .iq → Connect IQ store beta ─►│  (install from phone)  │
└─────────────────────────────┘                                             └────────────────────────┘
```

### 6.2 Feed (`scripts/watch_feed.py`, written by the coach side)

A deterministic script that reads only repo files, with no Garmin login: `brain_current_week_plan.py`, `data/ledger/plan.csv`, `data/ledger/daily.csv`, `data/ledger/activities.csv` and the latest `reports/morning/*.md` (or the structured output of `ci_morning_check.py`). It emits one JSON object, kept under 2 KB:

```json
{
  "v": 1, "gen": "2026-12-10T07:18+08:00", "stale_after_h": 20,
  "sleep": 82,
  "week": {"start": "2026-12-07", "target_km": 42.0, "tol": 0.10,
    "days": [{"d":"Mon","type":"easy","plan_km":4.0,"km":4.02,"lift":true,"lift_done":true}, "..."]},
  "today":    {"date":"2026-12-10","type":"easy","stars":2,"sessions":[
      {"kind":"run","label":"Easy 6K Z2","min":30,"km":6.0,"verdict":"cleared"},
      {"kind":"lift","label":"Upper Push","min":40,"verdict":"cleared"}]},
  "tomorrow": {"date":"2026-12-11","type":"easy","stars":2,"sessions":[...]},
  "last": {"date":"2026-12-09","label":"Threshold","km":10.29,"pace":"4:24"}
}
```

- `type` and `stars` come from each day's `gates` (type + intensity): long_run → long; intervals, tempo, threshold or vo2max → hard; easy or recovery → easy; no gates → rest. Lift sessions keep `kind:"lift"`.
- `verdict` comes from the morning check's gate result for today. Future days carry `"provisional"`, shown as no verdict.
  - Source: `ci_morning_check.py` already gets each gate result as JSON (`sensor_pre_schedule_check.py --json`). It will also write a sidecar file, `reports/morning/<date>.json`, holding `{label, verdict}` per gate, so the feed needs no Garmin login.
  - Downgrades: when Antigravity downgrades a session, it sets `"verdict": "downgraded"` on that day's gate entry in `brain_current_week_plan.py`. That's one added line in the CLAUDE.md daily routine, step 3, and needs the athlete's OK as a rulebook edit.
  - If today's plan labels no longer match the sidecar, because the plan changed after 7 am without a downgrade marker, the verdict shows `? re-check`.
- `target_km` = the sum of the week's `run_km`, which is 42.0 for W25.
- Session `kind`: `run` for run gate types; `lift` for upper_body, legs_* and core; `other` for hiit and easy_cardio (boxing, cardio). Each keeps its own chip colour, with grey for `other`.
- `tomorrow` on a Sunday: if next week's plan isn't written yet, the feed sends `{"type":"pending"}` and the tile reads "Plan pending".
- All dates are PHT (`today_pht()`).
- `km` for past days uses the coach's numbers, so split runs are already merged.
- Unit tests in `tests/test_watch_feed.py`, using today's W25 data as a fixture.

### 6.3 Publishing (`.github/workflows/watch_feed.yml`)

- **Triggers:** `workflow_run` after "Morning check" completes; `push` to main touching `brain_current_week_plan.py` or `data/ledger/**` (catches Antigravity's downgrades and replans during the day); a manual button.
- **Step:** run `watch_feed.py`, then `PUT` to Cloudflare KV with a `CF_KV_TOKEN` secret scoped to **KV write on one namespace only**.
- No AI, no Garmin login. It only reports, consistent with the morning-check pattern.

### 6.4 Over/under and week counter (on the watch, deterministic)

- For each run day with `plan_km > 0`, the ratio r = km / plan_km:
  - **on plan** if |r − 1| ≤ tol (filled, day-type colour)
  - **over** if r > 1 + tol (filled, amber rim)
  - **under** if 0 < r < 1 − tol (half-filled)
  - **missed** if km = 0 on a past planned day (hollow with ✕)
  - Lift: done or not done only. Rest days stay neutral.
- The counter shows `sum(km) / target_km · Δ`, where Δ = actual − planned for days up to and including today. Example: `16.4/42 · +1.9`.
- **Today's** km and done state come from on-watch activity history (instant). Past days come from the feed.
- **Done detection (today):** a session counts as done when the watch has an activity that started today with the matching sport and lasted at least 50% of the planned minutes:
  - run → running (treadmill included)
  - lift → training/strength
  - other → any non-running activity

  Activities are matched in time order, one per session. A 0.7 km walk home doesn't count as a run.

### 6.5 Charge warning (deterministic, measured from the athlete's own watch, so no display-mode setting)

The face doesn't assume a display mode. It measures how fast this watch actually drains, so raise-to-wake, always-on and notifications are all accounted for automatically.

```
idle_rate (%/h), first source that's available:
  1. Garmin's own estimate: battery / (batteryInDays * 24)       (System.Stats.batteryInDays, API 3.3+; verify on fr165)
  2. measured: slope of the face's own battery samples over the last 24 h,
     excluding charging and activity windows (needs >= 12 h of samples)
  3. fallback: 100 / (4*24)   (always-on spec: the worst case, so it warns early rather than late)

gps_rate (%/h):
  measured: median of (battery drop / activity hours) across recent runs, from samples taken
  just before and after each run (needs >= 2 runs); fallback 100 / 17 (all-systems spec, worst case)

need = session_hours * gps_rate + hours_until_session * idle_rate + reserve(10%)
warn if battery < need
```

- `hours_until_session` = 0 for today's sessions, or hours until 7:00 for tomorrow's.
- Example with the fallbacks (the worst case): Saturday's 90-min long run seen on Friday at 9 pm gives 8.8 + 10 × 1.04 + 10, so it warns below about 29%. With measured rates it usually warns later.
- The face keeps up to 48 battery samples (`{time, %, charging}`) in `Application.Storage`, one per background run.

### 6.6 Freshness

`now − gen > stale_after_h`, or the last fetch failed for more than 2 h, shows **"? No update"** in grey in place of the verdict. The rest of the face still shows the last known plan, dimmed. Watch-native numbers (heart rate, steps, battery) are never stale.

### 6.7 Always-on (low-power) mode: my call

Time with the AM/PM sun, the week diamonds as outlines, and a single verdict glyph. Under 10% of pixels lit, shifted a pixel or two each minute against burn-in (check the SDK's AMOLED rules). No needle, no tile.

### 6.8 Settings (Connect IQ app)

Face key (for the Worker), cutoff hour (default 21), tolerance (default 10%), refresh minutes (default 30, min 5). There's no display-mode setting: drain is measured (§6.5). Always-on mode (§6.7) only appears if the watch is set to always-on. On raise-to-wake the watch never asks for it, so it costs nothing.

### 6.9 Build and install without a PC

- **CI:** `.github/workflows/watchface_build.yml` uses `connect-iq-sdk-manager-cli` to fetch the SDK and the fr165 device files, then runs `monkeyc` to produce a `.iq` uploaded as an artifact.
  - Secrets: Garmin developer login, and the signing key, generated once and kept forever because the store requires the same key for updates.
- **Install:** the athlete uploads the `.iq` as a **beta app** on the Connect IQ developer site from a phone or iPad browser, then installs it from the Connect IQ app.
- **Not yet verified:** CLI login in CI, beta upload from a mobile browser, and beta install flow. Milestone M0 tests these.

### 6.10 Repo layout (my call)

The face lives in `marathon-agent/watchface/`, so the feed schema and the face are versioned together and one CI covers both. Add one line to CLAUDE.md under "Other tools" so the coach knows the feed exists. It needs no rule changes.

## 7. Milestones

- **M0 · Spike (throwaway):** a CI-built bare face on the FR165 that calls a GitHub raw link and a test Worker through the iPhone and shows the response codes. It decides C over B for real and proves the no-PC pipeline.
- **M1 · Feed:** `watch_feed.py` plus tests, the workflow, the KV store and the Worker.
- **M2 · Static face:** the full layout with fake data in the simulator, which tests the look on a real 390 px screen.
- **M3 · Live face:** background fetch, on-watch done and km, the switching rule, over/under, charge warning and stale state.
- **M4 · Polish:** always-on mode, settings, battery check over a week (the face's own drain).

## 8. Left to the builder

The exact pixel layout at 390 px, fonts as bitmap resources, icon art, Monkey C structure, the Worker code (~30 lines) and the KV key naming.

## 9. Open questions for the athlete

1. **Garmin accounts:** the athlete's existing Garmin account is also his Connect IQ developer account (same login; he only accepts the developer agreement once). Two jobs need a login:
   - **Downloading the SDK in CI** needs a username and password stored as a GitHub secret. Recommended: a separate free Garmin account used only for this, so the main account's password never sits in GitHub.
   - **Uploading and installing the beta** stays on the athlete's main account, done by hand in a phone browser, with no password stored anywhere. Beta apps install only for the account that uploaded them (verify in M0).
2. **Stars for lift days:** should lift sessions get stars too (e.g. heavy legs ★★★), or stay unstarred?
3. ~~Display mode~~: resolved. Drain is measured on the watch (§6.5).

## 10. M0 result (2026-12-10)

Tested on the athlete's FR165 paired to his iPhone (Garmin Connect iOS), beta installed from the Connect IQ app via the store link, relay `https://<your-relay>.workers.dev`.

| Check | Observed on the watch |
|---|---|
| Feed route (JSON, with key) | `FEED: 200 feed` |
| Plain route (text/plain, requested as JSON) | `PLAIN: 200` |
| Freshness | `AGO: 1 min` (22:55 PHT) |
| Empty settings | `SET URL+KEY IN SETTINGS`, clipped at both edges on the 390 px round screen |
| Phone link off | not run |
| Away to a widget for 5+ min and back | not run |

**Decision (pre-registered rule, row 2):** both routes work. Keep C, the Worker relay: it keeps the GitHub token off the phone, and the feed key gates access. The no-PC pipeline is proven end to end: CI build, beta upload and install from a phone browser and the Connect IQ app, settings edited on the phone.

**What this corrects:** the falsify check predicted that iOS would reject a text/plain body requested as JSON (-400), which is what ruled out B. On this phone and app version it returned 200. B is not ruled out by transport; C stays on its other merits. Plan 2 still serves the feed as `application/json`, so nothing depends on the lenient behaviour.

**Notes for Plan 2/3:** after a `FACE_KEY` change the relay's smoke test can see the old key for a few seconds, so give it a short retry. The settings message must fit inside the round screen. The two unrun checks move to M3 (live face).
