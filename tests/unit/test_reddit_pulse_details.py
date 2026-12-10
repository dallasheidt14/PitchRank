import json
from types import SimpleNamespace

import pytest
import requests

from scripts.reddit_pulse import details
from scripts.reddit_pulse.monid import Monid
from tests.unit.test_reddit_pulse_collect import FakeSession, completed

SHORTLIST = {
    "threads": [
        {"id": "t1", "url": "https://www.reddit.com/r/youthsoccer/comments/t1/x/"},
        {"id": "t2", "url": "https://www.reddit.com/r/youthsoccer/comments/t2/y/"},
    ],
    "subreddits": ["youthsoccer"],
}


def comment(body):
    return {
        "body": body,
        "score": 4,
        "createdUtc": 1796837465,
        "parentId": "t3_t1",
        "author": "someone",
        "authorFullname": "t2_abc",
        "permalink": "/r/youthsoccer/comments/t1/x/c1/",
    }


def responder(method, url, body):
    if body["endpoint"] == "/reddit.post_comments":
        return 200, completed({"data": {"comments": [comment("first")]}})
    return 200, completed({"results": {"rules": [{"shortName": "No self-promotion"}]}})


@pytest.fixture
def env(tmp_path, monkeypatch):
    (tmp_path / "collection.json").write_text(json.dumps({"spend_usd": 0.0009}), encoding="utf-8")
    (tmp_path / "shortlist.json").write_text(json.dumps(SHORTLIST), encoding="utf-8")
    session = FakeSession(responder)
    caps = []

    def build(key, cap_usd):
        caps.append(cap_usd)
        clock = session.clock
        return Monid(key, cap_usd=cap_usd, session=session, sleep=clock.sleep, monotonic=clock.monotonic)

    monkeypatch.setenv("MONID_API_KEY", "k")
    monkeypatch.setattr(details, "load_dotenv", lambda *a, **k: None)
    monkeypatch.setattr(details, "Monid", build)
    return SimpleNamespace(dir=tmp_path, session=session, caps=caps)


def saved(env):
    return json.loads((env.dir / "details.json").read_text(encoding="utf-8"))


def test_details_fetches_comments_and_rules_on_the_pinned_routes(env):
    details.main(["--out", str(env.dir)])
    sent = [
        (r["json"]["provider"], r["json"]["endpoint"], r["json"]["maxCost"], r["json"]["input"]["body"])
        for r in env.session.requests
    ]
    assert sent == [
        (
            "anyapi",
            "/reddit.post_comments",
            0.002,
            {"url": "https://www.reddit.com/r/youthsoccer/comments/t1/x/", "route": "bison"},
        ),
        (
            "anyapi",
            "/reddit.post_comments",
            0.002,
            {"url": "https://www.reddit.com/r/youthsoccer/comments/t2/y/", "route": "bison"},
        ),
        ("everyinfra", "/reddit/subreddit_rules", 0.002, {"subreddit": "youthsoccer"}),
    ]
    assert saved(env)["rules"] == {"youthsoccer": [{"shortName": "No self-promotion"}]}


def test_details_are_written_one_field_per_line(env):
    """The locked-down Monday session can run nothing that parses JSON, so it pages the file with Read."""
    details.main(["--out", str(env.dir)])
    assert (env.dir / "details.json").read_text(encoding="utf-8").startswith('{\n "')


def test_comments_keep_no_usernames(env):
    details.main(["--out", str(env.dir)])
    assert saved(env)["comments"]["t1"] == [
        {"body": "first", "score": 4, "createdUtc": 1796837465, "parentId": "t3_t1"}
    ]


def test_the_cap_is_what_is_left_of_the_week_after_collection_and_earlier_details(env):
    (env.dir / "collection.json").write_text(json.dumps({"spend_usd": 0.244}), encoding="utf-8")
    (env.dir / "details.json").write_text(
        json.dumps({"comments": {}, "rules": {}, "spend_usd": 0.002}), encoding="utf-8"
    )
    details.main(["--out", str(env.dir)])
    assert env.caps == [pytest.approx(0.004)]


def test_a_rerun_fetches_only_what_is_missing_and_adds_up_the_spend(env, capsys):
    earlier = {"comments": {"t1": [{"body": "kept"}]}, "rules": {}, "spend_usd": 0.0003}
    (env.dir / "details.json").write_text(json.dumps(earlier), encoding="utf-8")
    details.main(["--out", str(env.dir)])
    bodies = [r["json"]["input"]["body"] for r in env.session.requests]
    assert bodies == [
        {"url": "https://www.reddit.com/r/youthsoccer/comments/t2/y/", "route": "bison"},
        {"subreddit": "youthsoccer"},
    ]
    result = saved(env)
    assert result["comments"]["t1"] == [{"body": "kept"}]
    assert result["spend_usd"] == 0.0009
    assert (result["total_calls"], result["failed_calls"], result["failures"]) == (3, 0, [])
    assert capsys.readouterr().out == "2 comments threads, 1 rules, 0 failed, spent $0.0009\n"


