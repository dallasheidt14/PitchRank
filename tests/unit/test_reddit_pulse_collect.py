import json

import pytest
import requests

from scripts.reddit_pulse import collect
from scripts.reddit_pulse.monid import Monid, MonidError


class FakeResponse:
    def __init__(self, status_code, body):
        self.status_code = status_code
        self._body = body

    def json(self):
        return self._body


class FakeSession:
    """Models the Monid HTTP surface; records at the send, not at construction."""

    def __init__(self, responder):
        self.responder = responder
        self.requests = []
        self.timeout_after = None  # the fake server needs this many seconds

    def _send(self, method, url, headers, body, timeout):
        assert timeout, "production always passes a timeout"
        if self.timeout_after is not None and timeout < self.timeout_after:
            self.requests.append({"method": method, "url": url, "timed_out": True})
            raise requests.Timeout("read timed out")
        self.requests.append(
            {"method": method, "url": url, "headers": dict(headers or {}), "json": body}
        )
        status, payload = self.responder(method, url, body)
        return FakeResponse(status, payload)

    def post(self, url, json=None, headers=None, timeout=None):
        return self._send("POST", url, headers, json, timeout)

    def get(self, url, headers=None, timeout=None):
        return self._send("GET", url, headers, None, timeout)


def completed(output, cost=0.0003):
    return {
        "runId": "r1",
        "status": "COMPLETED",
        "output": output,
        "cost": {"value": cost, "currency": "USD"},
    }


def client_for(responder, **kw):
    session = FakeSession(responder)
    return Monid("k", session=session, sleep=lambda s: None, **kw), session


def test_run_sends_bearer_key_and_max_cost():
    client, session = client_for(lambda m, u, b: (200, completed([{"id": "a"}])))
    out = client.run("anyapi", "/e", {"q": 1}, 0.01)
    req = session.requests[0]
    assert out == [{"id": "a"}]
    assert req["method"] == "POST"
    assert req["url"] == "https://api.monid.ai/v1/run"
    assert req["headers"]["Authorization"] == "Bearer k"
    assert req["json"] == {
        "provider": "anyapi",
        "endpoint": "/e",
        "input": {"body": {"q": 1}},
        "maxCost": 0.01,
    }
    assert client.spent_usd == pytest.approx(0.0003)


def test_run_reads_billing_when_cost_absent():
    body = completed([])
    del body["cost"]
    body["billing"] = {"reportedCost": {"currency": "USD", "value": 400, "unit": "MICRO_DOLLAR"}}
    client, _ = client_for(lambda m, u, b: (200, body))
    client.run("p", "/e", {}, 0.01)
    assert client.spent_usd == pytest.approx(0.0004)


def test_run_polls_an_async_run_until_completed():
    polls = iter(
        [
            (200, {"runId": "r9", "status": "RUNNING"}),
            (200, {"runId": "r9", "status": "RUNNING"}),
            (200, completed([{"id": "z"}])),
        ]
    )

    def responder(method, url, body):
        if method == "POST":
            return 202, {"runId": "r9", "status": "RUNNING"}
        assert url == "https://api.monid.ai/v1/runs/r9"
        return next(polls)

    client, session = client_for(responder)
    assert client.run("p", "/e", {}, 0.01) == [{"id": "z"}]
    assert [r["method"] for r in session.requests] == ["POST", "GET", "GET", "GET"]
    assert client.spent_usd == pytest.approx(0.0003)


def test_poll_gives_up_after_the_deadline():
    def responder(method, url, body):
        if method == "POST":
            return 202, {"runId": "r9", "status": "RUNNING"}
        return 200, {"runId": "r9", "status": "RUNNING"}

    client, session = client_for(responder)
    with pytest.raises(MonidError):
        client.run("p", "/e", {}, 0.01)
    assert len(session.requests) == 1 + 24


def test_sync_run_outlasting_the_read_timeout_is_a_failure_that_counts_as_spent():
    client, session = client_for(lambda m, u, b: (200, completed([])), request_timeout=60)
    session.timeout_after = 90
    with pytest.raises(MonidError):
        client.run("p", "/e", {}, 0.01)
    assert client.spent_usd == pytest.approx(0.01)
    assert session.requests == [
        {"method": "POST", "url": "https://api.monid.ai/v1/run", "timed_out": True}
    ]


