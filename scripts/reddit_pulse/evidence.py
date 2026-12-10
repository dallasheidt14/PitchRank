"""Run one read-only Reddit Pulse evidence query through the narrow `reddit_pulse` database login.

Usage:
    python -m scripts.reddit_pulse.evidence --sql-file <tmp>/q.sql    # the query in a UTF-8 file
    python -m scripts.reddit_pulse.evidence --sql "<query>"           # or on the command line
    python -m scripts.reddit_pulse.evidence < query.sql               # or on stdin

`--sql-file` exists so Reddit-derived text (a team or club name) never passes through a shell.
It prints the rows as JSON. Exit 2: the query or its file was refused or failed; a failure prints
only the error's type, since a connection error can quote the URL's password. Exit 3: the query
returned more than --limit rows; the first --limit are printed.
"""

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


def query(sql, limit=DEFAULT_LIMIT):
    """Up to `limit` rows, and whether the query returned more than that."""
    text = _check_select(sql)
    conn = connect(read_only=True)
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(text)
            rows = [dict(row) for row in cur.fetchmany(limit + 1)]
    finally:
        conn.rollback()
        conn.close()
    return rows[:limit], len(rows) > limit


def main(argv=None):
    parser = argparse.ArgumentParser(description="Run one read-only evidence query")
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--sql", help="A single SELECT statement; read from stdin when neither is given")
    source.add_argument("--sql-file", help="A UTF-8 file holding a single SELECT statement")
    parser.add_argument("--limit", type=int, default=DEFAULT_LIMIT)
    args = parser.parse_args(argv)
    if args.sql_file is not None:
        try:
            sql = Path(args.sql_file).read_text(encoding="utf-8")
        except (OSError, ValueError) as exc:
            print(f"{Path(args.sql_file).name} is unreadable: {type(exc).__name__}", file=sys.stderr)
            raise SystemExit(2)
    else:
        sql = args.sql if args.sql is not None else sys.stdin.read()
    load_dotenv(REPO_ROOT / ".env")
    if not os.environ.get(URL_ENV):
        print(f"{URL_ENV} is not set", file=sys.stderr)
        raise SystemExit(2)
    try:
        rows, truncated = query(sql, limit=args.limit)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        raise SystemExit(2)
    except (psycopg2.Error, RuntimeError) as exc:
        print(f"query failed: {type(exc).__name__}", file=sys.stderr)
        raise SystemExit(2)
    print(json.dumps(rows, default=str))
    if truncated:
        print(f"truncated at {args.limit} rows: aggregate in SQL instead", file=sys.stderr)
        raise SystemExit(3)


if __name__ == "__main__":
    main()
