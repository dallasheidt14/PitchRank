"""Email the week's Reddit Pulse readout, then record the week's history row.

Usage:
    python -m scripts.reddit_pulse.finish --collection <tmp>/collection.json --readout <tmp>/readout.json
        [--details <tmp>/details.json] [--dry-run]

The email goes first, so a history row means the owner was sent that week's readout, and a week
with no row is what the daily job check reports as missed. Everything is validated before the
email goes, including, last of all, that the readout's week is still the current Arizona week. The
email is sent with an idempotency key for the week, so a re-run after an unconfirmed send cannot
send it twice within Resend's 24 hours. The lines it prints are what the skill's outcome table reads.
"""

import argparse
import json
import os
import re
import string
import sys
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

from dotenv import load_dotenv
from psycopg2.extras import Json

from scripts.reddit_pulse.evidence import connect
from scripts.reddit_pulse.monid import Monid, MonidError
from src.utils.resend_email import (
    ACCEPTED,
    ALREADY_SENT,
    DEFAULT_ALERT_EMAIL,
    FROM_EMAIL,
    REFUSED,
    UNCONFIRMED,
    send_email_outcome,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
ARIZONA = timezone(timedelta(hours=-7))
MAX_LABEL_CHARS = 80
# The table refuses topics past 16384 bytes of jsonb text; this leaves a margin under that.
MAX_TOPICS_BYTES = 12000
MAX_SCORE = 1_000_000
# What the table's int column holds; its numeric(8,5) and numeric(8,4) columns round to their scale
# first, so from these values on they round up to 1000 or 10000 and overflow.
MAX_CALLS = 2**31 - 1
SPEND_OVERFLOWS_AT = 999.999995
BALANCE_OVERFLOWS_AT = 9999.99995
FORBIDDEN_IN_LABEL = ("u/", "reddit.com", "redd.it", "/comments/", "http", "www.")
# The table's trigger lowers ASCII letters only and reads word characters as ASCII, so these do too.
ASCII_LOWER = str.maketrans(string.ascii_uppercase, string.ascii_lowercase)
SUBREDDIT_IN_LABEL = re.compile(r"\br/[a-z0-9_]", re.ASCII)
CONTROL_IN_LABEL = re.compile(r"[\x00-\x1f\x7f-\x9f]")
NOT_SENT = {
    REFUSED: "email not sent: Resend refused it; nothing recorded, safe to re-run finish",
    UNCONFIRMED: (
        "email not confirmed: Resend did not answer or is still sending; nothing recorded, "
        "safe to re-run finish within 24 hours"
    ),
    ALREADY_SENT: (
        "an email for this week was already sent under this key; nothing recorded: stop, do not re-run finish"
    ),
}
INSERT_SQL = (
    "INSERT INTO public.reddit_pulse_weeks "
    "(week, status, total_calls, failed_calls, spend_usd, monid_balance_usd, topics) "
    "VALUES (%(week)s, %(status)s, %(total_calls)s, %(failed_calls)s, %(spend_usd)s, "
    "%(monid_balance_usd)s, %(topics)s)"
)


WEEK_PATTERN = re.compile(r"^[0-9]{4}-W(0[1-9]|[1-4][0-9]|5[0-3])$")
TOPIC_KEYS = {"label", "threads", "comments", "score"}


def _count(value):
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _now():
    return datetime.now(timezone.utc)


def current_week(now):
    """The ISO week in Arizona time (UTC-7 all year), the rule the table's trigger applies."""
    year, week, _ = now.astimezone(ARIZONA).isocalendar()
    return f"{year}-W{week:02d}"


def check_week(week):
    if not isinstance(week, str) or not WEEK_PATTERN.fullmatch(week):
        raise ValueError("week must look like 2026-W50")


def check_current_week(week, now):
    current = current_week(now)
    if week != current:
        raise ValueError(
            f"week {week} is not the current Arizona week {current}: the week rolled over during the run, "
            f"so it cannot be recorded; redo the run for {current}"
        )


def check_text(value, name):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be a non-empty string")


def jsonb_size(topics):
    """Bytes of the jsonb text the table measures. jsonb prints every number positionally, so a score
    JSON writes as 5e-324 takes 326 bytes there."""
    size = len(json.dumps(topics, ensure_ascii=False).encode())
    for topic in topics:
        written = json.dumps(topic["score"])
        size += len(format(Decimal(written), "f")) - len(written)
    return size


def check_topics(topics):
    if not isinstance(topics, list):
        raise ValueError("topics must be a list")
    clean = []
    for topic in topics:
        if not isinstance(topic, dict) or set(topic) != TOPIC_KEYS:
            raise ValueError("each topic must have exactly label, threads, comments and score")
        label = topic["label"]
        if not isinstance(label, str) or not label.strip():
            raise ValueError("topic label must be a non-empty string")
        if CONTROL_IN_LABEL.search(label):
            raise ValueError("topic label must not hold control characters")
        lowered = label.translate(ASCII_LOWER)
        if (
            len(label) > MAX_LABEL_CHARS
            or any(word in lowered for word in FORBIDDEN_IN_LABEL)
            or SUBREDDIT_IN_LABEL.search(lowered)
        ):
            raise ValueError("topic label is too long or carries a username or link")
        score = topic["score"]
        if not _count(topic["threads"]) or not _count(topic["comments"]):
            raise ValueError("topic threads and comments must be whole numbers, 0 or more")
        if not _number(score) or not abs(score) <= MAX_SCORE:
            raise ValueError("topic score must be a number from -1000000 to 1000000")
        clean.append(
            {"label": label, "threads": topic["threads"], "comments": topic["comments"], "score": score}
        )
    size = jsonb_size(clean)
    if size >= MAX_TOPICS_BYTES:
        raise ValueError(
            f"topics must stay under {MAX_TOPICS_BYTES} bytes of JSON (these are {size}): merge or drop minor themes"
        )
    return clean


def check_counts(part):
    """Counts and spend the table can hold."""
    if not isinstance(part, dict):
        raise ValueError("counts must be a JSON object")
    total, failed, spend = part.get("total_calls"), part.get("failed_calls"), part.get("spend_usd")
    if (
        not _count(total)
        or not _count(failed)
        or failed > total
        or total > MAX_CALLS
        or not _number(spend)
        or not 0 <= spend < SPEND_OVERFLOWS_AT
    ):
        raise ValueError("call counts and spend must be 0 or more and fit the table, with failed calls at most calls")


def banner_html(failed, total):
    return (
        '<p style="background:#fdecea;border:1px solid #f5c6cb;padding:8px;font-weight:bold">'
        f"Collection incomplete: {failed} of {total} calls failed</p>"
    )


def collection_html(row):
    return (
        f"<p>Calls: {row['total_calls']} planned, {row['failed_calls']} failed or skipped. "
        f"Spend this week: ${row['spend_usd']:.4f}.</p>"
    )


def build_row(collection, readout, balance, details=None):
    parts = [collection] if details is None else [collection, details]
    failed = sum(part["failed_calls"] for part in parts)
    total = sum(part["total_calls"] for part in parts)
    return {
        "week": readout["week"],
        "status": "complete" if failed == 0 else "incomplete",
        "total_calls": total,
        "failed_calls": failed,
        # The column keeps five places; rounding here first means the value checked is the one stored.
        "spend_usd": round(sum(part["spend_usd"] for part in parts), 5),
        "monid_balance_usd": balance,
        "topics": readout["topics"],
    }


def _balance():
    key = os.environ.get("MONID_API_KEY")
    if not key:
        return None
    try:
        balance = Monid(key).balance_usd()
    except MonidError:
        return None
    return balance if 0 <= balance < BALANCE_OVERFLOWS_AT else None


def insert_row(row):
    conn = connect(read_only=False)
    try:
        with conn.cursor() as cur:
            cur.execute(INSERT_SQL, {**row, "topics": Json(row["topics"])})
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _read(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        print(f"{Path(path).name} is unreadable: {type(exc).__name__}", file=sys.stderr)
        raise SystemExit(1)


def _refuse(message):
    print(message, file=sys.stderr)
    raise SystemExit(1)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Email the Reddit Pulse readout and record the week")
    parser.add_argument("--collection", required=True)
    parser.add_argument("--readout", required=True)
    parser.add_argument("--details", help="details.json from scripts.reddit_pulse.details, when it ran")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    load_dotenv(REPO_ROOT / ".env")
    collection = _read(args.collection)
    details = _read(args.details) if args.details else None
    readout = _read(args.readout)
    try:
        if not isinstance(readout, dict):
            raise ValueError("readout must be a JSON object")
        check_week(readout.get("week"))
        readout["topics"] = check_topics(readout.get("topics"))
        check_text(readout.get("subject"), "subject")
        check_text(readout.get("html"), "html")
    except ValueError as exc:
        _refuse(str(exc))
    counted = [(args.collection, collection)] + ([(args.details, details)] if args.details else [])
    for path, part in counted:
        try:
            check_counts(part)
        except ValueError:
            _refuse(f"{Path(path).name} counts are malformed")
    row = build_row(collection, readout, _balance(), details if args.details else None)
    try:
        check_counts(row)
    except ValueError:
        _refuse(" and ".join(Path(path).name for path, _ in counted) + " counts together are too large for the table")
    try:
        check_current_week(row["week"], _now())
    except ValueError as exc:
        _refuse(str(exc))
    body = readout["html"] + collection_html(row)
    if row["status"] == "incomplete":
        body = banner_html(row["failed_calls"], row["total_calls"]) + body
    subject = readout["subject"]
    if args.dry_run:
        print(f"would send subject: {subject}")
        print(f"would write row: {json.dumps(row, default=str)}")
        return
    to = os.environ.get("ALERT_EMAIL", DEFAULT_ALERT_EMAIL)
    outcome = send_email_outcome(
        to,
        subject,
        body,
        from_email=os.environ.get("REDDIT_PULSE_FROM_EMAIL") or FROM_EMAIL,
        idempotency_key=f"reddit-pulse/{row['week']}",
    )
    if outcome != ACCEPTED:
        _refuse(NOT_SENT[outcome])
    print("email sent")
    try:
        insert_row(row)
    except Exception as exc:
        print(f"email sent but history row not written: {type(exc).__name__}", file=sys.stderr)
        raise SystemExit(1)
    print(
        f"row written: {row['week']} {row['status']}, {len(row['topics'])} topics, "
        f"{row['failed_calls']} of {row['total_calls']} calls failed"
    )


if __name__ == "__main__":
    main()
