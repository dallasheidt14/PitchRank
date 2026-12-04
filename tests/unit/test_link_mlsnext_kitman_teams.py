"""Linking Kitman squads: plan from the report and decisions, write only with --execute, undo safely."""

import csv
import json

import httpx
import pytest
from postgrest.exceptions import APIError

from scripts import link_mlsnext_kitman_teams as link
from src.models import mlsnext_kitman_keys as keys

PROVIDER = "prov-kitman"


class _Result:
    def __init__(self, data, count=None):
        self.data, self.count = data, count


class _In(tuple):
    """An ``in_`` filter's values, told apart from an ``eq`` value that happens to be a tuple."""


class _IsNot(str):
    pass


def _holds(value, wanted):
    if isinstance(wanted, _In):
        return value in wanted
    if isinstance(wanted, _IsNot):
        return value is not {"true": True, "false": False, "null": None}[wanted]
    return value == wanted


class _Query:
    """Builds lazily and records only at execute(); a zero-row .single() raises like postgrest."""

    def __init__(self, db, table):
        self.db, self.table = db, table
        self.op, self.filters, self.payload, self.single_row = "select", [], None, False
        self.columns, self.want_count, self.negated = None, False, False

    def select(self, columns="*", count=None):
        self.columns = None if columns == "*" else [c.strip() for c in columns.split(",")]
        self.want_count = count == "exact"
        return self

    def insert(self, payload):
        self.op, self.payload = "insert", payload
        return self

    def delete(self):
        self.op = "delete"
        return self

    def update(self, payload):
        self.op, self.payload = "update", payload
        return self

    def eq(self, column, value):
        self.filters.append((column, value))
        return self

    def in_(self, column, values):
        if len(values) > 100:
            raise ValueError(f"in_ with {len(values)} values is over the 100-id cap (CLAUDE.md)")
        self.filters.append((column, _In(values)))
        return self

    @property
    def not_(self):
        self.negated = True
        return self

    def is_(self, column, value):
        assert self.negated, "only not_.is_ is modelled"
        self.negated = False
        self.filters.append((column, _IsNot(value)))
        return self

    def limit(self, _n):
        return self

    def single(self):
        self.single_row = True
        return self

    def _matching(self):
        return [r for r in self.db.rows[self.table] if all(_holds(r.get(c), v) for c, v in self.filters)]

    def execute(self):
        self.db.executed.append((self.op, self.table, list(self.filters), self.payload))
        self.db.in_sizes += [len(v) for _, v in self.filters if isinstance(v, _In)]
        if self.op == "insert":
            self.db.rows[self.table].append(dict(self.payload))
            return _Result([self.payload])
        rows = self._matching()
        if self.op == "update":
            for row in rows:
                row.update(self.payload)
            return _Result(rows)
        if self.op == "delete":
            for row in rows:
                self.db.rows[self.table].remove(row)
            return _Result(rows)
        total = len(rows)
        rows = [{c: r.get(c) for c in self.columns} if self.columns else dict(r) for r in rows]
        if self.single_row:
            if len(rows) != 1:
                raise APIError({"code": "PGRST116", "message": "JSON object requested, multiple (or no) rows returned"})
            return _Result(rows[0])
        return _Result(rows, count=total if self.want_count else None)


class _Db:
    def __init__(self, teams=(), aliases=(), games=()):
        self.rows = {"teams": list(teams), "team_alias_map": list(aliases), "games": list(games)}
        self.executed = []
        self.in_sizes = []

    def table(self, name):
        return _Query(self, name)

    def writes(self):
        return [e for e in self.executed if e[0] in ("insert", "delete", "update")]


@pytest.fixture
def alias_calls(monkeypatch):
    calls = []

    def fake_upsert(sb, **kwargs):
        calls.append(kwargs)
        existing = [
            a
            for a in sb.rows["team_alias_map"]
            if a["provider_id"] == kwargs["provider_uuid"] and a["provider_team_id"] == kwargs["provider_team_id"]
        ]
        if existing:
            row = existing[0]
            if row.get("review_status") == "approved" and row["team_id_master"] != kwargs["team_id_master"]:
                return {"action": "conflict"}
            if row.get("review_status") == "approved" and kwargs["confidence"] <= (row.get("match_confidence") or 0):
                return {"action": "skipped_weaker_metadata"}
            row.update(team_id_master=kwargs["team_id_master"], match_method=kwargs["match_method"],
                       match_confidence=kwargs["confidence"], review_status="approved")
            return {"action": "updated"}
        sb.rows["team_alias_map"].append(
            {
                "id": 1000 + len(sb.rows["team_alias_map"]),
                "provider_id": kwargs["provider_uuid"],
                "provider_team_id": kwargs["provider_team_id"],
                "team_id_master": kwargs["team_id_master"],
                "review_status": "approved",
            }
        )
        return {"action": "created"}

    monkeypatch.setattr(link, "upsert_team_alias", fake_upsert)
    return calls


def _live(team_id_master, age_group="u16", gender="Male", deprecated=None):
    return {"team_id_master": team_id_master, "team_name": f"Team {team_id_master}", "age_group": age_group,
            "gender": gender, "is_deprecated": deprecated}


def _squad(sid="10", club="Alpha SC", age="u16", division="HD", suffix=""):
    name = f"{club} U{age[1:]} {division}"
    return {
        "provider_team_id": sid,
        "key": f"{sid}:2026",
        "club_name": club,
        "display_name": f"{name} II" if suffix else name,
        "age_group": age,
        "division": division,
        "suffix": suffix,
        "source": "league",
    }


def _row(sid="10", bucket="confident", candidates="T1", reason=""):
    return {"provider_team_id": sid, "bucket": bucket, "reason": reason, "candidate_ids": candidates,
            "candidate_names": "Name", "candidate_providers": "modular11"}


@pytest.fixture(autouse=True)
def states(monkeypatch):
    monkeypatch.setitem(keys.CLUB_STATES, "Alpha SC", "AZ")
    monkeypatch.delitem(keys.CLUB_STATES, "Stateless FC", raising=False)


def _plan(squads, report, decisions=None):
    return link.plan_links(squads, report, decisions or {})


def test_buckets_become_actions():
    squads = [_squad("1"), _squad("2"), _squad("3"), _squad("4"), _squad("5")]
    report = [_row("1", "confident"), _row("2", "new", ""), _row("3", "review"), _row("4", "linked", "T4"), _row("5", "confident")]
    plan = _plan(squads[:4], report[:4])
    assert [(a.action, a.reason, a.match_method) for a in plan] == [
        ("link", "confident", "fuzzy_auto"),
        ("create", "no match", "direct_id"),
        ("hold", "needs review", ""),
        ("keep", "already linked", ""),
    ]
    assert plan[0].team_id_master == "T1" and plan[0].key == "1:2026"


