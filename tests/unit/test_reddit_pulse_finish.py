import json
import re
from datetime import datetime, timezone
from pathlib import Path

import psycopg2
import pytest

from scripts.reddit_pulse import collect, finish
from scripts.reddit_pulse.monid import Monid
from src.utils import resend_email
from tests.unit.test_reddit_pulse_collect import FakeSession, client_for, completed, listing_post, search_row

MIGRATION = Path(__file__).resolve().parents[2] / "supabase/migrations/20261210120000_reddit_pulse_weeks.sql"
# Wednesday 2026-12-09, noon in Arizona: inside 2026-W50.
NOW = datetime(2026, 12, 9, 19, 0, tzinfo=timezone.utc)

# What the table accepts from the reddit_pulse login: its granted INSERT columns, and which are NOT NULL.
GRANTED = {"week", "status", "total_calls", "failed_calls", "spend_usd", "monid_balance_usd", "topics"}
NOT_NULL = {"week", "status", "total_calls", "failed_calls", "spend_usd", "topics"}
INSERT = re.compile(r"(?s)INSERT INTO public\.reddit_pulse_weeks \(([^)]*)\) VALUES \((.*)\)")
REAL_BALANCE = finish._balance


class FakeCursor:
    """Stores the row the way Postgres would read INSERT_SQL: each column takes the value its
    placeholder names, so swapped placeholders store swapped values."""

    def __init__(self, conn):
        self.conn = conn

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, sql, params):
        match = INSERT.fullmatch(sql)
        assert match, f"unexpected SQL: {sql}"
        if not isinstance(params, dict):
            raise TypeError("named placeholders need a mapping")
        columns = [c.strip() for c in match.group(1).split(",")]
        names = re.findall(r"%\((\w+)\)s", match.group(2))
        assert len(names) == len(columns), "every column needs exactly one placeholder"
        unknown = set(columns) - GRANTED
        if unknown:
            raise psycopg2.errors.InsufficientPrivilege(f"permission denied for columns {unknown}")
        row = {column: params[name] for column, name in zip(columns, names)}
        nulls = {column for column, value in row.items() if value is None} & NOT_NULL
        if nulls:
            raise psycopg2.errors.NotNullViolation(f"null value in {nulls}")
        if self.conn.duplicate:
            raise psycopg2.errors.UniqueViolation("duplicate key value violates unique constraint")
        self.conn.events.append("execute")
        self.conn.rows.append({**row, "topics": row["topics"].adapted})


class FakeConn:
    def __init__(self, events):
        self.events = events
        self.rows = []
        self.commits = 0
        self.rollbacks = 0
        self.closed = False
        self.duplicate = False

    def cursor(self, *a, **k):
        return FakeCursor(self)

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1

    def close(self):
        self.closed = True


DEFAULT_TOPICS = [{"label": "Parents asking about ranks", "threads": 3, "comments": 20, "score": 55}]


