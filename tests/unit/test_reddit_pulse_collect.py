import json
import subprocess

import pytest
import requests

from scripts.reddit_pulse import collect
from scripts.reddit_pulse.monid import Monid, MonidCapError, MonidError

NOT_JSON = object()


class FakeResponse:
    def __init__(self, status_code, body):
        self.status_code = status_code
        self._body = body

    def json(self):
        if self._body is NOT_JSON:
            raise requests.exceptions.JSONDecodeError("Expecting value", "<html>", 0)
        return self._body


class FakeClock:
    def __init__(self):
        self.now = 0.0

    def sleep(self, seconds):
        assert seconds >= 0, "time.sleep refuses a negative wait"
        self.now += seconds

    def monotonic(self):
        return self.now


class FakeSession:
    """Models the Monid HTTP surface; records at the send, not at construction.

    A responder returns (status, payload) or an exception to raise once the request is on the wire.
    `get_seconds` is how long the server takes to answer a GET on the fake clock; a GET whose
    timeout is shorter raises Timeout after waiting out its timeout, as requests does.
    """

    def __init__(self, responder, clock=None):
        self.responder = responder
        self.clock = clock or FakeClock()
        self.requests = []
        self.post_seconds = None
        self.get_seconds = 0.0

    def _send(self, method, url, headers, body, timeout):
        assert timeout and timeout > 0, "production always passes a positive timeout"
        if method == "POST" and self.post_seconds is not None and timeout < self.post_seconds:
            self.requests.append({"method": method, "url": url, "timed_out": True})
            raise requests.Timeout("read timed out")
        if method == "GET" and self.get_seconds:
            if timeout < self.get_seconds:
                self.clock.now += timeout
                self.requests.append({"method": method, "url": url, "timeout": timeout, "timed_out": True})
                raise requests.Timeout("read timed out")
            self.clock.now += self.get_seconds
        self.requests.append(
            {"method": method, "url": url, "headers": dict(headers or {}), "json": body, "timeout": timeout}
        )
        answer = self.responder(method, url, body)
        if isinstance(answer, BaseException):
            raise answer
        status, payload = answer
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
    clock = session.clock
    return Monid("k", session=session, sleep=clock.sleep, monotonic=clock.monotonic, **kw), session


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


def test_the_default_cap_is_a_quarter_dollar():
    assert Monid("k", session=FakeSession(lambda m, u, b: (200, {}))).cap_usd == 0.25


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


def running(method, url, body):
    if method == "POST":
        return 202, {"runId": "r9", "status": "RUNNING"}
    return 200, {"runId": "r9", "status": "RUNNING"}


def test_poll_gives_up_at_the_deadline():
    client, session = client_for(running)
    with pytest.raises(MonidError, match="did not finish within 120s"):
        client.run("p", "/e", {}, 0.01)
    assert len(session.requests) == 1 + 23
    assert session.clock.now == 120.0


def test_poll_deadline_counts_the_time_each_request_takes():
    client, session = client_for(running)
    session.get_seconds = 30.0
    with pytest.raises(MonidError):
        client.run("p", "/e", {}, 0.01)
    gets = [r for r in session.requests if r["method"] == "GET"]
    assert [r["timeout"] for r in gets] == [115.0, 80.0, 45.0, 10.0]
    assert gets[-1]["timed_out"] is True
    assert session.clock.now == 120.0


def test_sync_run_outlasting_the_read_timeout_is_a_failure_that_counts_as_spent():
    client, session = client_for(lambda m, u, b: (200, completed([])), request_timeout=60)
    session.post_seconds = 90
    with pytest.raises(MonidError):
        client.run("p", "/e", {}, 0.01)
    assert client.spent_usd == pytest.approx(0.01)
    assert session.requests == [
        {"method": "POST", "url": "https://api.monid.ai/v1/run", "timed_out": True}
    ]


def test_a_lost_connection_after_the_post_counts_the_max_cost_as_spent():
    client, session = client_for(lambda m, u, b: requests.ConnectionError("connection reset"))
    with pytest.raises(MonidError, match="ConnectionError"):
        client.run("p", "/e", {}, 0.01)
    assert client.spent_usd == pytest.approx(0.01)
    assert len(session.requests) == 1


