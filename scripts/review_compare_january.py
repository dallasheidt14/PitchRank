"""Apply the December 2 sample-size amendment to the January 11 private reviews."""

import argparse
import hashlib
import json
import logging
import re
import sys
from pathlib import Path

# Match only the approved registrations without publishing private archive locators.
STUDY_FINGERPRINTS = {
    "score": "e1232f76ad2cee9275feea7e32cf507304608722e3c9030f32682ff3fce23027",
    "winner": "f488c595e93751b78a678ed8dcb31a7052eba592c2f58cfcc9d5e76ff235c004",
    "calibration": "b06059c5ca8d6954f285576e7daaf7c4f56a794aa65a11a8a5dd5d0e739a86e1",
}
AMENDMENT = {"approved_on": "2026-12-02", "minimum_settled_matches": 1000, "group_count": "descriptive"}


def has_amendment(kind, signature):
    return bool(signature) and hashlib.sha256(signature.encode()).hexdigest() == STUDY_FINGERPRINTS[kind]


def amended_report(kind, signature, report):
    if not has_amendment(kind, signature):
        return report
    revised = {**report, "review_amendment": AMENDMENT}
    if report["status"] == "coverage_only":
        return revised

    revised["registered_policy"] = report["policy"]
    revised["registered_status"] = report["status"]
    revised["policy"] = {**report["policy"], "minimum_groups": None}
    if kind == "score":
        revised["policy"]["release"] = "review_required; insufficient_pairs_means_no_decision; no_automatic_promotion"
    # The frozen report computes all metrics even when the former group floor was missed.
    if report["status"] == "insufficient_data" and report["paired_matches"] >= AMENDMENT["minimum_settled_matches"]:
        if kind == "score":
            revised["status"] = "ready_for_release_review"
        else:
            interval = report["accuracy_difference_interval_95"]
            metrics = report["metrics"]
            qualifies = interval and interval[0] > 0 and all(
                metrics["weighted"][key] <= metrics["baseline"][key] for key in ("log_loss", "brier")
            )
            revised["status"] = "qualified_for_release_review" if qualifies else "criteria_not_met"
    return revised


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kind", choices=("score", "winner"))
    parser.add_argument("signature")
    parser.add_argument("--registered-root", type=Path, default=Path.cwd())
    parser.add_argument("--execute", action="store_true")
    args = parser.parse_args()
    if not re.fullmatch("[a-f0-9]{64}", args.signature):
        parser.error("Use a registered SHA256 study signature")
    # All data access, release checks, model replay and report preservation come
    # from the registered checkout. Only the amendment comes from this file.
    root = args.registered_root.resolve()
    sys.path.insert(0, str(root))
    sys.dont_write_bytecode = True
    from scripts.settle_prospective_match_predictions import _supabase_client

    logging.getLogger("httpx").setLevel(logging.WARNING)
    client = _supabase_client()
    dry_run = not args.execute
    if args.kind == "score":
        from src.predictions.score_study import source_identity
        from src.predictions.score_study_capture import registered_study
        from src.predictions.score_study_review import preserve_report, review_scores

        manifest = registered_study(client, args.signature)
        if any(manifest[key] != value for key, value in source_identity(root).items()):
            raise ValueError("Review source differs from registered analysis")
        report = review_scores(client, args.signature, dry_run=dry_run)
    else:
        from src.predictions.winner_study import review_winners
        from src.predictions.winner_study_reports import preserve_report

        report = review_winners(client, args.signature, root, dry_run=dry_run)
    report = amended_report(args.kind, args.signature, report)
    receipt = preserve_report(client, args.signature, report, dry_run=dry_run)
    print(json.dumps({"status": report["status"], "review_amendment": report.get("review_amendment"),
                      "private_report": receipt, "production_promotion": False}, indent=2))


if __name__ == "__main__":
    main()