@pytest.fixture
def env(tmp_path, monkeypatch):
    events = []
    conn = FakeConn(events)
    sent = []
    modes = []

    def connect(read_only=True):
        events.append("connect")
        modes.append(read_only)
        return conn

    def send_email_outcome(to, subject, html, *, from_email, idempotency_key):
        events.append("send")
        sent.append({"to": to, "subject": subject, "html": html, "from": from_email, "key": idempotency_key})
        return env.outcome

    def balance():
        events.append("balance")
        return 4.5

    def now():
        events.append("clock")
        return env.now

    monkeypatch.setattr(finish, "connect", connect)
    monkeypatch.setattr(finish, "send_email_outcome", send_email_outcome)
    monkeypatch.setattr(finish, "load_dotenv", lambda *a, **k: None)
    monkeypatch.setattr(finish, "_balance", balance)
    monkeypatch.setattr(finish, "_now", now)
    monkeypatch.delenv("ALERT_EMAIL", raising=False)
    monkeypatch.delenv("REDDIT_PULSE_FROM_EMAIL", raising=False)

    def env(failed=0, topics=None, extra=(), readout_extra=None, collection=None, details=None, raw=None):
        coll = tmp_path / "collection.json"
        body = {"posts": [], "total_calls": 10, "failed_calls": failed, "failures": [], "spend_usd": 0.12}
        coll.write_text(json.dumps(collection if collection is not None else body))
        readout = {
            "week": "2026-W50",
            "subject": "Reddit Pulse 2026-W50",
            "html": "<p>body</p>",
            "topics": topics if topics is not None else DEFAULT_TOPICS,
        }
        readout.update(readout_extra or {})
        out = tmp_path / "readout.json"
        out.write_text(json.dumps(readout))
        argv = ["--collection", str(coll), "--readout", str(out), *extra]
        if details is not None:
            path = tmp_path / "details.json"
            path.write_text(json.dumps(details))
            argv += ["--details", str(path)]
        for name, text in (raw or {}).items():
            if text is None:
                (tmp_path / name).unlink()
            elif isinstance(text, bytes):
                (tmp_path / name).write_bytes(text)
            else:
                (tmp_path / name).write_text(text, encoding="utf-8")
        finish.main(argv)

    env.outcome = resend_email.ACCEPTED
    env.now = NOW
    env.conn, env.sent, env.modes, env.events = conn, sent, modes, events
    return env


def test_incomplete_week_gets_banner_first_and_status(env):
    env(failed=3)
    assert env.sent[0]["html"] == (
        '<p style="background:#fdecea;border:1px solid #f5c6cb;padding:8px;font-weight:bold">'
        "Collection incomplete: 3 of 10 calls failed</p>"
        "<p>body</p>"
        "<p>Calls: 10 planned, 3 failed or skipped. Spend this week: $0.1200.</p>"
    )
    assert env.conn.rows[0]["status"] == "incomplete"
    assert env.conn.commits == 1 and env.conn.closed


def test_complete_week_is_emailed_then_recorded(env, capsys):
    env()
    assert env.events == ["balance", "clock", "send", "connect", "execute"]
    assert env.sent == [
        {
            "to": "pitchrankio@gmail.com",
            "subject": "Reddit Pulse 2026-W50",
            "html": "<p>body</p><p>Calls: 10 planned, 0 failed or skipped. Spend this week: $0.1200.</p>",
            "from": "PitchRank <newsletter@mail.pitchrank.io>",
            "key": "reddit-pulse/2026-W50",
        }
    ]
    assert env.conn.rows == [
        {
            "week": "2026-W50",
            "status": "complete",
            "total_calls": 10,
            "failed_calls": 0,
            "spend_usd": 0.12,
            "monid_balance_usd": 4.5,
            "topics": DEFAULT_TOPICS,
        }
    ]
    assert env.modes == [False]
    assert capsys.readouterr().out == "email sent\nrow written: 2026-W50 complete, 1 topics, 0 of 10 calls failed\n"


def test_the_reddit_pulse_sender_address_comes_from_its_own_setting(env, monkeypatch):
    monkeypatch.setenv("REDDIT_PULSE_FROM_EMAIL", "Reddit Pulse <pulse@mail.pitchrank.io>")
    env()
    assert env.sent[0]["from"] == "Reddit Pulse <pulse@mail.pitchrank.io>"


def test_a_blank_sender_setting_falls_back_to_the_newsletter_address(env, monkeypatch):
    monkeypatch.setenv("REDDIT_PULSE_FROM_EMAIL", "")
    env()
    assert env.sent[0]["from"] == "PitchRank <newsletter@mail.pitchrank.io>"


def test_dry_run_writes_nothing_and_sends_nothing(env, capsys):
    env(failed=1, extra=["--dry-run"])
    assert env.conn.rows == [] and env.conn.commits == 0
    assert env.sent == []
    assert env.modes == []
    out = capsys.readouterr().out
    assert "Reddit Pulse 2026-W50" in out and "incomplete" in out