def test_a_lost_connection_while_polling_keeps_the_accepted_runs_max_cost_counted():
    def responder(method, url, body):
        if method == "POST":
            return 202, {"runId": "r9", "status": "RUNNING"}
        return requests.ConnectionError("connection reset")

    client, _ = client_for(responder)
    client.spent_usd = 0.001
    with pytest.raises(MonidError):
        client.run("p", "/e", {}, 0.01)
    assert client.spent_usd == pytest.approx(0.011)


def test_an_accepted_run_that_outlasts_polling_keeps_its_max_cost_counted():
    client, _ = client_for(running)
    with pytest.raises(MonidError, match="did not finish"):
        client.run("p", "/e", {}, 0.01)
    assert client.spent_usd == pytest.approx(0.01)


def test_an_accepted_run_counts_its_max_cost_while_it_is_polled():
    seen = []

    def responder(method, url, body):
        if method == "POST":
            return 202, {"runId": "r9", "status": "RUNNING"}
        seen.append(client.spent_usd)
        return 200, completed([{"id": "z"}], cost=0.0004)

    client, _ = client_for(responder)
    client.spent_usd = 0.001
    assert client.run("p", "/e", {}, 0.01) == [{"id": "z"}]
    assert seen == [pytest.approx(0.011)]
    assert client.spent_usd == pytest.approx(0.0014)


@pytest.mark.parametrize(
    "final, spent",
    [
        ({"runId": "r9", "status": "COMPLETED", "output": []}, 0.01),
        ({"runId": "r9", "status": "FAILED", "cost": {"value": 0.0002, "currency": "USD"}}, 0.0002),
        ({"runId": "r9", "status": "FAILED"}, 0.01),
        ({"runId": "r9", "status": "BLOCKED"}, 0.0),
    ],
)
def test_an_accepted_runs_reservation_is_settled_by_its_final_result(final, spent):
    def responder(method, url, body):
        return (202, {"runId": "r9", "status": "RUNNING"}) if method == "POST" else (200, final)

    client, _ = client_for(responder)
    try:
        client.run("p", "/e", {}, 0.01)
    except MonidError:
        pass
    assert client.spent_usd == pytest.approx(spent)


def test_default_timeout_outlasts_a_90_second_sync_search():
    client, session = client_for(lambda m, u, b: (200, completed([{"id": "a"}])))
    session.post_seconds = 90
    assert client.run("p", "/e", {}, 0.01) == [{"id": "a"}]


def test_cap_refuses_before_sending():
    client, session = client_for(lambda m, u, b: (200, completed([])), cap_usd=0.002)
    client.spent_usd = 0.0015
    with pytest.raises(MonidError):
        client.run("p", "/e", {}, 0.001)
    assert session.requests == []


@pytest.mark.parametrize(
    "payload",
    [{}, {"output": None}, {"output": "x"}, {"status": "COMPLETED"}, NOT_JSON],
)
def test_200_with_empty_or_odd_payload_is_a_failure(payload):
    client, _ = client_for(lambda m, u, b: (200, payload))
    with pytest.raises(MonidError):
        client.run("p", "/e", {}, 0.01)


@pytest.mark.parametrize("payload", [NOT_JSON, None, ["r9"], "accepted"])
def test_an_accepted_run_whose_body_cannot_be_read_keeps_its_max_cost_counted(payload):
    client, session = client_for(lambda m, u, b: (202, payload))
    client.spent_usd = 0.001
    with pytest.raises(MonidError, match="HTTP 202"):
        client.run("p", "/e", {}, 0.01)
    assert client.spent_usd == pytest.approx(0.011)
    assert [r["method"] for r in session.requests] == ["POST"]


@pytest.mark.parametrize("status", ["FAILED", "BLOCKED", "TIMED_OUT", "STOPPED"])
def test_non_completed_final_status_is_a_failure(status):
    client, _ = client_for(lambda m, u, b: (200, {"runId": "r", "status": status, "output": []}))
    with pytest.raises(MonidError):
        client.run("p", "/e", {}, 0.01)


