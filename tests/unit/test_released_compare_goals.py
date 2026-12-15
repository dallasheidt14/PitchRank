import json

from scripts.capture_released_compare_goals import FOLDER, VERSION
from scripts.review_released_compare_goals import review


def test_weekly_review_requires_pregame_capture_and_settlement_on_original_source():
    day = "2026-12-19"
    identity = {
        "home_team_master_id": "home",
        "away_team_master_id": "away",
        "provider_id": "provider",
        "source_url": "url",
    }
    candidates = ["valid", "duplicate", "late", "other-source", "corrected"]
    previous = {"expectedScore": {"teamA": 1, "teamB": 1}, "predictedWinner": "draw"}
    released = {"expectedScore": {"teamA": 2, "teamB": 1}, "predictedWinner": "team_a"}

    class Archive:
        def list(self, prefix):
            if prefix == FOLDER:
                return [{"name": day}, {"name": "reviews"}]
            return [
                {"name": k + ".json", "created_at": ("2026-12-19" if k == "late" else "2026-12-18") + "T12:00:00Z"}
                for k in candidates
            ]

        def rows(self, table, fields, order, **filters):
            ids = filters["id"][4:-1].split(",")
            if table == "games":
                return [dict(identity, id=k, home_score=3 if k == "corrected" else 2, away_score=1) for k in ids]
            return [
                {
                    "id": k,
                    "source_game_id": "valid" if k == "duplicate" else k,
                    "actual_game_id": "valid" if k == "duplicate" else "other" if k == "other-source" else k,
                    "actual_home_score": 2,
                    "actual_away_score": 1,
                    "evaluation_group_key": "group",
                }
                for k in ids
            ]

        def read(self, path):
            k = path.split("/")[-1][:-5]
            return json.dumps(
                {
                    "version": VERSION,
                    "snapshot": identity,
                    "record": {
                        "id": k,
                        "source": "valid" if k == "duplicate" else k,
                        "day": day,
                        "inputTime": "2026-12-18T12:00:00Z",
                        "age": 11,
                        "gender": "F",
                        "adjusted": True,
                        "released": released,
                        "previous": previous,
                    },
                }
            ).encode()

    cohorts = review(Archive(), day)["cohorts"]
    assert cohorts["U11-F"] == {
        "settled": 1,
        "competition_groups": 1,
        "released": {"score_error_per_team": 0, "total_goal_bias": 0, "winner_accuracy": 1},
        "previous": {"score_error_per_team": 0.5, "total_goal_bias": -1, "winner_accuracy": 0},
    }
    assert cohorts["U10-M"]["settled"] == cohorts["U11-M"]["settled"] == 0