def test_a_pick_overrides_the_bucket():
    squads, report = [_squad("1"), _squad("2"), _squad("3")], [_row("1", "review"), _row("2", "review"), _row("3", "confident")]
    plan = _plan(squads, report, {"1": "T9", "2": "new", "3": "skip"})
    assert [(a.action, a.team_id_master, a.match_method, a.reason) for a in plan] == [
        ("link", "T9", "manual", "your pick"),
        ("create", "", "direct_id", "your pick: new"),
        ("hold", "", "", "your pick: skip"),
    ]


def test_a_squad_missing_from_the_report_is_held():
    assert _plan([_squad()], [])[0].reason == "not in match report"


def test_a_new_squad_of_a_club_with_no_state_is_held_not_created():
    plan = _plan([_squad(club="Stateless FC")], [_row(bucket="new", candidates="")])
    assert (plan[0].action, plan[0].reason) == ("hold", "club has no state in the club table")


def test_a_picked_new_team_also_needs_a_state():
    plan = _plan([_squad(club="Stateless FC")], [_row(bucket="review")], {"10": "new"})
    assert plan[0].action == "hold"


def test_a_link_does_not_need_a_state():
    assert _plan([_squad(club="Stateless FC")], [_row()])[0].action == "link"


def _create_action(division="HD", state="AZ"):
    return link.LinkAction("10", "10:2026", "create", "", "direct_id", "Alpha SC U16 HD", "Alpha SC", "u16", division, state, "no match")


def _link_action(target="T1", sid="10", age="u16", method="fuzzy_auto", division="HD"):
    return link.LinkAction(sid, f"{sid}:2026", "link", target, method, "Alpha SC U16 HD", "Alpha SC", age, division, "AZ", "confident")


def _apply(db, plan, tmp_path):
    return link.apply_plan(db, PROVIDER, plan, tmp_path / "log.jsonl")


def test_create_writes_the_team_the_alias_and_the_division(alias_calls, tmp_path):
    db = _Db()
    counts, created = _apply(db, [_create_action("AD")], tmp_path)
    assert counts["teams_created"] == 1 and counts["aliases_written"] == 1 and counts["division_unset"] == 0
    team = db.rows["teams"][0]
    assert {k: team[k] for k in ("team_name", "club_name", "age_group", "gender", "state_code", "state", "provider_id", "provider_team_id", "league")} == {
        "team_name": "Alpha SC U16 HD",
        "club_name": "Alpha SC",
        "age_group": "u16",
        "gender": "Male",
        "state_code": "AZ",
        "state": "Arizona",
        "provider_id": PROVIDER,
        "provider_team_id": "10:2026",
        "league": "MLS_NEXT_AD",
    }
    alias = db.rows["team_alias_map"][0]
    assert (alias["provider_team_id"], alias["team_id_master"], alias["division"]) == ("10:2026", team["team_id_master"], "AD")
    assert created == {"10": team["team_id_master"]}
    assert alias_calls[0]["match_method"] == "direct_id" and alias_calls[0]["confidence"] == 1.0


def test_the_league_follows_the_division(alias_calls, tmp_path):
    db = _Db()
    _apply(db, [_create_action("HD")], tmp_path)
    assert db.rows["teams"][0]["league"] == "MLS_NEXT_HD"


def test_a_suffixed_squad_with_no_match_is_created_as_its_own_team(alias_calls, tmp_path, monkeypatch):
    monkeypatch.setitem(keys.CLUB_STATES, "FC Dallas", "TX")
    squad = {**_squad("30", club="FC Dallas", age="u17"), "display_name": "FC Dallas U17 HD II", "suffix": "B"}
    plan = _plan([squad], [_row("30", "new", "")])
    assert [(a.action, a.state_code) for a in plan] == [("create", "TX")]
    db = _Db()
    counts, _ = _apply(db, plan, tmp_path)
    assert counts["teams_created"] == 1
    team = db.rows["teams"][0]
    assert {k: team[k] for k in ("team_name", "club_name", "age_group", "state_code", "distinction")} == {
        "team_name": "FC Dallas U17 HD II",
        "club_name": "FC Dallas",
        "age_group": "u17",
        "state_code": "TX",
        "distinction": "ii|hd",
    }


def test_a_province_code_creates_a_team_without_a_state_name(alias_calls, tmp_path):
    db = _Db()
    _apply(db, [_create_action(state="ON")], tmp_path)
    assert db.rows["teams"][0]["state_code"] == "ON" and "state" not in db.rows["teams"][0]


def test_link_adds_an_alias_to_the_existing_team_and_creates_nothing(alias_calls, tmp_path):
    db = _Db(teams=[_live("T1")])
    counts, _ = _apply(db, [_link_action()], tmp_path)
    assert counts["aliases_written"] == 1 and counts["teams_created"] == 0
    assert [t["team_id_master"] for t in db.rows["teams"]] == ["T1"]
    assert db.rows["team_alias_map"][0]["division"] == "HD"
    assert alias_calls[0]["match_method"] == "fuzzy_auto" and alias_calls[0]["confidence"] == 0.95


@pytest.mark.parametrize(
    "target",
    [_live("T1", age_group="u15"), _live("T1", gender="Female"), _live("T1", deprecated=True)],
)
def test_a_link_to_an_unusable_team_is_rejected(alias_calls, tmp_path, target):
    db = _Db(teams=[target])
    counts, _ = _apply(db, [_link_action()], tmp_path)
    assert counts["links_rejected"] == 1 and db.rows["team_alias_map"] == []


@pytest.mark.parametrize(
    ("listed", "team_age", "linked"),
    [(True, "u15", True), (True, "u16", True), (True, "u14", False), (False, "u15", False)],
    ids=[
        "play-up club one board younger",
        "play-up club own age",
        "play-up club two boards younger",
        "other club one board younger",
    ],
)
def test_only_a_play_up_clubs_squad_links_to_a_team_one_board_younger(
    alias_calls, tmp_path, monkeypatch, listed, team_age, linked
):
    if listed:
        monkeypatch.setitem(keys.PLAY_UP_CLUBS, "Alpha SC", "test")
    else:
        monkeypatch.delitem(keys.PLAY_UP_CLUBS, "Alpha SC", raising=False)
    db = _Db(teams=[_live("T1", age_group=team_age)])
    counts, _ = _apply(db, [_link_action()], tmp_path)
    assert (counts["aliases_written"], counts["links_rejected"]) == ((1, 0) if linked else (0, 1))
    assert [a["team_id_master"] for a in db.rows["team_alias_map"]] == (["T1"] if linked else [])


def test_a_team_stored_with_an_upper_case_age_still_fits_its_squad(alias_calls, tmp_path):
    db = _Db(teams=[_live("T1", age_group="U16")])
    counts, _ = _apply(db, [_link_action()], tmp_path)
    assert (counts["aliases_written"], counts["links_rejected"]) == (1, 0)


def test_a_link_to_a_missing_team_is_rejected(alias_calls, tmp_path):
    counts, _ = _apply(_Db(), [_link_action()], tmp_path)
    assert counts["links_rejected"] == 1


