# Compare scoring by age and gender

This private study compares three forecasts on the same upcoming match: the Compare prediction deployed at registration, a refreshed pooled-age baseline, and an age-and-gender baseline. Each candidate changes the starting goals per team and runs the collecting predictor's remaining calculations. The baseline must replay the saved prediction to numerical tolerance and pass the instrumented predictor's exact A/A check.

## Calibration

The training season is August 1, 2025 through July 31, 2026. The December extraction of that season used the recorded results then available; later database corrections can change the counts. Run the read-only query in `scripts/compare_goal_training.sql` to inspect a new extraction. To reproduce the deployed research asset from its frozen aggregate, run:

```sh
python scripts/build_compare_goal_calibration.py data/calibration/compare_goal_training_2025_26.json --source-records 903356 --output frontend/lib/compareGoalCalibration.json
```

The query resolves merged teams, uses the game division or the season's team snapshot, and checks both genders. Ambiguous pair/day records are excluded. Multiple sources require identifiable distinct fixtures within a provider family; the historical extractor recognizes numeric fixture IDs. Legitimate high scores and scoreless draws are included. The freeze retains cohort counts before and after excluding totals above 15. The study asset is bundled as a static import and uses goals per team. Unknown age uses its overall estimate. Mixed matchups and age/gender cells with fewer than 100 training games use the pooled baseline when the age is known.

## Prospective collection

The operational entry point is `python scripts/run_compare_goal_study.py`. The default previews capture; `--execute` stores private server-timestamped forecasts and reads them back. Use the exact registered monitor signature and commit for all runs. The GitHub workflow reads `COMPARE_GOAL_MONITOR_SIGNATURE` and `COMPARE_GOAL_STUDY_REVISION` from repository variables. Disable the latter to stop the hosted job. Source files, weights and policy are bound into the immutable registration. Raw match data and reports belong in the existing private archive bucket.

From December 12 through January 31, capture one pilot game, verify its exact-source settlement, then expand to as many as 500 paired games per run. If a pilot has been due for three days without a verified settlement, retain it and try another. Before release the reviewer reports counts only. It checks the original date, team identities, source, evaluation group, exclusions, other same-day fixtures and the server's pregame object timestamp. The first review on or after February 8 writes an immutable private report and receipt. Existing score, winner and calibration studies keep their registered identities.

## Release decision

The primary measure is displayed-score mean absolute error per team. The frozen policy targets 3,000 distinct settled games and 250 same-age U10–U12 games per gender. The 1,035 exploratory games gave a paired interval approximately 0.044 goals wide for the gender-versus-pooled comparison. Translating that variability to a target difference of 0.02 gives roughly 2,500 games under similar group dependence; 3,000 allows additional variation. The gender subgroup target provides a guardrail and does not establish per-age statistical power.

A release candidate must reduce error against the registered Compare baseline by at least 0.02 goals per team, with a group-bootstrap 95% interval entirely below zero. The gender version must also beat pooled age with its paired interval below zero. The registered maximum regressions are one percentage point in winner accuracy, 0.005 Brier, 0.01 log loss and 0.03 goals per team for either young-gender subgroup. Report total-goal bias, exact scores, margin error, draw calibration and blowout risk alongside those gates. An insufficient sample or inconclusive result retains the current predictor. Any live rollout is a separate Compare-scoped change after review.

## December 14 targeted release

Live Compare uses the frozen age-and-gender scoring rate for same-age U10 boys, U11 boys and U11 girls. The model identifier is `compare_young_goals_v1`. Set `COMPARE_YOUNG_GOALS_ENABLED=false` and redeploy to restore the previous version. The public runtime endpoint reports the serving version and calibration hash. The registered collector requests its original probes at `/api/match-prediction?model=registered-v8`.

Compare Live Monitoring saves both predictions for upcoming games under `released/compare_young_goals_v1/<game date>/<forecast ID>.json` in the private goals archive. Each record includes the original source game ID, input time, cohort and deployment revision. Use the object's server creation time before game day and the exact source settlement when comparing scores. The Monday review archives the settled game and competition counts, per-team error, total-goal bias and winner accuracy for each released group in the same folder under `reviews/`. The February study continues with its original three arms and release criteria.
