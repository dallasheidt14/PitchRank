"""Fetch comments and subreddit rules for the Reddit Pulse shortlist, inside what is left of the weekly cap.

Usage:
    python -m scripts.reddit_pulse.details --out <tmp>             # -> <tmp>/details.json
    python -m scripts.reddit_pulse.details --out <tmp> --dry-run   # print the planned calls; spend nothing

Reads <tmp>/collection.json (for what collection spent) and <tmp>/shortlist.json
({"threads": [{"id", "url"}], "subreddits": [...]}). Saves <tmp>/details.json after every call, so a
killed run keeps what it bought and a re-run fetches only what is missing. Comment authors are dropped;
a failure names an exception's type, never its message.
"""

import argparse
import json
import os
import sys
from pathlib import Path

from dotenv import load_dotenv

from scripts.reddit_pulse.collect import CAP_SKIPPED, inside_repo
from scripts.reddit_pulse.monid import WEEKLY_CAP_USD, Monid, MonidCapError, MonidError

REPO_ROOT = Path(__file__).resolve().parents[2]
DETAIL_MAX_COST_USD = 0.002
ROUTES = {
    "comments": ("anyapi", "/reddit.post_comments", ("data", "comments")),
    "rules": ("everyinfra", "/reddit/subreddit_rules", ("results", "rules")),
}
COMMENT_KEYS = ("body", "score", "createdUtc", "parentId")
RULE_TEXT_KEYS = ("name", "short_name", "shortName", "description")
UNEXPECTED_SHAPE = "unexpected result shape"


def plan(shortlist):
    """(kind, key, body) for each call the shortlist needs, each once."""
    jobs = {}
    for thread in shortlist["threads"]:
        jobs.setdefault(("comments", str(thread["id"])), {"url": thread["url"], "route": "bison"})
    for name in shortlist["subreddits"]:
        jobs.setdefault(("rules", str(name)), {"subreddit": name})
    return [(kind, key, body) for (kind, key), body in jobs.items()]


def _text(value):
    return isinstance(value, str) and bool(value.strip())


def _usable(kind, rows):
    if not isinstance(rows, list):
        return False
    if kind == "comments":
        return all(isinstance(r, dict) and _text(r.get("body")) for r in rows)
    return all(isinstance(r, dict) and any(_text(r.get(k)) for k in RULE_TEXT_KEYS) for r in rows)


def _keep(kind, rows):
    if kind == "comments":
        return [{k: r.get(k) for k in COMMENT_KEYS} for r in rows]
    return rows


def _tally(found, jobs, reasons):
    """A call counts as failed until its result is stored, so a killed run's file says what is missing."""
    missing = [
        f"{kind} {key}: {reasons[kind, key]}" if (kind, key) in reasons else f"{kind} {key}"
        for kind, key, _ in jobs
        if key not in found[kind]
    ]
    found.update(total_calls=len(jobs), failed_calls=len(missing), failures=missing)


def load(path):
    """An earlier run's file; a stored result that would not pass today's checks is fetched again."""
    found = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    for kind in ROUTES:
        found[kind] = {key: rows for key, rows in found.get(kind, {}).items() if _usable(kind, rows)}
    found.setdefault("spend_usd", 0.0)
    return found


def save(path, found):
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(found, indent=1), encoding="utf-8")
    os.replace(tmp, path)


def fetch(client, jobs, found, saved):
    reasons = {}
    capped = False
    for kind, key, body in jobs:
        if key in found[kind]:
            continue
        if capped:
            reasons[kind, key] = CAP_SKIPPED
            continue
        provider, endpoint, path = ROUTES[kind]
        before = client.spent_usd
        try:
            rows = client.run(provider, endpoint, body, DETAIL_MAX_COST_USD, path=path)
        except MonidCapError:
            print("weekly spend cap reached", file=sys.stderr)
            capped = True
            reasons[kind, key] = CAP_SKIPPED
            continue
        except MonidError as exc:
            reasons[kind, key] = type(exc).__name__
        else:
            if _usable(kind, rows):
                found[kind][key] = _keep(kind, rows)
            else:
                reasons[kind, key] = UNEXPECTED_SHAPE
        found["spend_usd"] = round(found["spend_usd"] + client.spent_usd - before, 6)
        _tally(found, jobs, reasons)
        save(saved, found)
    _tally(found, jobs, reasons)
    save(saved, found)
    return found


def main(argv=None):
    parser = argparse.ArgumentParser(description="Fetch comments and subreddit rules for the Reddit Pulse shortlist")
    parser.add_argument("--out", required=True, help="The temp dir holding collection.json and shortlist.json")
    parser.add_argument("--dry-run", action="store_true", help="Print the planned calls; spend and write nothing")
    args = parser.parse_args(argv)
    out_dir = Path(args.out)
    if inside_repo(out_dir):
        print("--out must be outside any git work tree", file=sys.stderr)
        raise SystemExit(2)
    saved = out_dir / "details.json"
    try:
        collection = json.loads((out_dir / "collection.json").read_text(encoding="utf-8"))
        collection_spend = float(collection["spend_usd"] or 0)
        jobs = plan(json.loads((out_dir / "shortlist.json").read_text(encoding="utf-8")))
        found = load(saved)
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        print(f"collection.json, shortlist.json or details.json is unreadable: {type(exc).__name__}", file=sys.stderr)
        raise SystemExit(2)
    cap_usd = max(WEEKLY_CAP_USD - collection_spend - found["spend_usd"], 0.0)
    if args.dry_run:
        pending = [(kind, key) for kind, key, _ in jobs if key not in found[kind]]
        threads = sum(kind == "comments" for kind, _ in pending)
        print(
            f"would fetch comments for {threads} threads and rules for {len(pending) - threads} subreddits, "
            f"worst case ${len(pending) * DETAIL_MAX_COST_USD:.4f} (cap left ${cap_usd:.4f}); would write {saved}"
        )
        return
    load_dotenv(REPO_ROOT / ".env")
    key = os.environ.get("MONID_API_KEY")
    if not key:
        print("MONID_API_KEY is not set", file=sys.stderr)
        raise SystemExit(2)
    fetch(Monid(key, cap_usd=cap_usd), jobs, found, saved)
    print(
        f"{len(found['comments'])} comments threads, {len(found['rules'])} rules, "
        f"{found['failed_calls']} failed, spent ${found['spend_usd']:.4f}"
    )
    for failure in found["failures"]:
        print(f"failed: {failure.split(':')[0]}", file=sys.stderr)


if __name__ == "__main__":
    main()