@pytest.mark.parametrize(
    "outcome, message",
    [
        (resend_email.REFUSED, "email not sent: Resend refused it; nothing recorded, safe to re-run finish"),
        (
            resend_email.UNCONFIRMED,
            "email not confirmed: Resend did not answer or is still sending; nothing recorded, "
            "safe to re-run finish within 24 hours",
        ),
        (
            resend_email.ALREADY_SENT,
            "an email for this week was already sent under this key; nothing recorded: stop, do not re-run finish",
        ),
    ],
)
def test_an_email_resend_did_not_take_records_nothing_and_says_which_case(env, capsys, outcome, message):
    env.outcome = outcome
    with pytest.raises(SystemExit) as exc:
        env()
    assert exc.value.code == 1
    assert env.events == ["balance", "clock", "send"]
    assert env.conn.rows == [] and env.modes == []
    assert capsys.readouterr().err == message + "\n"


def test_a_week_already_recorded_is_reported_after_the_email(env, capsys):
    env.conn.duplicate = True
    with pytest.raises(SystemExit) as exc:
        env()
    assert exc.value.code == 1
    assert len(env.sent) == 1
    assert env.conn.rollbacks == 1 and env.conn.commits == 0
    out = capsys.readouterr()
    assert out.out == "email sent\n"
    assert out.err == "email sent but history row not written: UniqueViolation\n"


def test_a_database_that_cannot_be_reached_is_reported_by_type_after_the_email(env, monkeypatch, capsys):
    def unreachable(read_only=True):
        raise psycopg2.OperationalError("connection failed: password=secret")

    monkeypatch.setattr(finish, "connect", unreachable)
    with pytest.raises(SystemExit) as exc:
        env()
    assert exc.value.code == 1
    err = capsys.readouterr().err
    assert err == "email sent but history row not written: OperationalError\n"


@pytest.mark.parametrize(
    "label",
    [
        "Asked by u/someone about ranks",
        "see reddit.com/r/x",
        "see redd.it/abc123",
        "the thread at /comments/abc123",
        "http link to a thread",
        "HTTPS://example.test",
        "www.example.test",
        "Parents in r/youthsoccer",
        "Asked in R/SoccerCoachResources",
        "r/_x",
        "x" * 81,
    ],
)
def test_topic_label_with_link_or_username_is_refused(env, label, capsys):
    with pytest.raises(SystemExit) as exc:
        env(topics=[{"label": label, "threads": 1, "comments": 1, "score": 1}])
    assert exc.value.code == 1
    assert env.conn.rows == [] and env.sent == []
    assert capsys.readouterr().err == "topic label is too long or carries a username or link\n"


@pytest.mark.parametrize("label", ["2013/2014 tryout costs", "U9/U10 parents", "Under/over the cutoff", "Star players"])
def test_topic_label_with_a_plain_slash_is_accepted(env, label):
    env(topics=[{"label": label, "threads": 1, "comments": 1, "score": 1}])
    assert env.conn.rows[0]["topics"][0]["label"] == label


def test_balance_is_recorded(env):
    env()
    assert env.conn.rows[0]["monid_balance_usd"] == 4.5


@pytest.mark.parametrize(
    "week",
    [
        "2026-50",
        "W50",
        "2026-W54",
        "2026-w50",
        "2026-W00",
        "2026-W5",
        "٢٠٢٦-W50",
        "2026-W50\n",
    ],
)
@pytest.mark.parametrize("extra", [[], ["--dry-run"]])
def test_malformed_week_is_refused(env, week, extra, capsys):
    with pytest.raises(SystemExit) as exc:
        env(readout_extra={"week": week}, extra=extra)
    assert exc.value.code == 1
    assert env.conn.rows == [] and env.sent == []
    assert capsys.readouterr().err == "week must look like 2026-W50\n"


