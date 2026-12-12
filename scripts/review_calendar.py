"""When is the block review due, and whose turn is it? (docs/REVIEW_PROTOCOL.md). Standard library only.

Reviews follow TRAINING months, not calendar months. Training weeks run Monday to Sunday (the week plans), and a
week belongs to the month that holds most of its days: the month of its Thursday. Example: Dec 1, 2026 is a
Tuesday, so the week Mon Nov 30 - Sun Dec 6 has its Thursday (Dec 3) in December. It is December's first week, and
November's training month is Mon Nov 2 - Sun Nov 29.

The review of a training month is due on its **review day**: the Monday that starts the next training month's first
week (November 2026 -> Mon Nov 30). Reviews whose next month is January, April, July or October are **quarterly**
(the three training months before), and replace that monthly review.

    python scripts/review_calendar.py [--date YYYY-MM-DD] [--json]

prints the review that is open on that date (period, review day, folder) and which steps are done:
packet -> antigravity.md + claude.md (independent) -> both critiques -> the athlete's decision.md.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import date, timedelta, datetime, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
QUARTER_START = (1, 4, 7, 10)            # a review whose next training month is one of these is quarterly
STEPS = [("packet", "packet/README.md", "the packet (built automatically, Block review workflow)"),
         ("antigravity", "antigravity.md", "Antigravity's analysis"),
         ("claude", "claude.md", "Claude's analysis"),
         ("critique_by_antigravity", "critique_by_antigravity.md", "Antigravity's critique of Claude's analysis"),
         ("critique_by_claude", "critique_by_claude.md", "Claude's critique of Antigravity's analysis"),
         ("decision", "decision.md", "the athlete's decision (the plan for the next block)")]


def today_pht() -> date:
    return datetime.now(timezone(timedelta(hours=8))).date()


def monday(d: date) -> date:
    return d - timedelta(days=d.weekday())


def training_month(d: date) -> tuple[int, int]:
    """(year, month) of the Thursday of d's training week."""
    thu = monday(d) + timedelta(days=3)
    return thu.year, thu.month


def shift(ym: tuple[int, int], n: int) -> tuple[int, int]:
    k = ym[0] * 12 + ym[1] - 1 + n
    return k // 12, k % 12 + 1


def month_window(ym: tuple[int, int]) -> tuple[date, date]:
    """First Monday and last Sunday of a training month."""
    first = date(ym[0], ym[1], 1)
    start = monday(first)
    if training_month(start) != ym:
        start += timedelta(days=7)
    nxt = shift(ym, 1)
    nstart = monday(date(nxt[0], nxt[1], 1))
    if training_month(nstart) != nxt:
        nstart += timedelta(days=7)
    return start, nstart - timedelta(days=1)


def review_for(d: date) -> dict:
    """The review open on date d: it covers the training month(s) before d's training month."""
    current = training_month(d)
    prev = shift(current, -1)
    quarterly = current[1] in QUARTER_START
    months = [shift(prev, -2), shift(prev, -1), prev] if quarterly else [prev]
    start, end = month_window(months[0])[0], month_window(months[-1])[1]
    rid = f"{prev[0]}-Q{(prev[1] - 1) // 3 + 1}" if quarterly else f"{prev[0]}-{prev[1]:02d}"
    return {"id": rid, "kind": "quarterly" if quarterly else "monthly",
            "months": [f"{y}-{m:02d}" for y, m in months], "start": start.isoformat(), "end": end.isoformat(),
            "review_day": (end + timedelta(days=1)).isoformat(), "folder": f"reviews/{rid}"}


def status(review: dict, root: str = ROOT) -> dict:
    folder = os.path.join(root, review["folder"])
    return {key: os.path.exists(os.path.join(folder, rel)) for key, rel, _ in STEPS}


def next_steps(review: dict, done: dict) -> list[str]:
    """Plain lines: whose turn it is."""
    f = review["folder"]
    if all(done.values()):
        return []
    if not done["packet"]:
        return [f"Packet not built yet: the Block review workflow builds {f}/packet/ automatically "
                f"(or run `python scripts/review_packet.py` through the Cloud agent)."]
    out = []
    if not done["antigravity"]:
        out.append(f"Antigravity: write {f}/antigravity.md from the packet (don't open claude.md first).")
    if not done["claude"]:
        out.append(f"Claude: write {f}/claude.md from the packet (scheduled task, Mon and Thu).")
    if done["antigravity"] and done["claude"]:
        if not done["critique_by_antigravity"]:
            out.append(f"Antigravity: read claude.md, write {f}/critique_by_antigravity.md.")
        if not done["critique_by_claude"]:
            out.append(f"Claude: read antigravity.md, write {f}/critique_by_claude.md.")
    if done["critique_by_antigravity"] and done["critique_by_claude"] and not done["decision"]:
        out.append(f"the athlete: your call. Write or dictate {f}/decision.md (the plan for the next block).")
    return out


def report_lines(d: date, root: str = ROOT) -> list[str]:
    """For the morning check: nothing once the review is complete."""
    r = review_for(d)
    done = status(r, root)
    steps = next_steps(r, done)
    if not steps:
        return []
    head = (f"{r['kind'].capitalize()} review {r['id']} (training weeks {r['start']} to {r['end']}), "
            f"due {r['review_day']}" + (" (today)" if r["review_day"] == d.isoformat() else "") + ":")
    return [head] + [f"  - {s}" for s in steps]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--date", help="YYYY-MM-DD (default: today, PHT)")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    d = date.fromisoformat(args.date) if args.date else today_pht()
    r = review_for(d)
    done = status(r)
    if args.json:
        print(json.dumps({**r, "done": done, "next": next_steps(r, done)}, indent=1))
        return 0
    print(f"{r['kind'].capitalize()} review {r['id']}: training weeks {r['start']} to {r['end']} "
          f"({', '.join(r['months'])}); review day {r['review_day']}; folder {r['folder']}/")
    for key, rel, label in STEPS:
        print(f"  [{'x' if done[key] else ' '}] {rel:<28} {label}")
    for s in next_steps(r, done) or ["Complete."]:
        print(f"NEXT: {s}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
