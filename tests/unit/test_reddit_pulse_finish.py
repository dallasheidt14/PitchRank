import json

import pytest

from scripts.reddit_pulse import finish


class FakeCursor:
    def __init__(self, conn):
        self.conn = conn

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, sql, params=None):
        self.conn.executed.append((sql, params))
        if self.conn.duplicate:
            raise RuntimeError("duplicate key value violates unique constraint")


class FakeConn:
    def __init__(self, duplicate=False):
        self.executed = []
        self.commits = 0
        self.rollbacks = 0
        self.closed = False
        self.duplicate = duplicate

    def cursor(self, *a, **k):
        return FakeCursor(self)

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1

    def close(self):
        self.closed = True


@pytest.fixture
def env(tmp_path, monkeypatch):
    conn = FakeConn()
    sent = []
    modes = []
    monkeypatch.setattr(finish, "connect", lambda read_only=True: (modes.append(read_only), conn)[1])
    monkeypatch.setattr(finish, "send_email", lambda to, subject, html: (sent.append((to, subject, html)), True)[1])
    monkeypatch.setattr(finish, "load_dotenv", lambda *a, **k: None)
    monkeypatch.setattr(finish, "_balance", lambda: 4.5)
    monkeypatch.delenv("ALERT_EMAIL", raising=False)

    def run(failed=0, topics=None, extra=(), readout_extra=None):
        coll = tmp_path / "collection.json"
        body = {"posts": [], "total_calls": 10, "failed_calls": failed, "failures": [], "spend_usd": 0.12}
        coll.write_text(json.dumps(body))
        default_topics = [{"label": "Parents asking about ranks", "threads": 3, "comments": 20, "score": 55}]
        readout = {
            "week": "2026-W50",
            "subject": "Reddit Pulse 2026-W50",
            "html": "<p>body</p>",
            "topics": topics if topics is not None else default_topics,
        }
        readout.update(readout_extra or {})
        out = tmp_path / "readout.json"
        out.write_text(json.dumps(readout))
        finish.main(["--collection", str(coll), "--readout", str(out), *extra])

    run.conn, run.sent, run.modes = conn, sent, modes
    return run


def test_incomplete_week_gets_banner_and_status(env):
    env(failed=3)
    html = env.sent[0][2]
    assert html.startswith("<p")
    assert "Collection incomplete: 3 of 10 calls failed" in html
    assert env.conn.executed[0][1][1] == "incomplete"
    assert env.conn.commits == 1 and env.conn.closed


def test_complete_week_has_no_banner(env):
    env()
    assert "Collection incomplete" not in env.sent[0][2]
    assert env.sent[0][2] == "<p>body</p>"
    assert env.conn.executed[0][1][1] == "complete"
    assert env.sent[0][0] == "pitchrankio@gmail.com"
    assert env.modes == [False]


def test_dry_run_writes_nothing_and_sends_nothing(env, capsys):
    env(failed=1, extra=["--dry-run"])
    assert env.conn.executed == [] and env.conn.commits == 0
    assert env.sent == []
    assert env.modes == []
    out = capsys.readouterr().out
    assert "Reddit Pulse 2026-W50" in out and "incomplete" in out


@pytest.mark.parametrize(
    "label",
    ["Asked by u/someone about ranks", "see reddit.com/r/x", "x" * 81],
)
def test_topic_label_with_link_or_username_is_refused(env, label):
    with pytest.raises(SystemExit) as exc:
        env(topics=[{"label": label, "threads": 1, "comments": 1, "score": 1}])
    assert exc.value.code == 1
    assert env.conn.executed == [] and env.sent == []


def test_duplicate_week_exits_1(env):
    env.conn.duplicate = True
    with pytest.raises(SystemExit) as exc:
        env()
    assert exc.value.code == 1
    assert env.conn.rollbacks == 1 and env.conn.commits == 0
    assert env.sent == []


def test_balance_is_recorded(env):
    env()
    params = env.conn.executed[0][1]
    assert params[0] == "2026-W50"
    assert params[2:6] == (10, 0, 0.12, 4.5)


def test_failed_email_exits_1_after_row_written(env, monkeypatch):
    monkeypatch.setattr(finish, "send_email", lambda *a: False)
    with pytest.raises(SystemExit) as exc:
        env()
    assert exc.value.code == 1
    assert env.conn.commits == 1


@pytest.mark.parametrize("week", [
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
def test_malformed_week_is_refused(env, week, extra):
    with pytest.raises(SystemExit) as exc:
        env(readout_extra={"week": week}, extra=extra)
    assert exc.value.code == 1
    assert env.conn.executed == [] and env.sent == []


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
    assert env.conn.executed == [] and env.sent == []


def test_exactly_80_char_label_is_accepted(env):
    env(topics=[{**GOOD, "label": "x" * 80, "score": 1.5}])
    assert env.conn.executed[0][1][6].adapted == [{**GOOD, "label": "x" * 80, "score": 1.5}]