@pytest.mark.parametrize(
    "readout_extra, message",
    [
        ({"subject": ""}, "subject must be a non-empty string"),
        ({"subject": None}, "subject must be a non-empty string"),
        ({"html": "   "}, "html must be a non-empty string"),
        ({"html": ["<p>x</p>"]}, "html must be a non-empty string"),
        ({"topics": "not a list"}, "topics must be a list"),
    ],
)
def test_a_readout_missing_its_subject_html_or_topics_is_refused_without_a_traceback(
    env, readout_extra, message, capsys
):
    with pytest.raises(SystemExit) as exc:
        env(readout_extra=readout_extra)
    assert exc.value.code == 1
    assert env.sent == [] and env.conn.rows == []
    assert capsys.readouterr().err == message + "\n"


COUNTS = {"posts": [], "total_calls": 10, "failed_calls": 1, "failures": [], "spend_usd": 0.12}
DETAILS = {"comments": {}, "rules": {}, "total_calls": 3, "failed_calls": 1, "failures": [], "spend_usd": 0.006}


@pytest.mark.parametrize(
    "change",
    [
        {"total_calls": True, "failed_calls": 0},
        {"total_calls": 10.0},
        {"total_calls": "10"},
        {"total_calls": None},
        {"failed_calls": -1},
        {"failed_calls": True},
        {"failed_calls": 1.0},
        {"failed_calls": 11},
        {"spend_usd": -0.01},
        {"spend_usd": float("nan")},
        {"spend_usd": float("inf")},
        {"spend_usd": True},
        {"spend_usd": "0.12"},
        {"spend_usd": None},
        {"total_calls": 2**31},
        {"total_calls": 10**400},
        {"spend_usd": 1000},
        {"spend_usd": 999.999995},
        {"spend_usd": 10**400},
    ],
)
@pytest.mark.parametrize("part", ["collection", "details"])
def test_each_count_or_spend_the_table_would_refuse_is_refused_before_the_email(env, capsys, part, change):
    collection, details = dict(COUNTS), dict(DETAILS)
    (collection if part == "collection" else details).update(change)
    with pytest.raises(SystemExit) as exc:
        env(collection=collection, details=details)
    assert exc.value.code == 1
    assert env.sent == [] and env.conn.rows == []
    assert capsys.readouterr().err == f"{part}.json counts are malformed\n"


@pytest.mark.parametrize(
    "collection_change, details_change",
    [
        ({"failed_calls": -1}, {"failed_calls": 2}),
        ({"total_calls": -3}, {"total_calls": 5}),
        ({"spend_usd": -0.006}, {"spend_usd": 0.012}),
    ],
)
def test_a_negative_count_or_spend_cannot_cancel_out_against_the_other_file(
    env, capsys, collection_change, details_change
):
    with pytest.raises(SystemExit):
        env(collection={**COUNTS, **collection_change}, details={**DETAILS, **details_change})
    assert env.sent == []
    assert capsys.readouterr().err == "collection.json counts are malformed\n"


@pytest.mark.parametrize("which", ["collection", "details"])
@pytest.mark.parametrize("missing", ["total_calls", "failed_calls", "spend_usd"])
def test_a_count_missing_from_either_file_is_refused(env, capsys, which, missing):
    collection, details = dict(COUNTS), dict(DETAILS)
    del (collection if which == "collection" else details)[missing]
    with pytest.raises(SystemExit):
        env(collection=collection, details=details)
    assert env.sent == []
    assert capsys.readouterr().err == f"{which}.json counts are malformed\n"


@pytest.mark.parametrize("which", ["collection", "details"])
def test_a_counts_file_that_is_not_an_object_is_refused(env, capsys, which):
    collection, details = (["not", "an", "object"], DETAILS) if which == "collection" else (COUNTS, "text")
    with pytest.raises(SystemExit):
        env(collection=collection, details=details)
    assert env.sent == []
    assert capsys.readouterr().err == f"{which}.json counts are malformed\n"


