import gzip
import json
from datetime import datetime, timezone

import pytest

from scripts import compare_goal_study as study
from scripts import review_compare_goals as reviewer
from scripts import run_compare_goal_study as runner
from scripts.build_compare_goal_calibration import build


def test_asset_requires_all_groups_and_source_control():
    rows = [
        {"status": "eligible", "age": f"u{age}", "gender": gender, "records": 10, "fixtures": 8, "goals": 32}
        for age in (10, 11, 12, 13, 14, 15, 16, 17, 19)
        for gender in ("Male", "Female")
    ]
    assert build(rows, 180)["ages"]["u10"]["pooled"] == {"games": 16, "goals": 64, "perTeam": 2.0}
    with pytest.raises(ValueError, match="reconcile"):
        build(rows, 181)
    with pytest.raises(ValueError, match="Incomplete"):
        build(rows[:-1], 170)


class FakeArchive:
    def __init__(self, created):
        self.created = created
        self.raw = study.encode({"registration": "reg", "records": [{"day": "2026-12-12", "id": "a"}]})
        self.name = study.digest(self.raw) + ".gz"

    def list(self, day):
        return [{"name": self.name, "created_at": self.created}]

    def read(self, key):
        return gzip.compress(self.raw)


def test_only_verified_pregame_server_archives_count():
    archive = FakeArchive("2026-12-11T23:59:59Z")
    assert set(study.archived(archive, "2026-12-12", "reg")) == {"a"}
    archive.created = "2026-12-12T00:00:00Z"
    assert study.archived(archive, "2026-12-12", "reg") == {}
    archive.raw = json.dumps({"registration": "reg", "records": []}).encode()
    with pytest.raises(ValueError, match="digest"):
        study.archived(archive, "2026-12-12", "reg")


@pytest.mark.parametrize("captured,settled,last,expected",
                         [(0, 0, None, 1), (1, 0, "2026-12-12", 0), (1, 0, "2026-12-08", 1), (1, 1, None, 500)])
def test_pilot_waits_for_verified_settlement(monkeypatch, captured, settled, last, expected):
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 12, 11, tzinfo=timezone.utc)

    class Archive:
        def list(self, prefix):
            return [{"name": "registration.json"}]

        def read(self, key):
            return b"{}"

    monkeypatch.setattr(runner, "datetime", Clock)
    monkeypatch.setattr(runner, "protocol", lambda monitor: {})
    summary = {"captured": captured, "distinct_settled": settled, "last_fixture": last}
    monkeypatch.setattr(runner, "review", lambda db, monitor: summary)
    monkeypatch.setattr(runner, "capture", lambda db, monitor, registration, execute, limit: limit)
    assert runner.run(Archive(), "a" * 64, execute=False)["new_pairs"] == expected


@pytest.mark.parametrize("twin,expected", [(False, 1), (True, 0)])
def test_current_unforecast_same_day_twin_excludes_settlement(monkeypatch, twin, expected):
    day = "2026-11-01"
    source = {"id":"s", "provider_id":"p", "source_url":None, "home_team_master_id":"a", "away_team_master_id":"b"}
    record = {"id":"f", "source":"s", "time":day, "group":"g", "day":day, "snapshot":source,"provider":"p"}
    class Archive:
        url = "unused"
        def read(self, key):
            return b"{}"
        def list(self, prefix):
            return [{"name":day}]
        def rows(self, table, fields, order, **filters):
            if table=="team_ranking_exclusions":
                return []
            if table=="prospective_match_predictions":
                return [{"id":"f","source_game_id":"s","actual_game_id":"s","evaluation_status":"settled",
                         "game_date":day,"evaluation_group_key":"g"}]
            if "game_date" in filters and twin:
                return [source, {**source,"id":"other"}]
            return [{**source,"game_date":day}]
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY","unit")
    monkeypatch.setattr(reviewer,"protocol",lambda monitor:{})
    monkeypatch.setattr(reviewer,"archived",lambda *args:{"f":record})
    monkeypatch.setattr(reviewer,"strict_resolver",lambda client:None)
    monkeypatch.setattr(reviewer,"create_client",lambda *args:None)
    monkeypatch.setattr(reviewer,"canonical",lambda resolver,team:team)
    monkeypatch.setattr(reviewer,"evaluation_group",lambda *args:(None,"g",None))
    assert reviewer.review(Archive(),"monitor")["distinct_settled"]==expected