def test_an_approved_alias_is_never_repointed(alias_calls, tmp_path):
    db = _Db(teams=[_live("T1"), _live("T2")],
             aliases=[{"id": 1, "provider_id": PROVIDER, "provider_team_id": "10:2026", "team_id_master": "T2", "review_status": "approved"}])
    counts, _ = _apply(db, [_link_action("T1")], tmp_path)
    assert counts["needs_merge"] == 1 and db.rows["team_alias_map"][0]["team_id_master"] == "T2" and alias_calls == []


def test_a_create_over_an_existing_link_reuses_it(alias_calls, tmp_path):
    db = _Db(teams=[_live("T2")],
             aliases=[{"id": 1, "provider_id": PROVIDER, "provider_team_id": "10:2026", "team_id_master": "T2", "review_status": "approved"}])
    counts, _ = _apply(db, [_create_action()], tmp_path)
    assert counts["already_linked"] == 1 and counts["teams_created"] == 0 and db.writes() == []


def test_a_create_reuses_a_team_an_earlier_run_made(alias_calls, tmp_path):
    db = _Db(teams=[{**_live("T3"), "provider_id": PROVIDER, "provider_team_id": "10:2026"}])
    counts, created = _apply(db, [_create_action()], tmp_path)
    assert counts["teams_reused"] == 1 and counts["teams_created"] == 0 and created == {"10": "T3"}
    assert db.rows["team_alias_map"][0]["team_id_master"] == "T3"


def test_keep_and_hold_write_nothing(alias_calls, tmp_path):
    keep = link.LinkAction("10", "10:2026", "keep", "T1", "", "n", "c", "u16", "HD", "AZ", "already linked")
    hold = link.LinkAction("11", "11:2026", "hold", "", "", "n", "c", "u16", "HD", "AZ", "needs review")
    db = _Db()
    counts, _ = _apply(db, [keep, hold], tmp_path)
    assert (counts["already_linked"], counts["held"]) == (1, 1) and db.writes() == [] and alias_calls == []


def test_an_unchanged_alias_counts_as_unchanged_not_a_conflict(alias_calls, tmp_path):
    alias = {"id": 1, "provider_id": PROVIDER, "provider_team_id": "10:2026", "team_id_master": "T1",
             "review_status": "approved", "match_confidence": 1.0}
    db = _Db(teams=[_live("T1")], aliases=[alias])
    counts, _ = _apply(db, [_link_action()], tmp_path)
    assert counts["unchanged"] == 1 and counts["conflicts"] == 0 and counts["aliases_written"] == 0


def test_a_division_that_does_not_read_back_is_reported(alias_calls, tmp_path, monkeypatch):
    monkeypatch.setattr(link, "_set_division", lambda *a, **k: False)
    counts, _ = _apply(_Db(teams=[_live("T1")]), [_link_action()], tmp_path)
    assert counts["division_unset"] == 1


def test_a_run_refuses_a_key_without_a_season(alias_calls, tmp_path):
    bad = link.LinkAction("10", "10", "link", "T1", "fuzzy_auto", "n", "c", "u16", "HD", "AZ", "confident")
    with pytest.raises(SystemExit, match="not season-keyed"):
        _apply(_Db(teams=[_live("T1")]), [bad], tmp_path)


def test_undo_removes_what_the_run_created_and_keeps_teams_with_games(alias_calls, tmp_path):
    db = _Db()
    _, created = _apply(db, [_create_action(), link.LinkAction("11", "11:2026", "create", "", "direct_id", "n2", "Alpha SC", "u16", "HD", "AZ", "no match")], tmp_path)
    keep_id = created["11"]
    db.rows["games"].append({"home_team_master_id": keep_id, "away_team_master_id": "X"})
    counts = link.undo(db, PROVIDER, tmp_path / "log.jsonl")
    assert counts == {"aliases_removed": 2, "aliases_restored": 0, "names_restored": 0, "teams_removed": 1, "teams_refused": 1}
    assert [t["team_id_master"] for t in db.rows["teams"]] == [keep_id]


def test_undo_restores_an_alias_the_run_overwrote(alias_calls, tmp_path):
    old = {"id": 1, "provider_id": PROVIDER, "provider_team_id": "10:2026", "team_id_master": "T1",
           "review_status": "approved", "match_method": "fuzzy_auto", "match_confidence": 0.5, "division": None}
    db = _Db(teams=[_live("T1")], aliases=[dict(old)])
    _apply(db, [_link_action(method="manual")], tmp_path)
    assert db.rows["team_alias_map"][0]["match_method"] == "manual"
    counts = link.undo(db, PROVIDER, tmp_path / "log.jsonl")
    assert counts["aliases_restored"] == 1
    assert db.rows["team_alias_map"][0]["match_method"] == "fuzzy_auto" and db.rows["team_alias_map"][0]["division"] is None


def _write(path, columns, rows):
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns)
        writer.writeheader()
        writer.writerows(rows)


def _inputs(tmp_path, squads, report):
    _write(tmp_path / "squads.csv", list(squads[0]), squads)
    _write(tmp_path / "match_report.csv", list(report[0]), report)