GOOD = {"label": "ok", "threads": 1, "comments": 2, "score": 3}


@pytest.mark.parametrize(
    "topics",
    [
        [{**GOOD, "extra": "raw text"}],
        [{k: v for k, v in GOOD.items() if k != "label"}],
        [{**GOOD, "label": 5}],
        [{**GOOD, "label": "  "}],
        [{**GOOD, "threads": "3"}],
        [{**GOOD, "comments": -1}],
        [{**GOOD, "threads": True}],
        [{**GOOD, "score": "9"}],
        [{**GOOD, "score": float("nan")}],
        [{**GOOD, "score": float("inf")}],
        [{**GOOD, "label": "Asked by U/Someone"}],
        "not a list",
        ["not a dict"],
    ],
)
def test_malformed_topics_are_refused(env, topics):
    with pytest.raises(SystemExit) as exc:
        env(topics=topics)
    assert exc.value.code == 1
    assert env.conn.rows == [] and env.sent == []


def test_exactly_80_char_label_is_accepted(env):
    env(topics=[{**GOOD, "label": "x" * 80, "score": 1.5}])
    assert env.conn.rows[0]["topics"] == [{**GOOD, "label": "x" * 80, "score": 1.5}]


@pytest.mark.parametrize(
    "topic, message",
    [
        ({**GOOD, "label": "nul\x00here"}, "topic label must not hold control characters"),
        ({**GOOD, "label": "Tab\there"}, "topic label must not hold control characters"),
        ({**GOOD, "label": "two\nlines"}, "topic label must not hold control characters"),
        ({**GOOD, "label": "unit\x1fseparator"}, "topic label must not hold control characters"),
        ({**GOOD, "label": "delete\x7f"}, "topic label must not hold control characters"),
        ({**GOOD, "label": "c1\x9fcontrol"}, "topic label must not hold control characters"),
        ({**GOOD, "label": "\t\n "}, "topic label must be a non-empty string"),
        ({**GOOD, "label": "\xa0\u3000"}, "topic label must be a non-empty string"),
        ({**GOOD, "label": "\u212ar/youthsoccer"}, "topic label is too long or carries a username or link"),
        ({**GOOD, "label": "Caf\xe9r/youthsoccer"}, "topic label is too long or carries a username or link"),
        ({**GOOD, "score": 1_000_000.5}, "topic score must be a number from -1000000 to 1000000"),
        ({**GOOD, "score": -1_000_001}, "topic score must be a number from -1000000 to 1000000"),
        ({**GOOD, "score": 1e300}, "topic score must be a number from -1000000 to 1000000"),
        ({**GOOD, "score": 10**400}, "topic score must be a number from -1000000 to 1000000"),
        ({**GOOD, "score": float("nan")}, "topic score must be a number from -1000000 to 1000000"),
    ],
)
def test_a_label_or_score_the_table_would_refuse_is_refused_before_the_email(env, capsys, topic, message):
    with pytest.raises(SystemExit) as exc:
        env(topics=[topic])
    assert exc.value.code == 1
    assert env.sent == [] and env.conn.rows == []
    assert capsys.readouterr().err == message + "\n"


@pytest.mark.parametrize(
    "topic",
    [
        {**GOOD, "label": "Non\xa0breaking space"},
        {**GOOD, "label": "r/\u212a stays a word"},
        {**GOOD, "label": "Kids from 2013/2014"},
        {**GOOD, "score": 1_000_000},
        {**GOOD, "score": -1_000_000},
        {**GOOD, "score": 1e-05},
    ],
)
def test_a_label_or_score_the_table_accepts_is_sent(env, topic):
    env(topics=[topic])
    assert env.conn.rows[0]["topics"] == [topic]


