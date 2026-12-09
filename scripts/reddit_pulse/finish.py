import argparse
import json
import os
import sys
from pathlib import Path

from dotenv import load_dotenv
from psycopg2.extras import Json

from scripts.check_scheduled_jobs import DEFAULT_ALERT_EMAIL
from scripts.reddit_pulse.evidence import connect
from scripts.reddit_pulse.monid import Monid, MonidError
from src.utils.resend_email import send_email

REPO_ROOT = Path(__file__).resolve().parents[2]
MAX_LABEL_CHARS = 80
FORBIDDEN_IN_LABEL = ("u/", "reddit.com")
INSERT_SQL = (
    "INSERT INTO public.reddit_pulse_weeks "
    "(week, status, total_calls, failed_calls, spend_usd, monid_balance_usd, topics) "
    "VALUES (%s, %s, %s, %s, %s, %s, %s)"
)


def check_topics(topics):
    for topic in topics:
        label = str(topic.get("label", ""))
        lowered = label.lower()
        if len(label) > MAX_LABEL_CHARS or any(word in lowered for word in FORBIDDEN_IN_LABEL):
            raise ValueError("topic label is too long or carries a username or link")


def banner_html(failed, total):
    return (
        '<p style="background:#fdecea;border:1px solid #f5c6cb;padding:8px;font-weight:bold">'
        f"Collection incomplete: {failed} of {total} calls failed</p>"
    )


def build_row(collection, readout, balance):
    failed = collection["failed_calls"]
    total = collection["total_calls"]
    return {
        "week": readout["week"],
        "status": "complete" if failed == 0 else "incomplete",
        "total_calls": total,
        "failed_calls": failed,
        "spend_usd": collection.get("spend_usd"),
        "monid_balance_usd": balance,
        "topics": readout["topics"],
    }


def _balance():
    key = os.environ.get("MONID_API_KEY")
    if not key:
        return None
    try:
        return Monid(key).balance_usd()
    except MonidError:
        return None


def insert_row(row):
    conn = connect(read_only=False)
    try:
        with conn.cursor() as cur:
            cur.execute(
                INSERT_SQL,
                (
                    row["week"],
                    row["status"],
                    row["total_calls"],
                    row["failed_calls"],
                    row["spend_usd"],
                    row["monid_balance_usd"],
                    Json(row["topics"]),
                ),
            )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def main(argv=None):
    parser = argparse.ArgumentParser(description="Record the week and email the Reddit Pulse readout")
    parser.add_argument("--collection", required=True)
    parser.add_argument("--readout", required=True)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    load_dotenv(REPO_ROOT / ".env")
    collection = json.loads(Path(args.collection).read_text(encoding="utf-8"))
    readout = json.loads(Path(args.readout).read_text(encoding="utf-8"))
    try:
        check_topics(readout["topics"])
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        raise SystemExit(1)
    row = build_row(collection, readout, _balance())
    body = readout["html"]
    if row["status"] == "incomplete":
        body = banner_html(row["failed_calls"], row["total_calls"]) + body
    subject = readout["subject"]
    if args.dry_run:
        print(f"would write row: {json.dumps(row, default=str)}")
        print(f"would send subject: {subject}")
        return
    try:
        insert_row(row)
    except Exception as exc:
        print(f"history row not written: {type(exc).__name__}", file=sys.stderr)
        raise SystemExit(1)
    print(
        f"row written: {row['week']} {row['status']}, {len(row['topics'])} topics, "
        f"{row['failed_calls']} of {row['total_calls']} calls failed"
    )
    if not send_email(os.environ.get("ALERT_EMAIL", DEFAULT_ALERT_EMAIL), subject, body):
        print("email not sent", file=sys.stderr)
        raise SystemExit(1)
    print("email sent")


if __name__ == "__main__":
    main()
