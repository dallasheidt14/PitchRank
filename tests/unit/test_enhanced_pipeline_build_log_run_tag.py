"""Each import's build_logs row names the GitHub workflow file and run that started it.

Help Clear Queue and Process Missing Games run the import as a subprocess, which inherits the runner's environment.
"""

import asyncio
from types import SimpleNamespace

import pytest

from src.etl.enhanced_pipeline import EnhancedETLPipeline, ImportMetrics


class _Query:
    def __init__(self, db):
        self.db = db
        self.row = None

    def select(self, *_columns):
        return self

    def eq(self, *_filter):
        return self

    def insert(self, row):
        self.row = row
        return self

    def execute(self):
        if self.row is not None:
            self.db.inserted.append(self.row)
        return SimpleNamespace(data=[])


class _Db:
    def __init__(self):
        self.inserted = []

    def table(self, name):
        assert name == "build_logs"
        return _Query(self)


@pytest.mark.parametrize(
    ("env", "workflow", "run_id"),
    [
        (
            {
                "GITHUB_WORKFLOW_REF": "dallasheidt14/PitchRank/.github/workflows/clear-queue.yml@refs/heads/main",
                "GITHUB_RUN_ID": "20123456789",
            },
            "clear-queue.yml",
            "20123456789",
        ),
        (
            {
                "GITHUB_WORKFLOW_REF": (
                    "dallasheidt14/PitchRank/.github/workflows/process-missing-games.yml@refs/heads/main"
                ),
                "GITHUB_RUN_ID": "20123456790",
            },
            "process-missing-games.yml",
            "20123456790",
        ),
        ({}, None, None),
    ],
    ids=["help clear queue", "process missing games", "run outside GitHub Actions"],
)
def test_build_log_names_the_workflow_and_run(monkeypatch, env, workflow, run_id):
    for key in ("GITHUB_WORKFLOW_REF", "GITHUB_RUN_ID"):
        monkeypatch.delenv(key, raising=False)
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    db = _Db()
    pipeline = EnhancedETLPipeline.__new__(EnhancedETLPipeline)
    pipeline.supabase = db
    pipeline.build_id = "20261211_120000"
    pipeline.provider_id = "provider-uuid"
    pipeline.provider_code = "gotsport"
    pipeline.batch_size = 1000
    pipeline.dry_run = False
    pipeline.metrics = ImportMetrics(games_processed=40, games_accepted=7)

    asyncio.run(pipeline._log_build_metrics())

    assert len(db.inserted) == 1
    assert db.inserted[0]["parameters"] == {
        "provider_code": "gotsport",
        "batch_size": 1000,
        "dry_run": False,
        "github_workflow": workflow,
        "github_run_id": run_id,
    }
    assert db.inserted[0]["records_succeeded"] == 7
