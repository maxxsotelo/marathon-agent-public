"""
actuator_send_report_email.py — email a report from the repo to the athlete (Gmail)
==========================================================================
Sends one Markdown report (by default the newest morning check) as a styled HTML email with a
plain-text fallback. Nothing is hard-coded: the content is whatever the report file says.

CLAUDE.md: don't email the athlete unless he asks. This script only sends when it is run.

Usage:
    python actuator_send_report_email.py [--report PATH] [--to ADDRESS] [--subject TEXT] [--dry-run]

    --report   Markdown file to send (default: newest reports/morning/*.md)
    --to       recipient (default: REPORT_TO_EMAIL, else the sender GARMIN_EMAIL)
    --dry-run  print the subject and the plain text, send nothing

Needs GARMIN_EMAIL (the Gmail sender) and GMAIL_APP_PASSWORD in the environment or .env.
"""

from __future__ import annotations

import argparse
import html
import os
import re
import smtplib
import sys
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from pathlib import Path

REPO = Path(__file__).resolve().parent
SMTP_SERVER = "smtp.gmail.com"
SMTP_PORT = 587

STYLE = """
  body { font-family: 'Segoe UI', Arial, sans-serif; background: #0d0f14; color: #e8eaf0; margin: 0; }
  .wrap { max-width: 720px; margin: 0 auto; padding: 28px 32px; }
  h1 { font-size: 22px; color: #ffffff; border-bottom: 2px solid #00d4aa; padding-bottom: 10px; }
  h2 { font-size: 13px; letter-spacing: 2px; color: #00d4aa; text-transform: uppercase; margin-top: 26px; }
  h3 { font-size: 14px; color: #ffffff; }
  p, li { font-size: 14px; line-height: 1.6; color: #cdd5e0; }
  table { width: 100%; border-collapse: collapse; font-size: 12px; margin: 8px 0; }
  th { background: #141824; color: #8892a4; text-align: left; padding: 6px 8px; }
  td { padding: 6px 8px; border-bottom: 1px solid #1a2030; color: #cdd5e0; }
  code { background: #141824; padding: 1px 4px; border-radius: 3px; }
  .foot { font-size: 11px; color: #3d4a5c; margin-top: 28px; }
"""


def newest_morning_report(repo: Path = REPO) -> Path | None:
    reports = sorted((repo / "reports" / "morning").glob("*.md"))
    return reports[-1] if reports else None


def _inline(text: str) -> str:
    """Escape, then apply **bold**, *italic* and `code`."""
    out = html.escape(text, quote=False)
    out = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", out)
    out = re.sub(r"(?<![*\w])\*(?!\s)(.+?)(?<!\s)\*(?!\w)", r"<i>\1</i>", out)
    return re.sub(r"`(.+?)`", r"<code>\1</code>", out)


def markdown_to_html(md: str) -> str:
    """Small Markdown subset used by the repo's reports: headings, bullets, pipe tables, paragraphs."""
    out: list[str] = []
    in_list = in_table = False
    for raw in md.splitlines():
        line = raw.rstrip()
        stripped = line.strip()
        is_table = stripped.startswith("|") and stripped.endswith("|")
        is_bullet = bool(re.match(r"^\s*[-*] ", line))
        if in_list and not is_bullet:
            out.append("</ul>")
            in_list = False
        if in_table and not is_table:
            out.append("</table>")
            in_table = False
        if is_table:
            cells = [c.strip() for c in stripped.strip("|").split("|")]
            if all(re.fullmatch(r":?-{2,}:?", c) for c in cells if c):
                continue   # the |---| separator row
            tag = "th" if not in_table else "td"
            if not in_table:
                out.append("<table>")
                in_table = True
            out.append("<tr>" + "".join(f"<{tag}>{_inline(c)}</{tag}>" for c in cells) + "</tr>")
        elif is_bullet:
            if not in_list:
                out.append("<ul>")
                in_list = True
            item = re.sub(r"^\s*[-*] ", "", line)   # outside the f-string: Python < 3.12 safe
            out.append(f"<li>{_inline(item)}</li>")
        elif m := re.match(r"^(#{1,3})\s+(.*)", line):
            level = len(m.group(1))
            out.append(f"<h{level}>{_inline(m.group(2))}</h{level}>")
        elif stripped:
            out.append(f"<p>{_inline(stripped)}</p>")
    if in_list:
        out.append("</ul>")
    if in_table:
        out.append("</table>")
    return "\n".join(out)


def subject_for(md: str, path: Path) -> str:
    first = next((l.lstrip("# ").strip() for l in md.splitlines() if l.startswith("#")), "")
    return f"Antigravity | {first or path.stem}"


def build_message(md: str, path: Path, sender: str, to: str, subject: str | None = None) -> MIMEMultipart:
    msg = MIMEMultipart("alternative")
    msg["Subject"] = subject or subject_for(md, path)
    msg["From"] = f"Antigravity Agent <{sender}>"
    msg["To"] = to
    body = (f"<!DOCTYPE html><html><head><meta charset='UTF-8'><style>{STYLE}</style></head><body>"
            f"<div class='wrap'>{markdown_to_html(md)}"
            f"<p class='foot'>Sent from {html.escape(str(path.relative_to(REPO)) if path.is_relative_to(REPO) else path.name)}"
            f" in the marathon-agent repo.</p></div></body></html>")
    msg.attach(MIMEText(md, "plain", "utf-8"))
    msg.attach(MIMEText(body, "html", "utf-8"))
    return msg


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Email a Markdown report from the repo (Gmail).")
    ap.add_argument("--report", help="Markdown file to send (default: newest reports/morning/*.md)")
    ap.add_argument("--to", help="recipient (default: REPORT_TO_EMAIL, else GARMIN_EMAIL)")
    ap.add_argument("--subject", help="subject line (default: the report's first heading)")
    ap.add_argument("--dry-run", action="store_true", help="print instead of sending")
    args = ap.parse_args(argv)

    try:
        from dotenv import load_dotenv
        load_dotenv(REPO / ".env")
    except ImportError:
        pass

    path = Path(args.report) if args.report else newest_morning_report()
    if path is None:
        print("[ERROR] No report given and no reports/morning/*.md found.")
        return 1
    if not path.is_absolute():
        path = (Path.cwd() / path) if (Path.cwd() / path).exists() else REPO / path
    if not path.exists():
        print(f"[ERROR] Report not found: {path}")
        return 1
    md = path.read_text(encoding="utf-8")

    sender = os.getenv("GARMIN_EMAIL", "")
    to = args.to or os.getenv("REPORT_TO_EMAIL") or sender
    if args.dry_run:
        print(f"Subject: {args.subject or subject_for(md, path)}\nTo: {to or '(not set)'}\n\n{md}")
        return 0
    app_pass = os.getenv("GMAIL_APP_PASSWORD", "")
    if not (sender and app_pass and to):
        print("[ERROR] Set GARMIN_EMAIL and GMAIL_APP_PASSWORD (and --to or REPORT_TO_EMAIL) to send.")
        return 1
    msg = build_message(md, path, sender, to, args.subject)
    try:
        with smtplib.SMTP(SMTP_SERVER, SMTP_PORT, timeout=30) as server:
            server.ehlo()
            server.starttls()
            server.login(sender, app_pass)
            server.sendmail(sender, [to], msg.as_string())
    except (smtplib.SMTPException, OSError) as e:
        print(f"[ERROR] Email not sent: {e}")
        return 1
    print(f"[OK] Sent {path.name} to {to}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