def test_default_timeout_outlasts_a_90_second_sync_search():
    client, session = client_for(lambda m, u, b: (200, completed([{"id": "a"}])))
    session.timeout_after = 90
    assert client.run("p", "/e", {}, 0.01) == [{"id": "a"}]


def test_cap_refuses_before_sending():
    client, session = client_for(lambda m, u, b: (200, completed([])), cap_usd=0.002)
    client.spent_usd = 0.0015
    with pytest.raises(MonidError):
        client.run("p", "/e", {}, 0.001)
    assert session.requests == []


@pytest.mark.parametrize(
    "payload",
    [{}, {"output": None}, {"output": "x"}, {"status": "COMPLETED"}],
)
def test_200_with_empty_or_odd_payload_is_a_failure(payload):
    client, _ = client_for(lambda m, u, b: (200, payload))
    with pytest.raises(MonidError):
        client.run("p", "/e", {}, 0.01)


@pytest.mark.parametrize("status", ["FAILED", "BLOCKED", "TIMED_OUT", "STOPPED"])
def test_non_completed_final_status_is_a_failure(status):
    client, _ = client_for(lambda m, u, b: (200, {"runId": "r", "status": status, "output": []}))
    with pytest.raises(MonidError):
        client.run("p", "/e", {}, 0.01)


def test_http_error_is_a_failure_and_never_echoes_the_key():
    client, _ = client_for(lambda m, u, b: (500, {"code": 500, "message": "boom"}))
    with pytest.raises(MonidError) as exc:
        client.run("p", "/e", {}, 0.01)
    assert "500" in str(exc.value)
    assert "Bearer" not in str(exc.value)


def test_run_walks_a_result_path():
    out = {"data": {"posts": [{"id": "a"}]}}
    client, _ = client_for(lambda m, u, b: (200, completed(out)))
    assert client.run("p", "/e", {}, 0.01, path=("data", "posts")) == [{"id": "a"}]


def test_balance_usd_reads_the_wallet():
    def responder(method, url, body):
        assert (method, url) == ("GET", "https://api.monid.ai/v1/wallet/balance")
        return 200, {"balance": {"value": 1, "currency": "USD"}, "held": {"value": 0}}

    client, _ = client_for(responder)
    assert client.balance_usd() == 1.0


def listing_post(pid, subreddit="youthsoccer", title="T"):
    return {
        "id": pid,
        "title": title,
        "selftext": "body",
        "score": 3,
        "numComments": 2,
        "createdUtc": 1796837465,
        "permalink": f"/r/{subreddit}/comments/{pid}/t/",
        "subreddit": subreddit,
        "author": "someone",
    }


def search_row(pid, subreddit="youthsoccer", title="T"):
    return {
        "id": pid,
        "title": title,
        "text": None,
        "score": 5,
        "comments": 4,
        "created": "2026-12-05T04:12:59Z",
        "url": f"https://www.reddit.com/r/{subreddit}/comments/{pid}/t/",
        "link": "https://i.redd.it/x.jpeg",
        "subreddit": subreddit,
    }


def sweep_responder(fail_search=False):
    def responder(method, url, body):
        inp = body["input"]["body"]
        if body["endpoint"] == collect.LISTING_ENDPOINT:
            posts = [listing_post("a"), listing_post("b")]
            if inp["sort"] == "new":
                posts = [listing_post("b"), listing_post("c")]
            return 200, completed({"data": {"posts": posts}})
        if fail_search:
            return 500, {"code": 500, "message": "boom"}
        return 200, completed(
            {"rows": [search_row("c"), search_row("d"), search_row("e", "bootroom")]}
        )

    return responder


def test_sweep_counts_partial_failure():
    client, session = client_for(sweep_responder(fail_search=True))
    result = collect.sweep(client, ["youthsoccer"], ["ECNL"])
    assert result["total_calls"] == 3
    assert result["failed_calls"] == 1
    assert len(result["failures"]) == 1
    assert sorted(p["id"] for p in result["posts"]) == ["a", "b", "c"]
    assert len(session.requests) == 3


