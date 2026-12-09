import argparse
import json
import os
import re
import sys
from pathlib import Path

import psycopg2
from dotenv import load_dotenv
from psycopg2.extras import RealDictCursor

REPO_ROOT = Path(__file__).resolve().parents[2]
URL_ENV = "REDDIT_PULSE_DATABASE_URL"
STATEMENT_TIMEOUT = "30s"
DEFAULT_LIMIT = 500
WRITE_WORDS = re.compile(
    r"\b(insert|update|delete|merge|drop|alter|create|truncate|grant|revoke|copy|call|do)\b",
    re.IGNORECASE,
)


def connect(read_only=True):
    url = os.environ.get(URL_ENV)
    if not url:
        raise RuntimeError(f"{URL_ENV} is not set")
    conn = psycopg2.connect(url)
    conn.set_session(readonly=read_only, autocommit=False)
    with conn.cursor() as cur:
        cur.execute(f"SET statement_timeout = '{STATEMENT_TIMEOUT}'")
        if read_only:
            cur.execute("SET default_transaction_read_only = on")
    return conn


def _check_select(sql):
    text = sql.strip()
    if text.endswith(";"):
        text = text[:-1].rstrip()
    if not text or ";" in text:
        raise ValueError("evidence query must be a single statement")
    if not re.match(r"(?is)(select|with)\b", text):
        raise ValueError("evidence query must start with SELECT or WITH")
    if WRITE_WORDS.search(text):
        raise ValueError("evidence query must not contain a write keyword")
    return text


def query(sql, params=None, limit=DEFAULT_LIMIT):
    text = _check_select(sql)
    conn = connect(read_only=True)
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(text, params)
            return [dict(row) for row in cur.fetchmany(limit)]
    finally:
        conn.rollback()
        conn.close()


def main(argv=None):
    parser = argparse.ArgumentParser(description="Run one read-only evidence query")
    parser.add_argument("--sql", required=True, help="A single SELECT statement")
    parser.add_argument("--limit", type=int, default=DEFAULT_LIMIT)
    args = parser.parse_args(argv)
    load_dotenv(REPO_ROOT / ".env")
    if not os.environ.get(URL_ENV):
        print(f"{URL_ENV} is not set", file=sys.stderr)
        raise SystemExit(2)
    try:
        rows = query(args.sql, limit=args.limit)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        raise SystemExit(2)
    print(json.dumps(rows, default=str))


if __name__ == "__main__":
    main()