def test_a_failed_run_with_a_cost_is_charged_that_cost():
    run = {"runId": "r", "status": "FAILED", "output": None, "cost": {"value": 0.0007, "currency": "USD"}}
    client, _ = client_for(lambda m, u, b: (200, run))
    with pytest.raises(MonidError):
        client.run("p", "/e", {}, 0.01)
    assert client.spent_usd == pytest.approx(0.0007)


def test_a_blocked_run_is_not_charged():
    client, _ = client_for(lambda m, u, b: (200, {"runId": "r", "status": "BLOCKED"}))
    with pytest.raises(MonidError):
        client.run("p", "/e", {}, 0.01)
    assert client.spent_usd == 0.0


def test_http_error_is_a_failure_and_never_echoes_the_key():
    client, _ = client_for(lambda m, u, b: (500, {"code": 500, "message": "boom"}))
    with pytest.raises(MonidError) as exc:
        client.run("p", "/e", {}, 0.01)
    assert str(exc.value) == "p/e HTTP 500: boom"
    assert "Bearer" not in str(exc.value)
    assert client.spent_usd == 0.0


def test_a_provider_error_passed_through_as_the_http_status_is_charged_and_named():
    run = {
        "runId": "r",
        "status": "COMPLETED",
        "output": None,
        "providerResponse": {"httpStatus": 429, "error": "Too Many Requests"},
        "billing": {"reportedCost": {"currency": "USD", "value": 300, "unit": "MICRO_DOLLAR"}},
    }
    client, _ = client_for(lambda m, u, b: (429, run))
    with pytest.raises(MonidError) as exc:
        client.run("p", "/e", {}, 0.01)
    assert str(exc.value) == "p/e HTTP 429: Too Many Requests"
    assert client.spent_usd == pytest.approx(0.0003)


def test_a_long_provider_error_is_cut_to_200_characters_in_the_message():
    run = {
        "runId": "r",
        "status": "COMPLETED",
        "output": None,
        "message": "m" * 1000,
        "providerResponse": {"httpStatus": 503, "error": "e" * 1000},
    }
    client, _ = client_for(lambda m, u, b: (200, run))
    with pytest.raises(MonidError) as exc:
        client.run("p", "/e", {}, 0.01)
    assert str(exc.value) == "p/e provider HTTP 503: " + "m" * 200 + " " + "e" * 200


@pytest.mark.parametrize(
    "billing",
    [
        {"reportedCost": {"currency": "USD", "value": None, "unit": "MICRO_DOLLAR"}},
        {"reportedCost": None},
        {"reportedCost": {"currency": "USD", "value": 300, "unit": None}},
        None,
    ],
)
def test_a_reported_cost_with_no_value_counts_the_max_cost(billing):
    run = {"runId": "r", "status": "COMPLETED", "output": [{"id": "a"}], "billing": billing}
    client, _ = client_for(lambda m, u, b: (200, run))
    assert client.run("p", "/e", {}, 0.01) == [{"id": "a"}]
    assert client.spent_usd == pytest.approx(0.01)


def test_a_non_2xx_run_with_no_reported_cost_is_charged_the_max():
    client, _ = client_for(lambda m, u, b: (500, {"runId": "r", "status": "FAILED"}))
    with pytest.raises(MonidError):
        client.run("p", "/e", {}, 0.01)
    assert client.spent_usd == pytest.approx(0.01)


def test_a_non_2xx_blocked_run_is_not_charged():
    client, _ = client_for(lambda m, u, b: (402, {"runId": "r", "status": "BLOCKED"}))
    with pytest.raises(MonidError):
        client.run("p", "/e", {}, 0.01)
    assert client.spent_usd == 0.0


@pytest.mark.parametrize("provider_status", [404, 503, "500"])
def test_a_completed_run_whose_provider_failed_is_a_failure(provider_status):
    run = completed([{"id": "a"}])
    run["providerResponse"] = {"httpStatus": provider_status}
    client, _ = client_for(lambda m, u, b: (200, run))
    with pytest.raises(MonidError, match="provider HTTP"):
        client.run("p", "/e", {}, 0.01)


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
    assert result["failures"] == ["search ECNL: MonidError"]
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