def test_sweep_merges_duplicates_normalizes_and_drops_bootroom():
    client, _ = client_for(sweep_responder())
    result = collect.sweep(client, ["youthsoccer"], ["ECNL"])
    by_id = {p["id"]: p for p in result["posts"]}
    assert sorted(by_id) == ["a", "b", "c", "d"]
    assert result["failed_calls"] == 0
    assert by_id["a"] == {
        "id": "a",
        "url": "https://www.reddit.com/r/youthsoccer/comments/a/t/",
        "subreddit": "youthsoccer",
        "title": "T",
        "text": "body",
        "score": 3,
        "comments": 2,
        "created_utc": 1796837465,
        "source": "hot",
    }
    assert by_id["b"]["source"] == "hot"
    assert by_id["c"]["source"] == "new"
    assert by_id["d"]["text"] == ""
    assert by_id["d"]["comments"] == 4
    assert by_id["d"]["created_utc"] == 1796443979
    assert by_id["d"]["url"].startswith("https://www.reddit.com/r/youthsoccer/comments/d")
    assert by_id["d"]["source"] == "search"


def test_sweep_sends_the_pinned_request_shapes():
    client, session = client_for(sweep_responder())
    collect.sweep(client, ["youthsoccer"], ["ECNL"])
    sent = [(r["json"]["endpoint"], r["json"]["input"]["body"]) for r in session.requests]
    assert sent[0] == (
        "/reddit.subreddit_posts",
        {"subreddit": "youthsoccer", "sort": "hot", "limit": 25},
    )
    assert sent[1][1]["sort"] == "new"
    assert sent[2] == (
        "/reddit/search",
        {"query": "ECNL", "t": "week", "sort": "relevance", "details": True, "limit": 25},
    )


def test_sweep_stops_when_the_cap_is_reached():
    client, session = client_for(sweep_responder(), cap_usd=0.0)
    result = collect.sweep(client, ["youthsoccer"], ["ECNL", "NPL soccer"])
    assert session.requests == []
    assert result["posts"] == []
    assert result["failed_calls"] == 1
    assert "cap" in result["failures"][0]


def test_sweep_refuses_bootroom_as_a_subreddit():
    client, _ = client_for(sweep_responder())
    with pytest.raises(ValueError):
        collect.sweep(client, ["bootroom"], [])


def test_collect_refuses_out_dir_inside_repo():
    inside = collect.REPO_ROOT / "reddit_pulse_out"
    with pytest.raises(SystemExit) as exc:
        collect.main(["--out", str(inside)])
    assert exc.value.code == 2
    assert not inside.exists()


def test_collect_missing_key_exits_2(monkeypatch, tmp_path, capsys):
    monkeypatch.delenv("MONID_API_KEY", raising=False)
    monkeypatch.setattr(collect, "load_dotenv", lambda *a, **k: None)
    with pytest.raises(SystemExit) as exc:
        collect.main(["--out", str(tmp_path)])
    assert exc.value.code == 2
    assert "MONID_API_KEY" in capsys.readouterr().err


def test_collect_creates_out_dir_before_the_sweep(monkeypatch, tmp_path):
    out = tmp_path / "fresh"
    monkeypatch.setenv("MONID_API_KEY", "k")
    monkeypatch.setattr(collect, "load_dotenv", lambda *a, **k: None)

    def boom(*a, **k):
        raise RuntimeError("sweep died")

    monkeypatch.setattr(collect, "sweep", boom)
    with pytest.raises(RuntimeError):
        collect.main(["--out", str(out)])
    assert out.is_dir()


def test_collect_prints_counts_not_text(monkeypatch, tmp_path, capsys):
    session = FakeSession(sweep_responder())
    monkeypatch.setenv("MONID_API_KEY", "k")
    monkeypatch.setattr(collect, "load_dotenv", lambda *a, **k: None)
    monkeypatch.setattr(collect, "SUBREDDITS", ("youthsoccer",))
    monkeypatch.setattr(collect, "SEARCHES", ("ECNL",))
    real = collect.Monid
    monkeypatch.setattr(
        collect, "Monid", lambda key, **kw: real(key, session=session, sleep=lambda s: None)
    )
    titled = sweep_responder()

    def responder(method, url, body):
        status, payload = titled(method, url, body)
        text = json.dumps(payload).replace('"T"', '"Secret Title Words"')
        return status, json.loads(text)

    session.responder = responder
    collect.main(["--out", str(tmp_path)])
    out = capsys.readouterr()
    saved = json.loads((tmp_path / "collection.json").read_text(encoding="utf-8"))
    assert saved["posts"][0]["title"] == "Secret Title Words"
    assert "Secret Title Words" not in out.out + out.err
    assert "someone" not in out.out + out.err
    assert "4 posts" in out.out
    assert "3 calls" in out.out