def test_a_failed_call_is_counted_by_its_label_until_a_rerun_fetches_it(env, capsys):
    def flaky(method, url, body):
        if body["input"]["body"].get("url", "").endswith("/t2/y/"):
            return 500, {"code": 500, "message": "boom"}
        return responder(method, url, body)

    env.session.responder = flaky
    details.main(["--out", str(env.dir)])
    first = saved(env)
    assert (first["total_calls"], first["failed_calls"], first["failures"]) == (3, 1, ["comments t2: MonidError"])
    out = capsys.readouterr()
    assert out.out == "1 comments threads, 1 rules, 1 failed, spent $0.0006\n"
    assert out.err == "failed: comments t2\n"

    env.session.responder = responder
    details.main(["--out", str(env.dir)])
    second = saved(env)
    assert (second["total_calls"], second["failed_calls"], second["failures"]) == (3, 0, [])
    assert second["spend_usd"] == 0.0009


def test_each_call_is_saved_by_rename_so_a_killed_run_keeps_what_it_bought(env, monkeypatch):
    replaced = []
    real_replace = details.os.replace

    def replace(src, dst):
        replaced.append((src.name, dst.name, json.loads(src.read_text(encoding="utf-8"))["comments"]))
        real_replace(src, dst)

    def dies_on_the_second_call(method, url, body):
        if body["input"]["body"].get("url", "").endswith("/t2/y/"):
            raise KeyboardInterrupt
        return responder(method, url, body)

    monkeypatch.setattr(details.os, "replace", replace)
    env.session.responder = dies_on_the_second_call
    with pytest.raises(KeyboardInterrupt):
        details.main(["--out", str(env.dir)])
    assert [(src, dst) for src, dst, _ in replaced] == [("details.json.tmp", "details.json")]
    kept = saved(env)
    assert list(kept["comments"]) == ["t1"]
    assert (kept["total_calls"], kept["failed_calls"]) == (3, 2)
    assert kept["failures"] == ["comments t2", "rules youthsoccer"]
    assert kept["spend_usd"] == 0.0003
    assert not (env.dir / "details.json.tmp").exists()


def test_reaching_the_cap_stops_and_counts_the_rest_as_failed(env, capsys):
    (env.dir / "collection.json").write_text(json.dumps({"spend_usd": 0.2479}), encoding="utf-8")
    details.main(["--out", str(env.dir)])
    result = saved(env)
    assert len(env.session.requests) == 1
    assert (result["failed_calls"], result["failures"]) == (
        2,
        ["comments t2: skipped, spend cap reached", "rules youthsoccer: skipped, spend cap reached"],
    )
    assert capsys.readouterr().err == "weekly spend cap reached\nfailed: comments t2\nfailed: rules youthsoccer\n"


def test_details_refuses_out_dir_inside_repo(monkeypatch, capsys):
    monkeypatch.setattr(details, "Monid", lambda *a, **k: pytest.fail("Monid must not be constructed"))
    with pytest.raises(SystemExit) as exc:
        details.main(["--out", str(details.REPO_ROOT)])
    assert exc.value.code == 2
    assert capsys.readouterr().err == "--out must be outside any git work tree\n"


def test_details_without_a_shortlist_exits_2(env, capsys):
    (env.dir / "shortlist.json").unlink()
    with pytest.raises(SystemExit) as exc:
        details.main(["--out", str(env.dir)])
    assert exc.value.code == 2
    assert env.session.requests == []
    assert "FileNotFoundError" in capsys.readouterr().err


def test_details_dry_run_spends_and_writes_nothing(env, monkeypatch, capsys):
    monkeypatch.setattr(details, "Monid", lambda *a, **k: pytest.fail("Monid must not be constructed"))
    details.main(["--out", str(env.dir), "--dry-run"])
    assert not (env.dir / "details.json").exists()
    assert capsys.readouterr().out == (
        "would fetch comments for 2 threads and rules for 1 subreddits, worst case $0.0060 "
        f"(cap left $0.2491); would write {env.dir / 'details.json'}\n"
    )


def failing_t2(answer):
    def respond(method, url, body):
        if body["input"]["body"].get("url", "").endswith("/t2/y/"):
            return answer
        return responder(method, url, body)

    return respond


@pytest.mark.parametrize(
    "answer, spent, reason",
    [
        (
            (200, {"runId": "r", "status": "COMPLETED", "output": None, "cost": {"value": 0.0005, "currency": "USD"},
                   "providerResponse": {"httpStatus": 503, "error": "Service Unavailable"}}),
            0.0011,
            "MonidError",
        ),
        (requests.Timeout("read timed out"), 0.0026, "MonidTimeout"),
    ],
)
def test_a_charged_failure_adds_its_spend_and_its_reason_to_details_json(env, answer, spent, reason):
    env.session.responder = failing_t2(answer)
    details.main(["--out", str(env.dir)])
    result = saved(env)
    assert result["spend_usd"] == spent
    assert (result["failed_calls"], result["failures"]) == (1, [f"comments t2: {reason}"])