def test_sweep_sends_the_pinned_routes():
    client, session = client_for(sweep_responder())
    collect.sweep(client, ["youthsoccer"], ["ECNL"])
    sent = [
        (r["json"]["provider"], r["json"]["endpoint"], r["json"]["maxCost"], r["json"]["input"]["body"])
        for r in session.requests
    ]
    assert sent == [
        ("anyapi", "/reddit.subreddit_posts", 0.002, {"subreddit": "youthsoccer", "sort": "hot", "limit": 25}),
        ("anyapi", "/reddit.subreddit_posts", 0.002, {"subreddit": "youthsoccer", "sort": "new", "limit": 25}),
        (
            "crawl4ai",
            "/reddit/search",
            0.01,
            {"query": "ECNL", "t": "week", "sort": "relevance", "details": True, "limit": 25},
        ),
    ]


def test_a_topic_sweep_searches_the_last_month():
    client, session = client_for(sweep_responder())
    result = collect.sweep(client, (), ("travel ball",), window="month")
    assert session.requests[0]["json"]["input"]["body"] == {
        "query": "travel ball",
        "t": "month",
        "sort": "relevance",
        "details": True,
        "limit": 25,
    }
    assert result["total_calls"] == 1 and result["failed_calls"] == 0


def test_sweep_counts_every_job_the_cap_skips():
    client, session = client_for(sweep_responder(), cap_usd=0.0)
    result = collect.sweep(client, ["youthsoccer"], ["ECNL", "NPL soccer"])
    assert session.requests == []
    assert result["posts"] == []
    assert result["total_calls"] == 4
    assert result["failed_calls"] == 4
    assert result["failures"] == [
        "youthsoccer hot: skipped, spend cap reached",
        "youthsoccer new: skipped, spend cap reached",
        "search ECNL: skipped, spend cap reached",
        "search NPL soccer: skipped, spend cap reached",
    ]


def test_the_cap_is_reached_through_the_costs_already_reported():
    def responder(method, url, body):
        return 200, completed({"data": {"posts": [listing_post("a")]}}, cost=0.001)

    client, session = client_for(responder, cap_usd=0.011)
    result = collect.sweep(client, ["youthsoccer"], ["ECNL", "NPL soccer"])
    assert [r["json"]["endpoint"] for r in session.requests] == ["/reddit.subreddit_posts"] * 2
    assert client.spent_usd == pytest.approx(0.002)
    assert result["total_calls"] == 4
    assert result["failed_calls"] == 2
    assert result["failures"] == [
        "search ECNL: skipped, spend cap reached",
        "search NPL soccer: skipped, spend cap reached",
    ]


def test_the_first_call_the_cap_refuses_ends_the_sweep_even_if_a_later_one_would_fit():
    class CapsTheSecondCall:
        """A client whose cap refuses the second call only; nothing after it may be sent."""

        def __init__(self):
            self.sent = []

        def run(self, provider, endpoint, body, max_cost, path=()):
            if len(self.sent) == 1:
                self.sent.append(None)
                raise MonidCapError("spend cap would be passed")
            self.sent.append(body)
            return [listing_post("a")]

    client = CapsTheSecondCall()
    result = collect.sweep(client, ["youthsoccer", "SoccerCoachResources"], [])
    assert len(client.sent) == 2
    assert result["failures"] == [
        "youthsoccer new: skipped, spend cap reached",
        "SoccerCoachResources hot: skipped, spend cap reached",
        "SoccerCoachResources new: skipped, spend cap reached",
    ]
    assert (result["total_calls"], result["failed_calls"]) == (4, 3)


def test_each_broken_call_counts_once_and_the_sweep_goes_on():
    def responder(method, url, body):
        inp = body["input"]["body"]
        if inp.get("sort") == "hot":
            return requests.ConnectionError("connection reset")
        if inp.get("sort") == "new":
            return 200, NOT_JSON
        if inp["query"] == "ECNL":
            run = completed({"rows": [search_row("x")]})
            run["providerResponse"] = {"httpStatus": 503}
            return 200, run
        return 200, completed({"rows": [search_row("d")]})

    client, session = client_for(responder)
    result = collect.sweep(client, ["youthsoccer"], ["ECNL", "NPL soccer"])
    assert len(session.requests) == 4
    assert result["total_calls"] == 4
    assert result["failed_calls"] == 3
    assert result["failures"] == [
        "youthsoccer hot: MonidError", "youthsoccer new: MonidError", "search ECNL: MonidError"
    ]
    assert [p["id"] for p in result["posts"]] == ["d"]
    assert client.spent_usd == pytest.approx(0.002 + 0.0003 + 0.0003)