TINY = {"label": "x", "threads": 0, "comments": 0, "score": 5e-324}


def test_topics_are_measured_as_the_table_prints_their_numbers(env, capsys):
    """jsonb prints 5e-324 as 0. followed by 324 digits, so 40 of these are 2,480 bytes of JSON but
    15,280 bytes in the table."""
    assert len(json.dumps([TINY] * 40, ensure_ascii=False).encode()) == 2480
    with pytest.raises(SystemExit):
        env(topics=[TINY] * 40)
    assert env.sent == []
    assert capsys.readouterr().err == (
        "topics must stay under 12000 bytes of JSON (these are 15280): merge or drop minor themes\n"
    )
    assert finish.jsonb_size([TINY] * 31) == 11842
    assert finish.jsonb_size([{**TINY, "score": 1e-05}]) == 63


def test_details_add_their_calls_failures_and_spend_to_the_week(env, capsys):
    env(details={"comments": {}, "rules": {}, "total_calls": 3, "failed_calls": 1, "failures": ["rules x"],
                 "spend_usd": 0.006})
    row = env.conn.rows[0]
    assert (row["status"], row["total_calls"], row["failed_calls"], row["spend_usd"]) == (
        "incomplete",
        13,
        1,
        0.126,
    )
    assert env.sent[0]["html"] == (
        finish.banner_html(1, 13)
        + "<p>body</p><p>Calls: 13 planned, 1 failed or skipped. Spend this week: $0.1260.</p>"
    )
    assert "Collection incomplete: 1 of 13 calls failed" in env.sent[0]["html"]


def test_a_listing_with_no_posts_reaches_the_banner_and_the_status(env, tmp_path):
    def responder(method, url, body):
        if body["input"]["body"].get("sort") == "hot":
            return 200, completed({"data": {"posts": []}})
        if body["endpoint"] == collect.LISTING_ENDPOINT:
            return 200, completed({"data": {"posts": [listing_post("a")]}})
        return 200, completed({"rows": [search_row("b")]})

    client, _ = client_for(responder)
    swept = collect.sweep(client, ["youthsoccer"], ["ECNL"])
    env(collection={**swept, "spend_usd": round(client.spent_usd, 6)})
    assert env.conn.rows[0]["status"] == "incomplete"
    assert "Collection incomplete: 1 of 3 calls failed" in env.sent[0]["html"]


def test_insert_sql_names_exactly_the_columns_the_migration_grants():
    granted = re.search(
        r"(?is)grant insert \(([^)]*)\)\s+on public\.reddit_pulse_weeks to reddit_pulse;",
        MIGRATION.read_text(encoding="utf-8"),
    )
    match = INSERT.fullmatch(finish.INSERT_SQL)
    columns = [c.strip() for c in match.group(1).split(",")]
    assert {c.strip() for c in granted.group(1).split(",")} == set(columns)
    assert re.findall(r"%\((\w+)\)s", match.group(2)) == columns


def wallet(status, payload):
    def build(key):
        session = FakeSession(lambda method, url, body: (status, payload))
        return Monid(key, session=session, sleep=session.clock.sleep, monotonic=session.clock.monotonic)

    return build


def test_balance_reads_the_wallet(monkeypatch):
    monkeypatch.setenv("MONID_API_KEY", "k")
    monkeypatch.setattr(finish, "Monid", wallet(200, {"balance": {"value": 7.25, "currency": "USD"}}))
    assert finish._balance() == 7.25


def test_an_unreadable_wallet_records_the_week_with_no_balance(env, monkeypatch):
    monkeypatch.setenv("MONID_API_KEY", "k")
    monkeypatch.setattr(finish, "Monid", wallet(500, {"message": "boom"}))
    monkeypatch.setattr(finish, "_balance", REAL_BALANCE)
    env()
    assert env.conn.rows[0]["monid_balance_usd"] is None