def test_an_empty_shortlist_writes_a_file_with_nothing_missing(env, capsys):
    (env.dir / "shortlist.json").write_text(json.dumps({"threads": [], "subreddits": []}), encoding="utf-8")
    details.main(["--out", str(env.dir)])
    assert env.session.requests == []
    assert saved(env) == {
        "comments": {}, "rules": {}, "spend_usd": 0.0, "total_calls": 0, "failed_calls": 0, "failures": []
    }
    assert capsys.readouterr().out == "0 comments threads, 0 rules, 0 failed, spent $0.0000\n"


@pytest.mark.parametrize(
    "comments",
    [
        [comment("first"), "junk"],
        [{"score": 4, "parentId": "t3_t1"}],
        [{**comment("first"), "body": None}],
        [{**comment("first"), "body": 5}],
        [{**comment("first"), "body": ""}],
        [comment("first"), {**comment("first"), "body": " \n "}],
    ],
)
def test_a_comments_result_without_a_text_body_on_each_comment_stays_missing(env, capsys, comments):
    def respond(method, url, body):
        if body["input"]["body"].get("url", "").endswith("/t2/y/"):
            return 200, completed({"data": {"comments": comments}})
        return responder(method, url, body)

    env.session.responder = respond
    details.main(["--out", str(env.dir)])
    result = saved(env)
    assert list(result["comments"]) == ["t1"]
    assert result["failures"] == ["comments t2: unexpected result shape"]
    assert result["spend_usd"] == 0.0009
    assert capsys.readouterr().err == "failed: comments t2\n"


@pytest.mark.parametrize(
    "rules",
    [
        ["No self-promotion"],
        [{"priority": 1}],
        [{"name": None, "description": 3}],
        [{"name": "No spam"}, {"kind": "all"}],
        [{"name": "  "}],
        [{"name": "", "description": " \n", "shortName": "\t"}],
    ],
)
def test_a_rules_result_without_text_on_each_rule_stays_missing(env, rules):
    def respond(method, url, body):
        if body["endpoint"] == "/reddit/subreddit_rules":
            return 200, completed({"results": {"rules": rules}})
        return responder(method, url, body)

    env.session.responder = respond
    details.main(["--out", str(env.dir)])
    result = saved(env)
    assert result["rules"] == {}
    assert result["failures"] == ["rules youthsoccer: unexpected result shape"]


@pytest.mark.parametrize(
    "rules",
    [
        [],
        [{"name": "No self-promotion", "description": "No links to your own site"}],
        [{"short_name": "Be kind"}],
        [{"description": "Stay on topic"}],
        [{"name": "No spam"}],
        [{"shortName": "Be kind"}],
        [{"name": " ", "description": "Stay on topic"}],
    ],
)
def test_a_rules_result_with_text_on_each_rule_or_no_rules_is_kept(env, rules):
    def respond(method, url, body):
        if body["endpoint"] == "/reddit/subreddit_rules":
            return 200, completed({"results": {"rules": rules}})
        return responder(method, url, body)

    env.session.responder = respond
    details.main(["--out", str(env.dir)])
    result = saved(env)
    assert result["rules"] == {"youthsoccer": rules}
    assert result["failures"] == []


def test_a_thread_with_no_comments_is_kept(env):
    def respond(method, url, body):
        if body["endpoint"] == "/reddit.post_comments":
            return 200, completed({"data": {"comments": []}})
        return responder(method, url, body)

    env.session.responder = respond
    details.main(["--out", str(env.dir)])
    assert saved(env)["comments"] == {"t1": [], "t2": []}


def test_a_rerun_fetches_again_what_an_older_file_stored_that_no_longer_passes_the_checks(env):
    earlier = {
        "comments": {"t1": [{"body": " "}], "t2": "not a list"},
        "rules": {"youthsoccer": [{"shortName": ""}]},
        "spend_usd": 0.0003,
    }
    (env.dir / "details.json").write_text(json.dumps(earlier), encoding="utf-8")
    details.main(["--out", str(env.dir)])
    assert len(env.session.requests) == 3
    result = saved(env)
    assert result["comments"]["t1"] == [{"body": "first", "score": 4, "createdUtc": 1796837465, "parentId": "t3_t1"}]
    assert result["rules"] == {"youthsoccer": [{"shortName": "No self-promotion"}]}
    assert (result["failed_calls"], result["spend_usd"]) == (0, 0.0012)


def test_a_dry_run_counts_a_stored_result_that_no_longer_passes_as_still_to_fetch(env, monkeypatch, capsys):
    earlier = {"comments": {"t1": [{"body": "kept"}], "t2": [{"body": ""}]}, "rules": {}, "spend_usd": 0.0}
    (env.dir / "details.json").write_text(json.dumps(earlier), encoding="utf-8")
    monkeypatch.setattr(details, "Monid", lambda *a, **k: pytest.fail("Monid must not be constructed"))
    details.main(["--out", str(env.dir), "--dry-run"])
    assert capsys.readouterr().out.startswith("would fetch comments for 1 threads and rules for 1 subreddits")