def test_a_listing_with_no_usable_posts_fails_but_an_empty_search_does_not():
    def responder(method, url, body):
        inp = body["input"]["body"]
        if inp.get("sort") == "hot":
            return 200, completed({"data": {"posts": []}})
        if inp.get("sort") == "new":
            return 200, completed({"data": {"posts": [{"id": None}, {"title": "x"}, "junk"]}})
        if inp["query"] == "ECNL":
            return 200, completed({"rows": []})
        return 200, completed({"rows": [{"id": ""}, {"id": True}]})

    client, _ = client_for(responder)
    result = collect.sweep(client, ["youthsoccer"], ["ECNL", "NPL soccer"])
    assert result["posts"] == []
    assert result["total_calls"] == 4
    assert result["failures"] == [
        "youthsoccer hot: no usable posts",
        "youthsoccer new: no usable posts",
        "search NPL soccer: no usable posts",
    ]
    assert result["failed_calls"] == 3


def test_odd_ids_and_subreddits_are_coerced_or_skipped_inside_the_call():
    def responder(method, url, body):
        if body["endpoint"] == collect.LISTING_ENDPOINT:
            posts = [
                {**listing_post("a"), "id": 123, "subreddit": 7},
                {**listing_post("b"), "id": ["unhashable"]},
                {**listing_post("c"), "id": {"nested": 1}},
            ]
            return 200, completed({"data": {"posts": posts}})
        return 200, completed({"rows": [{**search_row("d"), "subreddit": None}]})

    client, _ = client_for(responder)
    result = collect.sweep(client, ["youthsoccer"], ["ECNL"])
    by_id = {p["id"]: p for p in result["posts"]}
    assert sorted(by_id) == ["123", "d"]
    assert by_id["123"]["subreddit"] == "7"
    assert by_id["d"]["subreddit"] == ""
    assert result["failed_calls"] == 0


def test_sweep_refuses_bootroom_as_a_subreddit():
    client, _ = client_for(sweep_responder())
    with pytest.raises(ValueError):
        collect.sweep(client, ["bootroom"], [])


def refuse_monid(*args, **kwargs):
    raise AssertionError("Monid must not be constructed")


def test_collect_refuses_out_dir_inside_repo(monkeypatch, capsys):
    monkeypatch.setenv("MONID_API_KEY", "inert-test-key")
    monkeypatch.setattr(collect, "load_dotenv", lambda *a, **k: None)
    monkeypatch.setattr(collect, "Monid", refuse_monid)
    inside = collect.REPO_ROOT / "reddit_pulse_out"
    with pytest.raises(SystemExit) as exc:
        collect.main(["--out", str(inside)])
    assert exc.value.code == 2
    assert capsys.readouterr().err == "--out must be outside any git work tree\n"
    assert not inside.exists()


def test_inside_repo_refuses_a_path_inside_another_git_work_tree(tmp_path):
    other = tmp_path / "other"
    other.mkdir()
    subprocess.run(["git", "init", "-q", str(other)], check=True)
    assert collect.inside_repo(other / "nested" / "out") is True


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


@pytest.fixture
def fake_monid(monkeypatch):
    session = FakeSession(sweep_responder())
    caps = []
    monkeypatch.setenv("MONID_API_KEY", "k")
    monkeypatch.setattr(collect, "load_dotenv", lambda *a, **k: None)
    monkeypatch.setattr(collect, "SUBREDDITS", ("youthsoccer",))
    monkeypatch.setattr(collect, "SEARCHES", ("ECNL",))

    def build(key, cap_usd):
        caps.append(cap_usd)
        clock = session.clock
        return Monid(key, cap_usd=cap_usd, session=session, sleep=clock.sleep, monotonic=clock.monotonic)

    monkeypatch.setattr(collect, "Monid", build)
    session.caps = caps
    return session


