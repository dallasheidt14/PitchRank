"""A streamed import leaves its whole run's totals in build_logs, not the first batch's."""

import asyncio
import json
import sys

import pytest

from scripts import import_games_enhanced as importer
from src.etl.enhanced_pipeline import ImportMetrics


class _Pipeline:
    """Stands in for EnhancedETLPipeline: cumulative metrics, a build_logs write after batch 1 only."""

    created = []

    def __init__(self, supabase, provider, **_options):
        self.metrics = ImportMetrics()
        self.batches = 0
        self.logged = []
        _Pipeline.created.append(self)

    async def import_games(self, batch):
        new_games = sum(1 for game in batch if game["new"])
        self.metrics.games_processed += len(batch)
        self.metrics.games_accepted += new_games
        self.batches += 1
        if self.batches == 1:
            await self._log_build_metrics()
        return ImportMetrics(games_processed=len(batch), games_accepted=new_games)

    async def _log_build_metrics(self):
        self.logged.append((self.metrics.games_processed, self.metrics.games_accepted))

    def print_modular11_summary(self, metrics):
        pass


@pytest.mark.parametrize(
    ("dry_run", "logged"),
    [([], [(1, 1), (4, 3)]), (["--dry-run"], [(1, 1)])],
    ids=["import", "dry run writes no final row"],
)
def test_the_last_build_log_write_holds_every_batchs_new_games(tmp_path, monkeypatch, dry_run, logged):
    games_file = tmp_path / "games.jsonl"
    games_file.write_text(
        "\n".join(json.dumps({"new": new}) for new in (True, False, True, True)) + "\n", encoding="utf-8"
    )
    monkeypatch.setenv("SUPABASE_URL", "https://example.supabase.co")
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", "test-key")
    monkeypatch.setattr(importer, "create_client", lambda url, key: object())
    monkeypatch.setattr(importer, "EnhancedETLPipeline", _Pipeline)
    monkeypatch.setattr(_Pipeline, "created", [])
    argv = ["import_games_enhanced.py", str(games_file), "gotsport", "--batch-size", "1", "--concurrency", "1"]
    monkeypatch.setattr(sys, "argv", argv + dry_run)

    asyncio.run(importer.main())

    [pipeline] = _Pipeline.created
    assert pipeline.batches == 4
    assert pipeline.logged == logged