def test_no_monid_key_means_no_balance_and_no_client(monkeypatch):
    monkeypatch.delenv("MONID_API_KEY", raising=False)
    monkeypatch.setattr(finish, "Monid", lambda *a, **k: pytest.fail("Monid must not be constructed"))
    assert finish._balance() is None


@pytest.mark.parametrize("value", [-0.5, "NaN", "Infinity", "-Infinity"])
def test_a_negative_or_non_finite_balance_is_recorded_as_not_read(monkeypatch, value):
    monkeypatch.setenv("MONID_API_KEY", "k")
    monkeypatch.setattr(finish, "Monid", wallet(200, {"balance": {"value": value, "currency": "USD"}}))
    assert finish._balance() is None


def test_a_zero_balance_is_recorded(monkeypatch):
    monkeypatch.setenv("MONID_API_KEY", "k")
    monkeypatch.setattr(finish, "Monid", wallet(200, {"balance": {"value": 0, "currency": "USD"}}))
    assert finish._balance() == 0.0


# Arizona has no daylight saving: its week turns at Monday 07:00 UTC all year.
@pytest.mark.parametrize(
    "now, week",
    [
        (datetime(2026, 12, 14, 6, 59, tzinfo=timezone.utc), "2026-W50"),
        (datetime(2026, 12, 14, 7, 0, tzinfo=timezone.utc), "2026-W51"),
        (datetime(2026, 7, 13, 6, 59, tzinfo=timezone.utc), "2026-W28"),
        (datetime(2026, 7, 13, 7, 0, tzinfo=timezone.utc), "2026-W29"),
        (datetime(2027, 1, 4, 6, 59, tzinfo=timezone.utc), "2026-W53"),
        (datetime(2027, 1, 4, 7, 0, tzinfo=timezone.utc), "2027-W01"),
    ],
)
def test_the_current_week_is_the_arizona_iso_week(now, week):
    assert finish.current_week(now) == week


@pytest.mark.parametrize("extra", [[], ["--dry-run"]])
def test_a_readout_for_a_week_that_has_rolled_over_is_refused_before_the_email(env, capsys, extra):
    env.now = datetime(2026, 12, 14, 7, 0, tzinfo=timezone.utc)
    with pytest.raises(SystemExit) as exc:
        env(extra=extra)
    assert exc.value.code == 1
    assert env.sent == [] and env.conn.rows == [] and env.modes == []
    assert capsys.readouterr().err == (
        "week 2026-W50 is not the current Arizona week 2026-W51: the week rolled over during the run, "
        "so it cannot be recorded; redo the run for 2026-W51\n"
    )


def test_a_readout_in_the_last_minute_of_its_week_is_sent(env):
    env.now = datetime(2026, 12, 14, 6, 59, tzinfo=timezone.utc)
    env()
    assert env.conn.rows[0]["week"] == "2026-W50"


def test_a_readout_for_a_future_week_is_refused(env):
    with pytest.raises(SystemExit):
        env(readout_extra={"week": "2026-W51"})
    assert env.sent == []


def _sized(last_label_chars):
    topic = {"threads": 1, "comments": 2, "score": 3}
    short = [{"label": "x" * 27, **topic}, {"label": "x" * last_label_chars, **topic}]
    return [{"label": "x" * 80, **topic}] * 87 + short


def test_topics_just_under_the_byte_limit_are_sent(env):
    topics = _sized(28)
    assert len(json.dumps(topics, ensure_ascii=False).encode()) == 11999
    env(topics=topics)
    assert len(env.conn.rows[0]["topics"]) == 89


def test_topics_at_the_byte_limit_are_refused_before_the_email(env, capsys):
    topics = _sized(29)
    assert len(json.dumps(topics, ensure_ascii=False).encode()) == 12000
    with pytest.raises(SystemExit) as exc:
        env(topics=topics)
    assert exc.value.code == 1
    assert env.sent == [] and env.conn.rows == []
    assert capsys.readouterr().err == (
        "topics must stay under 12000 bytes of JSON (these are 12000): merge or drop minor themes\n"
    )


