"""Evaluate saved goal-study arms against independently verified exact-source results."""

import argparse
import json
import math
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np


def metrics(p, a, b):
    x, y = (p["expectedScore"][k] for k in ("teamA", "teamB"))
    outcome = "team_a" if a > b else "team_b" if b > a else "draw"
    actual = [int(outcome == k) for k in ("team_a", "draw", "team_b")]
    probabilities = [p[k] for k in ("winProbabilityA", "drawProbability", "winProbabilityB")]
    total_error = x + y - a - b
    return {
        "goals_mae": (abs(x - a) + abs(y - b)) / 2,
        "total_bias": total_error,
        "total_mae": abs(total_error),
        "margin_mae": abs(x - y - a + b),
        "exact": int((x, y) == (a, b)),
        "winner": int(p["predictedWinner"] == outcome),
        "log_loss": -math.log(max(1e-15, probabilities[actual.index(1)])),
        "brier": sum((u - v) ** 2 for u, v in zip(probabilities, actual)),
        "draw_bias": probabilities[1] - actual[1],
        "blowout_brier": (p["blowout4PlusProbability"] - int(abs(a - b) >= 4)) ** 2,
        "displayed": x + y,
        "expected": sum(p["expectedGoals"].values()),
        "actual": a + b,
    }


def summarize(cases):
    arms = ("current", "pooled", "ageGender")
    summary = {arm: {k: np.mean([r[arm][k] for r in cases]).item() for k in cases[0][arm]} for arm in arms}
    deltas = {}
    groups = defaultdict(list)
    for i, row in enumerate(cases):
        groups[row["group"]].append(i)
    ns = np.array([len(v) for v in groups.values()])
    draw = np.random.default_rng(20261211).integers(len(ns), size=(2000, len(ns)))
    for first, second in [("pooled", "current"), ("ageGender", "current"), ("ageGender", "pooled")]:
        comparison = {}
        for k in ("goals_mae", "winner", "brier", "log_loss", "blowout_brier"):
            diff = np.array([r[first][k] - r[second][k] for r in cases])
            sums = np.array([diff[idx].sum() for idx in groups.values()])
            boot = sums[draw].sum(axis=1) / ns[draw].sum(axis=1)
            comparison[k] = {
                "difference": diff.mean().item(),
                "interval95": np.quantile(boot, [0.025, 0.975]).tolist() if len(ns) > 1 else None,
            }
        deltas[first + "-" + second] = comparison
    return {"games": len(cases), "groups": len(groups), "metrics": summary, "paired": deltas}


def evaluate(predictions, results):
    cases = []
    seen = set()
    slices = defaultdict(list)
    sources = Counter()
    for line in predictions:
        row = json.loads(line)
        key = row["id"]
        if key in seen:
            raise ValueError("Duplicate forecast")
        seen.add(key)
        if key not in results:
            continue
        a, b = results[key]
        if any(type(v) is not int or v < 0 for v in (a, b)) or not row["group"]:
            raise ValueError("Invalid settlement or group")
        scores = {arm: metrics(p, a, b) for arm, p in row["arms"].items()}
        scores["group"] = row["group"]
        cases.append(scores)
        lookup = row["lookup"]
        slice_key = f"u{lookup['age']}-{lookup['gender']}" if lookup["source"] == "age_gender" else lookup["source"]
        slices[slice_key].append(scores)
        if lookup["source"] == "age_gender" and lookup["age"] in (10, 11, 12):
            slices[f"u10-u12-{lookup['gender']}"].append(scores)
        if row["arms"]["current"]["expectedScore"] != row["arms"]["ageGender"]["expectedScore"]:
            slices["changed_displayed_score"].append(scores)
        sources[(row["baselineSource"], lookup["source"])] += 1
    if not cases:
        raise ValueError("No matched cases")
    return {
        **summarize(cases),
        "unsettled": len(seen) - len(cases),
        "sources": {"/".join(k): v for k, v in sources.items()},
        "slices": {k: summarize(v) for k, v in slices.items()},
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("predictions", type=Path)
    parser.add_argument("results", type=Path, help="JSON mapping baseline forecast ID to verified [home,away] final")
    args = parser.parse_args()
    with args.predictions.open(encoding="utf-8") as forecasts:
        print(
            json.dumps(
                evaluate(forecasts, json.loads(args.results.read_text(encoding="utf-8"))), indent=2, allow_nan=False
            )
        )
