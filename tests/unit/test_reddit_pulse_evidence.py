import io
import json
import re

import psycopg2
import pytest
from psycopg2.extras import RealDictCursor

from scripts.reddit_pulse import evidence

URL = "postgresql://reddit_pulse:pw@pooler.example:6543/postgres"


class FakeCursor:
    """Rows are tuples, as psycopg2 returns them, unless the cursor was opened with RealDictCursor."""

    def __init__(self, conn, cursor_factory):
        self.conn = conn
        self.as_dicts = cursor_factory is RealDictCursor
        self.rows = []

    def execute(self, sql, *args):
        self.conn.executed.append((sql, args))
        stripped = sql.strip()
        if stripped.upper().startswith("SET "):
            self.conn.session_sets.append(stripped)
            return
        if self.conn.readonly and re.match(r"(?i)\s*(insert|update|delete|create|drop|alter)\b", sql):
            raise RuntimeError("cannot execute in a read-only transaction")
        self.rows = [{"n": i} if self.as_dicts else (i,) for i in range(self.conn.available)]

    def fetchmany(self, size):
        self.conn.fetch_sizes.append(size)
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
        self.fetch_sizes = []
        self.closed = False
        self.rolled_back = False

    def set_session(self, readonly=None, autocommit=None):
        self.readonly = bool(readonly)

    def cursor(self, cursor_factory=None):
        return FakeCursor(self, cursor_factory)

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
    rows, truncated = evidence.query("WITH a AS (SELECT 1) SELECT * FROM a;")
    assert len(rows) == 10 and truncated is False


def test_query_sets_read_only_and_timeout(fake):
    evidence.query("SELECT 1")
    assert fake.connect_calls == [URL]
    assert fake.readonly is True
    assert fake.session_sets == ["SET statement_timeout = '30s'"]
    assert fake.rolled_back and fake.closed


def test_query_caps_rows_and_says_when_it_did(fake):
    fake.available = 1000
    assert evidence.query("SELECT 1", limit=7) == ([{"n": i} for i in range(7)], True)
    assert fake.fetch_sizes == [8]
    rows, truncated = evidence.query("SELECT 1")
    assert len(rows) == 500 and truncated is True


def test_query_at_exactly_the_limit_is_not_truncated(fake):
    fake.available = 7
    rows, truncated = evidence.query("SELECT 1", limit=7)
    assert len(rows) == 7 and truncated is False


def test_query_sends_no_parameters_so_a_percent_sign_stays_literal(fake):
    evidence.query("SELECT '100%' AS share")
    assert fake.executed[-1] == ("SELECT '100%' AS share", ())


def test_connect_writable_for_finish(fake):
    evidence.connect(read_only=False)
    assert fake.readonly is False
    assert fake.session_sets == ["SET statement_timeout = '30s'"]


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


def test_cli_reads_the_sql_from_stdin(fake, monkeypatch, capsys):
    fake.available = 1
    monkeypatch.setattr(evidence.sys, "stdin", io.StringIO("select count(*) from teams where name = '$(touch x)'\n"))
    evidence.main([])
    assert fake.executed[-1] == ("select count(*) from teams where name = '$(touch x)'", ())
    assert json.loads(capsys.readouterr().out) == [{"n": 0}]


MULTI_LINE = (
    "select count(*)\n"
    "  from teams where club_name ilike '%Rush%' and name = 'O''Brien `x` $(touch y)'\n"
    "  and age_group = 'u13';\n"
)
EXECUTED = (
    "select count(*)\n"
    "  from teams where club_name ilike '%Rush%' and name = 'O''Brien `x` $(touch y)'\n"
    "  and age_group = 'u13'"
)


def test_cli_reads_a_multi_line_query_from_stdin_whole(fake, monkeypatch, capsys):
    fake.available = 1
    monkeypatch.setattr(evidence.sys, "stdin", io.StringIO(MULTI_LINE))
    evidence.main([])
    assert fake.executed[-1] == (EXECUTED, ())


def test_cli_reads_a_multi_line_query_from_a_utf8_file_whole(fake, tmp_path, capsys):
    fake.available = 1
    query = tmp_path / "q.sql"
    query.write_bytes((MULTI_LINE.replace("Rush", "Rüsh")).encode("utf-8"))
    evidence.main(["--sql-file", str(query)])
    assert fake.executed[-1] == (EXECUTED.replace("Rush", "Rüsh"), ())
    assert json.loads(capsys.readouterr().out) == [{"n": 0}]


@pytest.mark.parametrize(
    "content, error",
    [(None, "FileNotFoundError"), (b"select '\xff'", "UnicodeDecodeError")],
)
def test_an_unreadable_sql_file_exits_2_before_connecting(fake, tmp_path, capsys, content, error):
    query = tmp_path / "q.sql"
    if content is not None:
        query.write_bytes(content)
    with pytest.raises(SystemExit) as exc:
        evidence.main(["--sql-file", str(query)])
    assert exc.value.code == 2
    assert fake.connect_calls == []
    assert capsys.readouterr().err == f"q.sql is unreadable: {error}\n"


def test_sql_and_sql_file_together_are_refused(fake, tmp_path, capsys):
    """The file is readable, so only the two options together can be what refuses."""
    query = tmp_path / "q.sql"
    query.write_text("select 2", encoding="utf-8")
    with pytest.raises(SystemExit) as exc:
        evidence.main(["--sql", "SELECT 1", "--sql-file", str(query)])
    assert exc.value.code == 2
    assert fake.connect_calls == []
    assert "argument --sql-file: not allowed with argument --sql" in capsys.readouterr().err


def test_cli_refused_sql_exits_2(fake, capsys):
    with pytest.raises(SystemExit) as exc:
        evidence.main(["--sql", "DELETE FROM games"])
    assert exc.value.code == 2


def test_cli_past_the_limit_prints_the_rows_warns_and_exits_3(fake, capsys):
    fake.available = 3
    with pytest.raises(SystemExit) as exc:
        evidence.main(["--sql", "SELECT 1", "--limit", "2"])
    assert exc.value.code == 3
    out = capsys.readouterr()
    assert json.loads(out.out) == [{"n": 0}, {"n": 1}]
    assert out.err == "truncated at 2 rows: aggregate in SQL instead\n"


@pytest.mark.parametrize(
    "error",
    [
        psycopg2.OperationalError('connection to "pooler.example" failed: password=pw authentication failed'),
        psycopg2.ProgrammingError("invalid dsn: postgresql://reddit_pulse:pw@x"),
        RuntimeError("REDDIT_PULSE_DATABASE_URL is not set"),
    ],
)
def test_a_connection_failure_prints_only_its_type(fake, monkeypatch, capsys, error):
    def refuse(url):
        raise error

    monkeypatch.setattr(evidence.psycopg2, "connect", refuse)
    with pytest.raises(SystemExit) as exc:
        evidence.main(["--sql", "SELECT 1"])
    assert exc.value.code == 2
    out = capsys.readouterr()
    assert out.err == f"query failed: {type(error).__name__}\n"
    assert "pw" not in out.out + out.err