def test_the_byte_limit_counts_utf8_bytes_as_the_table_does():
    accented = [{"label": "é" * 80, "threads": 1, "comments": 2, "score": 3}]
    # 23 such topics are 4,968 bytes of UTF-8 but 12,328 characters escaped to ASCII; 56 are 7,616
    # characters but 12,096 bytes.
    assert len(finish.check_topics(accented * 23)) == 23
    with pytest.raises(ValueError, match="these are 12096"):
        finish.check_topics(accented * 56)


@pytest.mark.parametrize(
    "name, text, error",
    [
        ("collection.json", None, "FileNotFoundError"),
        ("collection.json", "{not json", "JSONDecodeError"),
        ("readout.json", None, "FileNotFoundError"),
        ("readout.json", '{"week": "2026-W50",', "JSONDecodeError"),
        ("details.json", None, "FileNotFoundError"),
        ("details.json", "", "JSONDecodeError"),
        ("details.json", b"\xff\xfe{}", "UnicodeDecodeError"),
    ],
)
def test_an_unreadable_input_file_is_named_and_nothing_is_sent(env, capsys, name, text, error):
    with pytest.raises(SystemExit) as exc:
        env(details=DETAILS, raw={name: text})
    assert exc.value.code == 1
    assert env.sent == [] and env.conn.rows == [] and env.modes == []
    assert capsys.readouterr().err == f"{name} is unreadable: {error}\n"


def test_a_readout_that_is_not_an_object_is_refused(env, capsys):
    with pytest.raises(SystemExit) as exc:
        env(raw={"readout.json": "[1, 2]"})
    assert exc.value.code == 1
    assert env.sent == []
    assert capsys.readouterr().err == "readout must be a JSON object\n"


def test_the_largest_counts_and_spend_the_table_holds_are_sent(env):
    """numeric(8,5) rounds 999.9999949 down to 999.99999; 999.999995 would round up to 1000."""
    env(collection={**COUNTS, "total_calls": 2**31 - 1, "failed_calls": 0, "spend_usd": 999.9999949})
    row = env.conn.rows[0]
    assert (row["total_calls"], row["spend_usd"]) == (2147483647, 999.99999)


@pytest.mark.parametrize(
    "collection_change, details_change",
    [
        ({"total_calls": 2**31 - 1, "failed_calls": 0}, {"total_calls": 1, "failed_calls": 0}),
        ({"spend_usd": 999.99999}, {"spend_usd": 0.00001}),
    ],
)
def test_counts_that_fit_alone_but_not_together_are_refused_before_the_email(
    env, capsys, collection_change, details_change
):
    with pytest.raises(SystemExit) as exc:
        env(collection={**COUNTS, **collection_change}, details={**DETAILS, **details_change})
    assert exc.value.code == 1
    assert env.sent == [] and env.conn.rows == []
    assert capsys.readouterr().err == "collection.json and details.json counts together are too large for the table\n"


def test_a_details_file_holding_null_is_refused_not_read_as_no_details(env, capsys):
    with pytest.raises(SystemExit) as exc:
        env(details=DETAILS, raw={"details.json": "null"})
    assert exc.value.code == 1
    assert env.sent == [] and env.conn.rows == []
    assert capsys.readouterr().err == "details.json counts are malformed\n"


@pytest.mark.parametrize(
    "value, recorded", [(9999.99994, 9999.99994), (9999.99995, None), (10000, None), (1e300, None)]
)
def test_a_balance_past_what_the_table_holds_is_recorded_as_not_read(monkeypatch, value, recorded):
    monkeypatch.setenv("MONID_API_KEY", "k")
    monkeypatch.setattr(finish, "Monid", wallet(200, {"balance": {"value": value, "currency": "USD"}}))
    assert finish._balance() == recorded