def test_a_dry_run_opens_no_client_and_writes_the_plan_and_handback(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(link, "_new_client", lambda: (_ for _ in ()).throw(AssertionError("dry run must not connect")))
    _inputs(tmp_path, [_squad("1"), _squad("2"), _squad("3", club="Stateless FC"), _squad("4")],
            [_row("1"), _row("2", "review", "T1|T2"), _row("3", "new", ""), _row("4", "new", "")])
    assert link.main(["--in-dir", str(tmp_path)]) == 0
    assert "DRY RUN" in capsys.readouterr().out
    plan = list(csv.DictReader((tmp_path / "link_plan.csv").open(encoding="utf-8")))
    assert [p["action"] for p in plan] == ["link", "hold", "hold", "create"]
    handback = list(csv.DictReader((tmp_path / "handback.csv").open(encoding="utf-8")))
    assert [(h["provider_team_id"], h["status"]) for h in handback] == [
        ("2", "needs review"),
        ("3", "needs state"),
        ("4", "would create"),
    ]
    assert (tmp_path / "handback_legend.txt").read_text(encoding="utf-8").startswith("How to fill in handback.csv")
    assert not list(tmp_path.glob("link_log_*"))


def test_squads_and_report_must_list_the_same_squads(tmp_path):
    _inputs(tmp_path, [_squad("1"), _squad("2")], [_row("1")])
    with pytest.raises(SystemExit, match="list different squads"):
        link.main(["--in-dir", str(tmp_path)])


def test_the_handback_shows_candidate_providers(tmp_path):
    plan = [link.LinkAction("2", "2:2026", "hold", "", "", "n", "c", "u16", "HD", "AZ", "needs review")]
    report = [{"provider_team_id": "2", "candidate_ids": "G1|G2", "candidate_names": "A|B", "candidate_providers": "gotsport|"}]
    link.write_handback(tmp_path / "handback.csv", plan, report, {})
    assert list(csv.DictReader((tmp_path / "handback.csv").open(encoding="utf-8")))[0]["candidates"] == "A (G1, gotsport) | B (G2)"


@pytest.mark.parametrize(("listed", "status"), [(True, "needs review: plays a year up"), (False, "needs review")])
def test_the_handback_marks_a_review_squad_whose_club_plays_up(tmp_path, monkeypatch, listed, status):
    if listed:
        monkeypatch.setitem(keys.PLAY_UP_CLUBS, "Alpha SC", "test")
    else:
        monkeypatch.delitem(keys.PLAY_UP_CLUBS, "Alpha SC", raising=False)
    plan = _plan([_squad("1"), _squad("2", club="Stateless FC")], [_row("1", "review", "T1|T2"), _row("2", "new", "")])
    link.write_handback(tmp_path / "handback.csv", plan, [], {})
    handback = list(csv.DictReader((tmp_path / "handback.csv").open(encoding="utf-8")))
    assert [(h["provider_team_id"], h["status"]) for h in handback] == [("1", status), ("2", "needs state")]
    legend = (tmp_path / "handback_legend.txt").read_text(encoding="utf-8")
    assert "'needs review: plays a year up' marks a club in config/mlsnext_kitman_play_up_clubs.json" in legend


def test_the_log_is_json_lines(alias_calls, tmp_path):
    _apply(_Db(), [_create_action()], tmp_path)
    kinds = [json.loads(line)["kind"] for line in (tmp_path / "log.jsonl").read_text(encoding="utf-8").splitlines()]
    assert kinds == ["team", "alias"]


def test_undo_leaves_an_alias_a_merge_moved_since_the_run(alias_calls, tmp_path):
    db = _Db(teams=[_live("T1"), _live("T2")])
    _apply(db, [_link_action("T1")], tmp_path)
    db.rows["team_alias_map"][0]["team_id_master"] = "T2"
    counts = link.undo(db, PROVIDER, tmp_path / "log.jsonl")
    assert counts["aliases_removed"] == 0
    assert db.rows["team_alias_map"][0]["team_id_master"] == "T2"


def test_undo_does_not_restore_over_an_alias_a_merge_moved_since_the_run(alias_calls, tmp_path):
    old = {"id": 1, "provider_id": PROVIDER, "provider_team_id": "10:2026", "team_id_master": "T1",
           "review_status": "approved", "match_method": "fuzzy_auto", "match_confidence": 0.5, "division": None}
    db = _Db(teams=[_live("T1"), _live("T2")], aliases=[dict(old)])
    _apply(db, [_link_action(method="manual")], tmp_path)
    db.rows["team_alias_map"][0]["team_id_master"] = "T2"
    counts = link.undo(db, PROVIDER, tmp_path / "log.jsonl")
    assert counts["aliases_restored"] == 0
    assert db.rows["team_alias_map"][0]["team_id_master"] == "T2" and db.rows["team_alias_map"][0]["match_method"] == "manual"


def _handback(tmp_path, plan, created, dry_run):
    link.write_handback(tmp_path / "handback.csv", plan, [], created, dry_run=dry_run)
    return list(csv.DictReader((tmp_path / "handback.csv").open(encoding="utf-8")))


def test_the_handback_names_a_created_team_and_a_would_create_team(tmp_path):
    plan = [_create_action()]
    assert [(r["status"], r["pitchrank_team_id"]) for r in _handback(tmp_path, plan, {"10": "T7"}, dry_run=False)] == [
        ("created", "T7")
    ]
    assert [(r["status"], r["pitchrank_team_id"]) for r in _handback(tmp_path, plan, {}, dry_run=True)] == [
        ("would create", "")
    ]


def test_the_handback_defangs_feed_text_a_spreadsheet_would_run(tmp_path):
    plan = [
        link.LinkAction("2", "2:2026", "hold", "", "", "=cmd U16 HD", "=cmd", "u16", "HD", "", "needs review"),
    ]
    report = [{"provider_team_id": "2", "candidate_ids": "G1", "candidate_names": "=other", "candidate_providers": "gotsport"}]
    link.write_handback(tmp_path / "handback.csv", plan, report, {})
    row = list(csv.DictReader((tmp_path / "handback.csv").open(encoding="utf-8")))[0]
    assert (row["team_name"], row["club"]) == ("'=cmd U16 HD", "'=cmd")
    assert row["candidates"].startswith("'=other")


def test_main_executes_a_returned_handback_and_undo_reverses_the_run(alias_calls, tmp_path, monkeypatch, capsys):
    db = _Db(teams=[_live("T1")])
    db.rows["providers"] = [{"id": PROVIDER, "code": "mlsnext_kitman"}]
    monkeypatch.setattr(link, "_new_client", lambda: db)
    _inputs(tmp_path, [_squad("1"), _squad("2"), _squad("3")],
            [_row("1"), _row("2", "review", "T1"), _row("3", "review", "T1")])
    assert link.main(["--in-dir", str(tmp_path)]) == 0
    assert db.writes() == []
    handback = list(csv.DictReader((tmp_path / "handback.csv").open(encoding="utf-8")))
    assert [h["provider_team_id"] for h in handback] == ["2", "3"]
    handback[0]["your_pick"], handback[1]["your_pick"] = "new", "skip"
    decisions = tmp_path / "decisions.csv"
    _write(decisions, list(handback[0]), handback)

    assert link.main(["--in-dir", str(tmp_path), "--decisions", str(decisions), "--execute"]) == 0
    out = capsys.readouterr().out
    assert "teams_created=1" in out and "aliases_written=2" in out and "Undo with:" in out
    keys_written = sorted(a["provider_team_id"] for a in db.rows["team_alias_map"])
    assert keys_written == ["1:2026", "2:2026"]
    created = [t for t in db.rows["teams"] if t.get("provider_team_id") == "2:2026"]
    assert len(created) == 1
    handback_after = list(csv.DictReader((tmp_path / "handback.csv").open(encoding="utf-8")))
    assert [(h["provider_team_id"], h["status"]) for h in handback_after] == [("2", "created"), ("3", "needs review")]
    assert handback_after[0]["pitchrank_team_id"] == created[0]["team_id_master"]

    log = next(tmp_path.glob("link_log_*.jsonl"))
    assert link.main(["--undo", str(log)]) == 0
    assert db.rows["team_alias_map"] == [] and [t["team_id_master"] for t in db.rows["teams"]] == ["T1"]


def test_execute_opens_a_fresh_client_per_chunk_and_sums_the_counts(alias_calls, tmp_path, monkeypatch, capsys):
    db = _Db(teams=[_live("T1"), _live("T2"), _live("T3")])
    db.rows["providers"] = [{"id": PROVIDER, "code": "mlsnext_kitman"}]
    opened = []
    monkeypatch.setattr(link, "_new_client", lambda: opened.append(1) or db)
    monkeypatch.setattr(link, "CHUNK_SIZE", 1)
    _inputs(tmp_path, [_squad("1"), _squad("2"), _squad("3")], [_row("1", candidates="T1"), _row("2", candidates="T2"), _row("3", candidates="T3")])
    assert link.main(["--in-dir", str(tmp_path), "--execute"]) == 0
    assert len(opened) == 3
    assert "aliases_written=3" in capsys.readouterr().out
    assert sorted(a["provider_team_id"] for a in db.rows["team_alias_map"]) == ["1:2026", "2:2026", "3:2026"]


def test_two_squads_picking_the_same_team_are_both_held():
    squads = [_squad("1"), _squad("2"), _squad("3")]
    report = [_row("1", "review", "T1"), _row("2", "review", "T1"), _row("3", "review", "T2")]
    plan = link.plan_links(squads, report, {"1": "T1", "2": "T1", "3": "T2"})
    by_id = {a.provider_team_id: a for a in plan}
    assert (by_id["1"].action, by_id["2"].action) == ("hold", "hold")
    assert by_id["1"].reason == "another squad links to the same team"
    assert (by_id["3"].action, by_id["3"].team_id_master) == ("link", "T2")


def test_a_pick_for_a_team_another_squad_keeps_is_held_and_the_kept_squad_stays():
    squads, report = [_squad("1"), _squad("2")], [_row("1", "linked", "T1"), _row("2", "review", "T1")]
    plan = _plan(squads, report, {"2": "T1"})
    assert [(a.action, a.reason) for a in plan] == [("keep", "already linked"), ("hold", "another squad links to the same team")]


def _team(team_id_master, name, provider="prov-gotsport", age_group="u16", gender="Male", deprecated=False):
    return {**_live(team_id_master, age_group, gender, deprecated), "team_name": name, "provider_id": provider}


def _alias(key, team_id_master, provider=PROVIDER, status="approved"):
    return {"id": key, "provider_id": provider, "provider_team_id": key, "team_id_master": team_id_master, "review_status": status}


def _rename(db, squads, tmp_path):
    return link.rename_linked_teams(db, PROVIDER, squads, tmp_path / "log.jsonl")


def _names(db):
    return {t["team_id_master"]: t["team_name"] for t in db.rows["teams"]}


def _log(tmp_path):
    return [json.loads(line) for line in (tmp_path / "log.jsonl").read_text(encoding="utf-8").splitlines()]


def test_a_linked_team_from_another_provider_takes_its_squads_kitman_name(tmp_path):
    db = _Db(teams=[_team("T1", "NVA MLS Next HG 2013")], aliases=[_alias("10:2026", "T1")])
    counts = _rename(db, [_squad("10")], tmp_path)
    assert counts == {"teams_renamed": 1, "renames_skipped": 0, "renames_failed": 0}
    assert _names(db) == {"T1": "Alpha SC U16 HD"}
    assert _log(tmp_path) == [{"kind": "rename", "team_id_master": "T1", "old": "NVA MLS Next HG 2013", "new": "Alpha SC U16 HD"}]


def test_a_kitman_team_whose_name_went_stale_takes_its_current_name(tmp_path):
    db = _Db(teams=[_team("T1", "Alpha SC U15 HD", provider=PROVIDER)], aliases=[_alias("10:2026", "T1")])
    assert _rename(db, [_squad("10")], tmp_path)["teams_renamed"] == 1
    assert _names(db) == {"T1": "Alpha SC U16 HD"}


@pytest.mark.parametrize(
    "team",
    [
        _team("T1", "Wrong age", age_group="u15"),
        _team("T1", "Wrong gender", gender="Female"),
        _team("T1", "Merged away", deprecated=True),
    ],
    ids=["other-age", "other-gender", "deprecated"],
)
def test_a_team_that_does_not_fit_its_squad_keeps_its_name(tmp_path, team):
    db = _Db(teams=[team], aliases=[_alias("10:2026", "T1")])
    assert _rename(db, [_squad("10")], tmp_path)["teams_renamed"] == 0
    assert _names(db) == {"T1": team["team_name"]}


@pytest.mark.parametrize(
    ("source", "league", "expected"),
    [
        ("event", None, "Dynamos SC U13B SC"),
        ("event", "MLS_NEXT_AD", "Dynamos SC U13B SC"),
        ("league", None, "Alpha SC U16 HD"),
        ("", "MLS_NEXT_HD", "Dynamos SC U13B SC"),
    ],
    ids=["guest", "guest-whose-league-was-filled", "league-squad-blank-league", "blank-source"],
)
def test_only_a_team_carrying_a_league_squad_takes_its_kitman_name(tmp_path, source, league, expected):
    db = _Db(teams=[{**_team("T1", "Dynamos SC U13B SC"), "league": league}], aliases=[_alias("10:2026", "T1")])
    _rename(db, [{**_squad("10"), "source": source}], tmp_path)
    assert _names(db) == {"T1": expected}


@pytest.mark.parametrize(
    ("name", "renamed"),
    [("Alpha SC U15 HD", 0), ("Alpha SC U14 HD", 1), ("SJ 2012s", 1)],
    ids=["already its real age", "rolled over a year", "another provider's name"],
)
def test_a_play_up_team_takes_its_squads_name_at_its_own_age(tmp_path, monkeypatch, name, renamed):
    monkeypatch.setitem(keys.PLAY_UP_CLUBS, "Alpha SC", "test")
    db = _Db(teams=[_team("T1", name, age_group="u15")], aliases=[_alias("10:2026", "T1")])
    assert _rename(db, [_squad("10")], tmp_path)["teams_renamed"] == renamed
    assert _names(db) == {"T1": "Alpha SC U15 HD"}


@pytest.mark.parametrize(
    ("squad_age", "team_age", "name"),
    [("u16", "u16", "Alpha SC U16 HD"), ("u19", "u19", "Alpha SC U19 HD"), ("u19", "u17", "Alpha SC U17 HD")],
    ids=["own age", "own age at u19", "one board below u19"],
)
def test_a_play_up_clubs_team_is_named_by_its_own_age(tmp_path, monkeypatch, squad_age, team_age, name):
    monkeypatch.setitem(keys.PLAY_UP_CLUBS, "Alpha SC", "test")
    db = _Db(teams=[_team("T1", "Old", age_group=team_age)], aliases=[_alias("10:2026", "T1")])
    assert _rename(db, [_squad("10", age=squad_age)], tmp_path)["teams_renamed"] == 1
    assert _names(db) == {"T1": name}


def test_a_play_up_kitman_team_keeps_its_squad_suffix_at_its_own_age(tmp_path, monkeypatch):
    monkeypatch.setitem(keys.PLAY_UP_CLUBS, "Alpha SC", "test")
    db = _Db(teams=[_team("T1", "Old", age_group="u16", provider=PROVIDER)], aliases=[_alias("10:2026", "T1")])
    assert _rename(db, [_squad("10", age="u17", suffix="B")], tmp_path)["teams_renamed"] == 1
    assert _names(db) == {"T1": "Alpha SC U16 HD II"}


@pytest.mark.parametrize(
    "alias",
    [_alias("10:2026", "T1", provider="prov-other"), _alias("10:2026", "T1", status="pending")],
    ids=["another-provider", "not-approved"],
)
def test_only_an_approved_kitman_alias_names_a_team(tmp_path, alias):
    db = _Db(teams=[_team("T1", "Old")], aliases=[alias])
    assert _rename(db, [_squad("10")], tmp_path)["teams_renamed"] == 0
    assert _names(db) == {"T1": "Old"}


def test_a_key_no_squad_in_this_run_carries_does_not_name_a_team():
    plan = link.plan_renames(PROVIDER, [_squad("10")], [_alias("99:2026", "T1")], [_team("T1", "Old")], [])
    assert plan == []


def test_a_team_carrying_two_squads_keeps_its_name(tmp_path):
    db = _Db(teams=[_team("T1", "Old")], aliases=[_alias("10:2026", "T1"), _alias("11:2026", "T1")])
    assert _rename(db, [_squad("10"), _squad("11", suffix="B")], tmp_path)["teams_renamed"] == 0
    assert _names(db) == {"T1": "Old"}


@pytest.mark.parametrize(("provider", "expected"), [("prov-gotsport", "Old"), (PROVIDER, "Alpha SC U17 HD II")])
def test_a_squads_suffix_names_only_a_kitman_team(tmp_path, provider, expected):
    db = _Db(teams=[_team("T1", "Old", provider=provider, age_group="u17")], aliases=[_alias("10:2026", "T1")])
    _rename(db, [_squad("10", age="u17", suffix="B")], tmp_path)
    assert _names(db) == {"T1": expected}


def test_a_name_another_linked_team_holds_is_not_given_twice(tmp_path):
    db = _Db(
        teams=[_team("T1", "Old"), _team("T2", "Alpha SC U16 HD", provider=PROVIDER)],
        aliases=[_alias("10:2026", "T1"), _alias("11:2026", "T2")],
    )
    squads = [_squad("10"), {**_squad("11"), "display_name": "Alpha SC U16 HD"}]
    assert _rename(db, squads, tmp_path)["teams_renamed"] == 0
    assert _names(db) == {"T1": "Old", "T2": "Alpha SC U16 HD"}


def test_two_teams_planned_for_one_name_both_keep_theirs(tmp_path):
    db = _Db(teams=[_team("T1", "Old one"), _team("T2", "Old two")], aliases=[_alias("10:2026", "T1"), _alias("11:2026", "T2")])
    assert _rename(db, [_squad("10"), _squad("11")], tmp_path)["teams_renamed"] == 0
    assert _names(db) == {"T1": "Old one", "T2": "Old two"}


@pytest.mark.parametrize(
    "holder",
    [_team("T9", "Alpha SC U16 HD"), _team("T9", "Alpha SC U16 HD", provider=PROVIDER)],
    ids=["unlinked", "linked-outside-this-run"],
)
def test_a_name_a_team_outside_this_run_holds_is_not_given(tmp_path, holder):
    aliases = [_alias("10:2026", "T1")] + ([_alias("99:2026", "T9")] if holder["provider_id"] == PROVIDER else [])
    db = _Db(teams=[_team("T1", "Old"), holder], aliases=aliases)
    assert _rename(db, [_squad("10")], tmp_path)["teams_renamed"] == 0
    assert _names(db) == {"T1": "Old", "T9": "Alpha SC U16 HD"}


def test_a_merged_away_team_holding_the_name_does_not_block_it(tmp_path):
    db = _Db(teams=[_team("T1", "Old"), _team("T9", "Alpha SC U16 HD", deprecated=True)], aliases=[_alias("10:2026", "T1")])
    assert _rename(db, [_squad("10")], tmp_path)["teams_renamed"] == 1
    assert _names(db) == {"T1": "Alpha SC U16 HD", "T9": "Alpha SC U16 HD"}


def test_a_merged_away_linked_team_does_not_hold_its_name(tmp_path):
    db = _Db(
        teams=[_team("T1", "Old"), _team("T2", "Alpha SC U16 HD", deprecated=True)],
        aliases=[_alias("10:2026", "T1"), _alias("11:2026", "T2")],
    )
    assert _rename(db, [_squad("10"), _squad("11", club="Beta FC")], tmp_path)["teams_renamed"] == 1
    assert _names(db) == {"T1": "Alpha SC U16 HD", "T2": "Alpha SC U16 HD"}


def test_a_withheld_rename_keeps_its_old_name_taken(tmp_path):
    db = _Db(
        teams=[_team("T9", "Beta FC U16 HD"), _team("T1", "Alpha SC U16 HD"), _team("T3", "Old")],
        aliases=[_alias("10:2026", "T1"), _alias("12:2026", "T3")],
    )
    squads = [_squad("10", club="Beta FC"), _squad("12")]
    assert _rename(db, squads, tmp_path)["teams_renamed"] == 0
    assert _names(db) == {"T9": "Beta FC U16 HD", "T1": "Alpha SC U16 HD", "T3": "Old"}


def test_a_rename_touches_only_its_own_team(tmp_path):
    db = _Db(teams=[_team("T1", "Old"), _team("T9", "Old")], aliases=[_alias("10:2026", "T1")])
    assert _rename(db, [_squad("10")], tmp_path)["teams_renamed"] == 1
    assert _names(db) == {"T1": "Alpha SC U16 HD", "T9": "Old"}


def test_a_second_run_renames_nothing(tmp_path):
    db = _Db(teams=[_team("T1", "Old")], aliases=[_alias("10:2026", "T1")])
    _rename(db, [_squad("10")], tmp_path)
    assert _rename(db, [_squad("10")], tmp_path) == {"teams_renamed": 0, "renames_skipped": 0, "renames_failed": 0}
    assert len(_log(tmp_path)) == 1


def test_renames_read_in_batches_of_at_most_100(tmp_path):
    teams = [_team(f"T{i}", f"Old {i}") for i in range(250)]
    db = _Db(teams=teams, aliases=[_alias(f"{i}:2026", f"T{i}") for i in range(250)])
    squads = [_squad(str(i), club=f"Club {i}") for i in range(250)]
    assert _rename(db, squads, tmp_path)["teams_renamed"] == 250
    assert _names(db)["T249"] == "Club 249 U16 HD"
    assert max(db.in_sizes) == 100


def test_a_team_renamed_since_it_was_read_is_skipped(tmp_path, monkeypatch):
    db = _Db(teams=[_team("T1", "Renamed meanwhile")], aliases=[_alias("10:2026", "T1")])
    _planned(monkeypatch)
    assert _rename(db, [_squad("10")], tmp_path) == {"teams_renamed": 0, "renames_skipped": 1, "renames_failed": 0}
    assert _names(db) == {"T1": "Renamed meanwhile"}
    assert link.undo(db, PROVIDER, tmp_path / "log.jsonl")["names_restored"] == 0
    assert _names(db) == {"T1": "Renamed meanwhile"}


class _NoWriteQuery(_Query):
    """Answers an update with no rows and changes nothing, as a key with no UPDATE policy does."""

    def execute(self):
        if self.op == "update":
            return _Result([])
        return super().execute()


class _NoWriteDb(_Db):
    def table(self, name):
        return _NoWriteQuery(self, name)


def test_a_rename_that_did_not_take_fails_the_run(tmp_path, monkeypatch, capsys):
    db = _NoWriteDb(teams=[_team("T0", "Unrelated FC"), _team("T1", "Old")], aliases=[_alias("1:2026", "T1")])
    db.rows["providers"] = [{"id": PROVIDER, "code": "mlsnext_kitman"}]
    monkeypatch.setattr(link, "_new_client", lambda: db)
    _inputs(tmp_path, [_squad("1")], [_row("1", "linked", "T1")])
    assert link.main(["--in-dir", str(tmp_path), "--names", "--execute"]) == 1
    assert "renames_failed=1" in capsys.readouterr().out
    assert _names(db) == {"T0": "Unrelated FC", "T1": "Old"}


def test_undo_restores_a_name_and_leaves_one_changed_since(tmp_path):
    db = _Db(teams=[_team("T1", "Old one"), _team("T2", "Old two")],
             aliases=[_alias("10:2026", "T1"), _alias("11:2026", "T2")])
    _rename(db, [_squad("10"), _squad("11", club="Beta FC")], tmp_path)
    db.rows["teams"][1]["team_name"] = "Hand edit"
    counts = link.undo(db, PROVIDER, tmp_path / "log.jsonl")
    assert counts["names_restored"] == 1
    assert _names(db) == {"T1": "Old one", "T2": "Hand edit"}


def test_undo_restores_only_the_renamed_team(tmp_path):
    db = _Db(teams=[_team("T1", "Old")], aliases=[_alias("10:2026", "T1")])
    _rename(db, [_squad("10")], tmp_path)
    db.rows["teams"].append(_team("T9", "Alpha SC U16 HD"))
    assert link.undo(db, PROVIDER, tmp_path / "log.jsonl")["names_restored"] == 1
    assert _names(db) == {"T1": "Old", "T9": "Alpha SC U16 HD"}


def test_undo_walks_successive_renames_back_to_the_first_name(tmp_path):
    db = _Db(teams=[_team("T1", "Third")])
    (tmp_path / "log.jsonl").write_text(
        json.dumps({"kind": "rename", "team_id_master": "T1", "old": "First", "new": "Second"}) + "\n"
        + json.dumps({"kind": "rename", "team_id_master": "T1", "old": "Second", "new": "Third"}) + "\n",
        encoding="utf-8",
    )
    assert link.undo(db, PROVIDER, tmp_path / "log.jsonl")["names_restored"] == 2
    assert _names(db) == {"T1": "First"}


def test_names_follow_the_link_run_and_undo_puts_them_back(alias_calls, tmp_path, monkeypatch, capsys):
    db = _Db(teams=[_team("T1", "Alpha 2010 MLS Next")])
    db.rows["providers"] = [{"id": PROVIDER, "code": "mlsnext_kitman"}]
    monkeypatch.setattr(link, "_new_client", lambda: db)
    _inputs(tmp_path, [_squad("1")], [_row("1", candidates="T1")])
    assert link.main(["--in-dir", str(tmp_path), "--execute"]) == 0
    assert "teams_renamed" not in capsys.readouterr().out
    assert _names(db) == {"T1": "Alpha 2010 MLS Next"}
    writes = len(db.writes())
    assert link.main(["--in-dir", str(tmp_path), "--names"]) == 0
    out = capsys.readouterr().out
    assert "'Alpha 2010 MLS Next' -> 'Alpha SC U16 HD'" in out and "1 renames planned" in out
    assert len(db.writes()) == writes and not list(tmp_path.glob("names_log_*"))
    assert link.main(["--in-dir", str(tmp_path), "--names", "--execute"]) == 0
    assert "teams_renamed=1" in capsys.readouterr().out
    assert _names(db) == {"T1": "Alpha SC U16 HD"}
    assert link.main(["--undo", str(next(tmp_path.glob("names_log_*.jsonl")))]) == 0
    assert _names(db) == {"T1": "Alpha 2010 MLS Next"}


def test_a_team_whose_merged_flag_is_blank_is_live_and_renamed(tmp_path):
    db = _Db(teams=[_team("T1", "Old", deprecated=None)], aliases=[_alias("10:2026", "T1")])
    assert _rename(db, [_squad("10")], tmp_path)["teams_renamed"] == 1
    assert _names(db) == {"T1": "Alpha SC U16 HD"}


def test_names_free_down_a_rollover_chain_in_one_run(tmp_path):
    db = _Db(
        teams=[_team("T1", "Alpha SC U16 HD", provider=PROVIDER, age_group="u17"), _team("T2", "Alpha SC U15 HD", provider=PROVIDER)],
        aliases=[_alias("10:2026", "T1"), _alias("11:2026", "T2")],
    )
    assert _rename(db, [_squad("10", age="u17"), _squad("11")], tmp_path)["teams_renamed"] == 2
    assert _names(db) == {"T1": "Alpha SC U17 HD", "T2": "Alpha SC U16 HD"}


def test_a_merged_away_team_on_a_same_named_squad_does_not_block_the_live_one(tmp_path):
    db = _Db(
        teams=[_team("T1", "Old"), _team("T2", "Alpha SC U16 HD", deprecated=True)],
        aliases=[_alias("10:2026", "T1"), _alias("11:2026", "T2")],
    )
    squads = [_squad("10"), {**_squad("11"), "display_name": "Alpha SC U16 HD"}]
    assert _rename(db, squads, tmp_path)["teams_renamed"] == 1
    assert _names(db) == {"T1": "Alpha SC U16 HD", "T2": "Alpha SC U16 HD"}


def _planned(monkeypatch, old="Old"):
    monkeypatch.setattr(link, "planned_renames", lambda *a: [{"team_id_master": "T1", "old": old, "new": "Alpha SC U16 HD"}])


def test_a_team_merged_since_it_was_read_is_skipped(tmp_path, monkeypatch):
    db = _Db(teams=[_team("T1", "Old", deprecated=True)])
    _planned(monkeypatch)
    assert _rename(db, [_squad("10")], tmp_path) == {"teams_renamed": 0, "renames_skipped": 1, "renames_failed": 0}
    assert _names(db) == {"T1": "Old"}


def test_a_team_deleted_since_it_was_read_is_skipped(tmp_path, monkeypatch):
    _planned(monkeypatch)
    assert _rename(_Db(), [_squad("10")], tmp_path) == {"teams_renamed": 0, "renames_skipped": 1, "renames_failed": 0}


class _LostAnswerQuery(_Query):
    """An update whose answer never arrives: it commits first when ``db.commits`` is set. The read-back
    of the team after it raises ``db.reread_error`` when one is set, as in an outage that lasts."""

    def execute(self):
        if self.op == "select" and self.table == "teams" and self.filters == [("team_id_master", "T1")]:
            if getattr(self.db, "reread_error", None):
                raise self.db.reread_error
        if self.op != "update":
            return super().execute()
        if self.db.commits:
            super().execute()
        raise self.db.error


class _LostAnswerDb(_Db):
    def table(self, name):
        return _LostAnswerQuery(self, name)


def _same_rows(db):
    """A client over ``db``'s rows that answers every request, as the network does once it is back."""
    plain = _Db()
    plain.rows = db.rows
    return plain


@pytest.mark.parametrize(
    "error",
    [httpx.ReadTimeout("read timed out"), APIError({"code": 502, "message": "JSON could not be generated"})],
    ids=["transport", "gateway"],
)
@pytest.mark.parametrize(("commits", "expected"), [(True, "renamed"), (False, "failed")])
def test_a_rename_whose_answer_was_lost_is_settled_by_reading_the_team_back(tmp_path, error, commits, expected):
    db = _LostAnswerDb(teams=[_team("T1", "Old")], aliases=[_alias("10:2026", "T1")])
    db.commits, db.error = commits, error
    counts = _rename(db, [_squad("10")], tmp_path)
    assert counts["teams_renamed" if expected == "renamed" else "renames_failed"] == 1
    assert sum(counts.values()) == 1
    assert link.undo(_same_rows(db), PROVIDER, tmp_path / "log.jsonl")["names_restored"] == (1 if commits else 0)
    assert _names(db) == {"T1": "Old"}


@pytest.mark.parametrize("commits", [True, False])
def test_a_rename_is_logged_before_its_write_so_a_failed_read_back_still_leaves_a_way_back(tmp_path, commits):
    db = _LostAnswerDb(teams=[_team("T1", "Old")], aliases=[_alias("10:2026", "T1")])
    db.commits, db.error, db.reread_error = commits, httpx.ReadTimeout("read timed out"), httpx.ConnectError("down")
    with pytest.raises(httpx.ConnectError):
        _rename(db, [_squad("10")], tmp_path)
    assert _log(tmp_path) == [{"kind": "rename", "team_id_master": "T1", "old": "Old", "new": "Alpha SC U16 HD"}]
    assert link.undo(_same_rows(db), PROVIDER, tmp_path / "log.jsonl")["names_restored"] == (1 if commits else 0)
    assert _names(db) == {"T1": "Old"}


def test_a_name_another_writer_gave_the_team_meanwhile_is_not_counted_as_this_runs(tmp_path, monkeypatch):
    db = _Db(teams=[_team("T1", "Alpha SC U16 HD")], aliases=[_alias("10:2026", "T1")])
    _planned(monkeypatch)
    assert _rename(db, [_squad("10")], tmp_path) == {"teams_renamed": 0, "renames_skipped": 1, "renames_failed": 0}


def test_a_rename_skipped_because_the_team_changed_keeps_the_run_green(tmp_path, monkeypatch, capsys):
    db = _Db(teams=[_team("T1", "Renamed meanwhile")], aliases=[_alias("1:2026", "T1")])
    db.rows["providers"] = [{"id": PROVIDER, "code": "mlsnext_kitman"}]
    monkeypatch.setattr(link, "_new_client", lambda: db)
    _planned(monkeypatch)
    _inputs(tmp_path, [_squad("1")], [_row("1", "linked", "T1")])
    assert link.main(["--in-dir", str(tmp_path), "--names", "--execute"]) == 0
    assert "renames_skipped=1" in capsys.readouterr().out


def _rollover_chain():
    """The younger team comes first, so a write in fetch order would take a name still held."""
    return _Db(
        teams=[_team("T2", "Alpha SC U15 HD", provider=PROVIDER), _team("T1", "Alpha SC U16 HD", provider=PROVIDER, age_group="u17")],
        aliases=[_alias("11:2026", "T2"), _alias("10:2026", "T1")],
    )


def _chain_squads():
    return [_squad("11"), _squad("10", age="u17")]


def test_a_name_is_vacated_before_another_team_takes_it(tmp_path):
    db = _rollover_chain()
    assert _rename(db, _chain_squads(), tmp_path)["teams_renamed"] == 2
    order = [dict(f)["team_id_master"] for op, table, f, _ in db.executed if op == "update"]
    assert order == ["T1", "T2"]
    assert _names(db) == {"T2": "Alpha SC U16 HD", "T1": "Alpha SC U17 HD"}


class _FailT1Query(_Query):
    def execute(self):
        if self.op == "update" and ("team_id_master", "T1") in self.filters:
            return _Result([])
        return super().execute()


class _FailT1Db(_Db):
    def table(self, name):
        return _FailT1Query(self, name)


def test_a_failed_rename_holds_the_next_team_in_its_chain(tmp_path):
    db = _rollover_chain()
    db.__class__ = _FailT1Db
    counts = _rename(db, _chain_squads(), tmp_path)
    assert counts == {"teams_renamed": 0, "renames_skipped": 1, "renames_failed": 1}
    assert _names(db) == {"T2": "Alpha SC U15 HD", "T1": "Alpha SC U16 HD"}


def test_teams_that_would_trade_names_are_held(tmp_path):
    db = _Db(
        teams=[_team("T1", "Beta FC U16 HD", provider=PROVIDER), _team("T2", "Alpha SC U16 HD", provider=PROVIDER)],
        aliases=[_alias("10:2026", "T1"), _alias("11:2026", "T2")],
    )
    squads = [_squad("10"), _squad("11", club="Beta FC")]
    assert _rename(db, squads, tmp_path) == {"teams_renamed": 0, "renames_skipped": 2, "renames_failed": 0}
    assert _names(db) == {"T1": "Beta FC U16 HD", "T2": "Alpha SC U16 HD"}
    assert db.writes() == []


def test_the_preview_reports_teams_that_would_trade_names(tmp_path, monkeypatch, capsys):
    db = _Db(
        teams=[_team("T1", "Beta FC U16 HD", provider=PROVIDER), _team("T2", "Alpha SC U16 HD", provider=PROVIDER)],
        aliases=[_alias("10:2026", "T1"), _alias("11:2026", "T2")],
    )
    db.rows["providers"] = [{"id": PROVIDER, "code": "mlsnext_kitman"}]
    monkeypatch.setattr(link, "_new_client", lambda: db)
    _inputs(tmp_path, [_squad("10"), _squad("11", club="Beta FC")], [_row("10", "linked", "T1"), _row("11", "linked", "T2")])
    assert link.main(["--in-dir", str(tmp_path), "--names"]) == 0
    out = capsys.readouterr().out
    assert "2 renames held" in out and "0 renames planned" in out
