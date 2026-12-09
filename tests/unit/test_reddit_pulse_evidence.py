import json
import re

import pytest

from scripts.reddit_pulse import evidence

URL = "postgresql://reddit_pulse:pw@pooler.example:6543/postgres"


class FakeCursor:
    def __init__(self, conn):
        self.conn = conn
        self.rows = []

    def execute(self, sql, params=None):
        self.conn.executed.append((sql, params))
        stripped = sql.strip()
        if stripped.upper().startswith("SET "):
            self.conn.session_sets.append(stripped)
            return
        if self.conn.readonly and re.match(r"(?i)\s*(insert|update|delete|create|drop|alter)\b", sql):
            raise RuntimeError("cannot execute in a read-only transaction")
        self.rows = [dict(n=i) for i in range(self.conn.available)]

    def fetchmany(self, size):
        out, self.rows = self.rows[:size], self.rows[size:]
        return out

    def close(self):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class FakeConn:
    def __init__(self, available=10):
        self.available = available
        self.readonly = False
        self.executed = []
        self.session_sets = []
        self.closed = False
        self.rolled_back = False

    def set_session(self, readonly=None, autocommit=None):
        self.readonly = bool(readonly)

    def cursor(self, cursor_factory=None):
        return FakeCursor(self)

    def rollback(self):
        self.rolled_back = True

    def close(self):
        self.closed = True


@pytest.fixture
def fake(monkeypatch):
    conn = FakeConn()
    calls = []

    def fake_connect(url):
        calls.append(url)
        return conn

    monkeypatch.setattr(evidence.psycopg2, "connect", fake_connect)
    monkeypatch.setenv("REDDIT_PULSE_DATABASE_URL", URL)
    conn.connect_calls = calls
    return conn


@pytest.mark.parametrize(
    "sql",
    [
        "UPDATE teams SET name = 'x'",
        "SELECT 1; DELETE FROM games",
        "INSERT INTO reddit_pulse_weeks VALUES (1)",
        "WITH d AS (DELETE FROM games RETURNING 1) SELECT * FROM d",
        "",
    ],
)
def test_query_refuses_non_select(fake, sql):
    with pytest.raises(ValueError):
        evidence.query(sql)
    assert fake.connect_calls == []


def test_query_allows_with_select_and_trailing_semicolon(fake):
    assert len(evidence.query("WITH a AS (SELECT 1) SELECT * FROM a;")) == 10


def test_query_sets_read_only_and_timeout(fake):
    evidence.query("SELECT 1")
    assert fake.connect_calls == [URL]
    assert fake.readonly is True
    assert "SET statement_timeout = '30s'" in fake.session_sets
    assert "SET default_transaction_read_only = on" in fake.session_sets
    assert fake.rolled_back and fake.closed


def test_query_caps_rows(fake):
    fake.available = 1000
    assert len(evidence.query("SELECT 1", limit=7)) == 7
    assert len(evidence.query("SELECT 1")) == 500


def test_query_passes_params(fake):
    evidence.query("SELECT %(a)s", {"a": 1})
    assert fake.executed[-1] == ("SELECT %(a)s", {"a": 1})


def test_connect_writable_for_finish(fake):
    evidence.connect(read_only=False)
    assert fake.readonly is False
    assert "SET default_transaction_read_only = on" not in fake.session_sets


def test_missing_url_exits_2(monkeypatch, capsys):
    monkeypatch.delenv("REDDIT_PULSE_DATABASE_URL", raising=False)
    monkeypatch.setattr(evidence, "load_dotenv", lambda *a, **k: None)
    with pytest.raises(SystemExit) as exc:
        evidence.main(["--sql", "SELECT 1"])
    assert exc.value.code == 2
    assert "REDDIT_PULSE_DATABASE_URL" in capsys.readouterr().err


def test_cli_prints_json_rows(fake, capsys):
    fake.available = 2
    evidence.main(["--sql", "SELECT 1"])
    assert json.loads(capsys.readouterr().out) == [{"n": 0}, {"n": 1}]


def test_cli_refused_sql_exits_2(fake, capsys):
    with pytest.raises(SystemExit) as exc:
        evidence.main(["--sql", "DELETE FROM games"])
    assert exc.value.code == 2