def test_collect_prints_counts_not_text(fake_monid, tmp_path, capsys):
    titled = sweep_responder()

    def responder(method, url, body):
        status, payload = titled(method, url, body)
        text = json.dumps(payload).replace('"T"', '"Secret Title Words"')
        return status, json.loads(text)

    fake_monid.responder = responder
    collect.main(["--out", str(tmp_path)])
    out = capsys.readouterr()
    saved = json.loads((tmp_path / "collection.json").read_text(encoding="utf-8"))
    assert saved["posts"][0]["title"] == "Secret Title Words"
    assert saved["spend_usd"] == 0.0009
    assert (saved["total_calls"], saved["failed_calls"]) == (3, 0)
    assert fake_monid.caps == [0.25]
    assert "Secret Title Words" not in out.out + out.err
    assert "someone" not in out.out + out.err
    assert out.out == "4 posts, 3 calls, 0 failed, spent $0.0009\n"


def test_collection_is_written_one_field_per_line(fake_monid, tmp_path):
    """The locked-down Monday session can run nothing that parses JSON, so it pages the file with Read."""
    collect.main(["--out", str(tmp_path)])
    text = (tmp_path / "collection.json").read_text(encoding="utf-8")
    assert text.startswith('{\n "posts": [\n  {\n')


def test_collect_topic_writes_topic_json_under_its_own_cap(fake_monid, tmp_path, capsys):
    collect.main(["--out", str(tmp_path), "--topic", "travel ball"])
    saved = json.loads((tmp_path / "topic.json").read_text(encoding="utf-8"))
    assert not (tmp_path / "collection.json").exists()
    assert fake_monid.caps == [0.05]
    assert [r["json"]["input"]["body"]["t"] for r in fake_monid.requests] == ["month"]
    assert [r["json"]["input"]["body"]["query"] for r in fake_monid.requests] == ["travel ball"]
    assert sorted(p["id"] for p in saved["posts"]) == ["c", "d"]
    assert capsys.readouterr().out == "2 posts, 1 calls, 0 failed, spent $0.0003\n"


def test_collect_dry_run_prints_the_plan_and_spends_and_writes_nothing(monkeypatch, tmp_path, capsys):
    out = tmp_path / "fresh"
    monkeypatch.delenv("MONID_API_KEY", raising=False)
    monkeypatch.setattr(collect, "Monid", refuse_monid)
    monkeypatch.setattr(collect, "SUBREDDITS", ("youthsoccer",))
    monkeypatch.setattr(collect, "SEARCHES", ("ECNL",))
    collect.main(["--out", str(out), "--dry-run"])
    assert not out.exists()
    assert capsys.readouterr().out.splitlines() == [
        "would call youthsoccer hot: anyapi /reddit.subreddit_posts, max $0.0020",
        "would call youthsoccer new: anyapi /reddit.subreddit_posts, max $0.0020",
        "would call search ECNL: crawl4ai /reddit/search, max $0.0100",
        f"worst case $0.0140 (cap $0.25); would write {out / 'collection.json'}",
    ]


def test_collect_refuses_a_blank_topic_before_reading_the_key_or_building_a_client(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("MONID_API_KEY", "inert-test-key")
    monkeypatch.setattr(collect, "load_dotenv", lambda *a, **k: pytest.fail("load_dotenv must not be called"))
    monkeypatch.setattr(collect, "Monid", refuse_monid)
    with pytest.raises(SystemExit) as exc:
        collect.main(["--out", str(tmp_path), "--topic", "  "])
    assert exc.value.code == 2
    assert capsys.readouterr().err.splitlines()[-1].endswith("error: --topic must not be blank")
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("extra, name", [([], "collection.json"), (["--topic", "travel ball"], "topic.json")])
def test_collect_writes_its_file_by_rename_so_it_is_never_half_written(fake_monid, monkeypatch, tmp_path, extra, name):
    replaced = []
    real_replace = collect.os.replace

    def replace(src, dst):
        replaced.append((src.name, dst.name, json.loads(src.read_text(encoding="utf-8"))["total_calls"]))
        real_replace(src, dst)

    monkeypatch.setattr(collect.os, "replace", replace)
    collect.main(["--out", str(tmp_path), *extra])
    assert [(src, dst) for src, dst, _ in replaced] == [(name + ".tmp", name)]
    assert sorted(p.name for p in tmp_path.iterdir()) == [name]
