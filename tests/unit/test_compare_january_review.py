from hashlib import sha256
from pathlib import Path

import pytest
import yaml

from scripts import review_compare_january as january


@pytest.mark.parametrize("kind", ["score", "winner"])
def test_workflow_stages_only_the_amendment_before_registered_review(kind):
    root = Path(__file__).resolve().parents[2]
    steps = yaml.safe_load((root / f".github/workflows/compare-{kind}-study.yml").read_text())["jobs"]["capture"]["steps"]
    stage = next(i for i, s in enumerate(steps) if "cp scripts/review_compare_january.py" in s.get("run", ""))
    pinned = next(i for i, s in enumerate(steps) if s.get("with", {}).get("ref") == "${{ steps.study.outputs.revision }}")
    review = next(i for i, s in enumerate(steps) if f'review_compare_january.py" {kind} "$STUDY_SIGNATURE"' in s.get("run", ""))
    assert stage < pinned < review
    assert steps[stage]["if"] == steps[review]["if"] == "env.MODE == 'review'"


@pytest.mark.parametrize("kind,count,interval,brier,expected", [
    ("score", 999, None, 0.3, "insufficient_data"),
    ("score", 1000, None, 0.3, "ready_for_release_review"),
    ("winner", 999, [0.02, 0.08], 0.3, "insufficient_data"),
    ("winner", 1000, [0.02, 0.08], 0.3, "qualified_for_release_review"),
    ("winner", 1000, None, 0.3, "criteria_not_met"),
    ("winner", 1000, [-0.01, 0.1], 0.3, "criteria_not_met"),
    ("winner", 1000, [0.02, 0.08], 0.6, "criteria_not_met"),
])
def test_only_the_sample_gate_changes(monkeypatch, kind, count, interval, brier, expected):
    signature = "a" * 64
    monkeypatch.setitem(january.STUDY_FINGERPRINTS, kind, sha256(signature.encode()).hexdigest())
    report = {"status": "insufficient_data", "paired_matches": count, "groups": 2 if interval else 1,
              "policy": {"minimum_pairs": 1000, "minimum_groups": 20},
              "accuracy_difference_interval_95": interval, "metrics": {
                  "weighted": {"brier": brier, "log_loss": 0.5}, "baseline": {"brier": 0.4, "log_loss": 0.5}}}
    updated = january.amended_report(kind, signature, report)
    assert updated["status"] == expected
    assert updated["groups"] == report["groups"]
    assert updated["registered_policy"]["minimum_groups"] == 20
    assert updated["policy"]["minimum_groups"] is None
    assert updated["policy"]["minimum_pairs"] == 1000
    assert january.amended_report(kind, "b" * 64, report) is report
    sealed = january.amended_report(kind, signature, {"status": "coverage_only"})
    assert sealed["status"] == "coverage_only" and "metrics" not in sealed
