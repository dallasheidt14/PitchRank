"""Collect youth-soccer Reddit posts through Monid into a temp dir outside the repo.

Usage:
    python -m scripts.reddit_pulse.collect --out <tmp>                   # weekly sweep -> <tmp>/collection.json
    python -m scripts.reddit_pulse.collect --out <tmp> --topic "<text>"  # one month-long search -> <tmp>/topic.json
    python -m scripts.reddit_pulse.collect --out <tmp> --dry-run         # print the planned calls; spend nothing

Both files hold `posts`, `total_calls`, `failed_calls`, `failures` and `spend_usd`. It prints counts
and the failed calls' labels, never post text.
"""

import argparse
import json
import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path

from dotenv import load_dotenv

from scripts.reddit_pulse.monid import WEEKLY_CAP_USD, Monid, MonidCapError, MonidError
from scripts.reddit_pulse.terms import SEARCHES, SUBREDDITS

REPO_ROOT = Path(__file__).resolve().parents[2]
BLOCKED_SUBREDDITS = {"bootroom"}

# Picked with Monid's POST /v1/discover + /v1/inspect; re-check there before changing a route or its max cost.
LISTING_PROVIDER, LISTING_ENDPOINT = "anyapi", "/reddit.subreddit_posts"
SEARCH_PROVIDER, SEARCH_ENDPOINT = "crawl4ai", "/reddit/search"
LISTING_MAX_COST_USD = 0.002
SEARCH_MAX_COST_USD = 0.01
TOPIC_CAP_USD = 0.05
PAGE_SIZE = 25
CAP_SKIPPED = "skipped, spend cap reached"
NO_USABLE_POSTS = "no usable posts"


def _epoch(iso):
    try:
        return int(datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp())
    except (AttributeError, ValueError):
        return 0


def _has_id(raw):
    value = raw.get("id")
    if isinstance(value, bool):
        return False
    return isinstance(value, int) or (isinstance(value, str) and bool(value.strip()))


def _from_listing(raw, source):
    return {
        "id": str(raw["id"]),
        "url": "https://www.reddit.com" + (raw.get("permalink") or ""),
        "subreddit": str(raw.get("subreddit") or ""),
        "title": raw.get("title") or "",
        "text": raw.get("selftext") or "",
        "score": raw.get("score") or 0,
        "comments": raw.get("numComments") or 0,
        "created_utc": raw.get("createdUtc") or 0,
        "source": source,
    }


def _from_search(raw):
    return {
        "id": str(raw["id"]),
        "url": raw.get("url") or "",
        "subreddit": str(raw.get("subreddit") or ""),
        "title": raw.get("title") or "",
        "text": raw.get("text") or "",
        "score": raw.get("score") or 0,
        "comments": raw.get("comments") or 0,
        "created_utc": _epoch(raw.get("created")),
        "source": "search",
    }


def _jobs(subreddits, searches, window="week"):
    """(label, request, normalize, empty_ok) per call. A listing always has posts; a search may not."""
    for name in subreddits:
        for sort in ("hot", "new"):
            body = {"subreddit": name, "sort": sort, "limit": PAGE_SIZE}
            yield (
                f"{name} {sort}",
                (LISTING_PROVIDER, LISTING_ENDPOINT, body, LISTING_MAX_COST_USD, ("data", "posts")),
                lambda raw, s=sort: _from_listing(raw, s),
                False,
            )
    for query in searches:
        body = {"query": query, "t": window, "sort": "relevance", "details": True, "limit": PAGE_SIZE}
        yield (
            f"search {query}",
            (SEARCH_PROVIDER, SEARCH_ENDPOINT, body, SEARCH_MAX_COST_USD, ("rows",)),
            _from_search,
            True,
        )


def sweep(client, subreddits, searches, window="week"):
    if any(s.lower() in BLOCKED_SUBREDDITS for s in subreddits):
        raise ValueError("blocked subreddit in sweep list")
    jobs = list(_jobs(subreddits, searches, window))
    posts = {}
    failures = []
    capped = False
    for label, (provider, endpoint, body, max_cost, path), normalize, empty_ok in jobs:
        if capped:
            failures.append(f"{label}: {CAP_SKIPPED}")
            continue
        try:
            rows = client.run(provider, endpoint, body, max_cost, path=path)
            fresh = [normalize(r) for r in rows if isinstance(r, dict) and _has_id(r)]
            kept = [p for p in fresh if p["subreddit"].lower() not in BLOCKED_SUBREDDITS]
        except MonidCapError:
            capped = True
            failures.append(f"{label}: {CAP_SKIPPED}")
            continue
        except (MonidError, KeyError, TypeError) as exc:
            # The type only: a provider's error text is untrusted.
            failures.append(f"{label}: {type(exc).__name__}")
            continue
        if not fresh and (rows or not empty_ok):
            failures.append(f"{label}: {NO_USABLE_POSTS}")
            continue
        for post in kept:
            posts.setdefault(post["id"], post)
    return {
        "posts": list(posts.values()),
        "total_calls": len(jobs),
        "failed_calls": len(failures),
        "failures": failures,
    }


def inside_repo(path):
    resolved = path.resolve()
    if resolved == REPO_ROOT or REPO_ROOT in resolved.parents:
        return True
    probe = resolved
    while not probe.exists():
        probe = probe.parent
    try:
        top = subprocess.run(
            ["git", "-C", str(probe), "rev-parse", "--show-toplevel"],
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError:
        return False
    return top.returncode == 0


def _print_plan(jobs, cap_usd, destination):
    worst = 0.0
    for label, (provider, endpoint, _body, max_cost, _path), _normalize, _empty_ok in jobs:
        print(f"would call {label}: {provider} {endpoint}, max ${max_cost:.4f}")
        worst += max_cost
    print(f"worst case ${worst:.4f} (cap ${cap_usd:.2f}); would write {destination}")


def main(argv=None):
    parser = argparse.ArgumentParser(description="Collect this week's Reddit posts through Monid")
    parser.add_argument("--out", required=True, help="Directory outside the repo")
    parser.add_argument("--topic", help="Search one topic over the last month instead of the weekly sweep")
    parser.add_argument("--dry-run", action="store_true", help="Print the planned calls; spend and write nothing")
    args = parser.parse_args(argv)
    if args.topic is not None and not args.topic.strip():
        parser.error("--topic must not be blank")
    out_dir = Path(args.out)
    if inside_repo(out_dir):
        print("--out must be outside any git work tree", file=sys.stderr)
        raise SystemExit(2)
    if args.topic is None:
        subreddits, searches, window, cap_usd, name = SUBREDDITS, SEARCHES, "week", WEEKLY_CAP_USD, "collection.json"
    else:
        subreddits, searches, window, cap_usd, name = (), (args.topic,), "month", TOPIC_CAP_USD, "topic.json"
    if args.dry_run:
        _print_plan(list(_jobs(subreddits, searches, window)), cap_usd, out_dir / name)
        return
    load_dotenv(REPO_ROOT / ".env")
    key = os.environ.get("MONID_API_KEY")
    if not key:
        print("MONID_API_KEY is not set", file=sys.stderr)
        raise SystemExit(2)
    out_dir.mkdir(parents=True, exist_ok=True)
    client = Monid(key, cap_usd=cap_usd)
    result = sweep(client, subreddits, searches, window)
    result["spend_usd"] = round(client.spent_usd, 6)
    saved = out_dir / name
    tmp = saved.with_name(saved.name + ".tmp")
    tmp.write_text(json.dumps(result, indent=1), encoding="utf-8")
    os.replace(tmp, saved)
    print(
        f"{len(result['posts'])} posts, {result['total_calls']} calls, "
        f"{result['failed_calls']} failed, spent ${client.spent_usd:.4f}"
    )
    for failure in result["failures"]:
        print(f"failed: {failure.split(':')[0]}", file=sys.stderr)


if __name__ == "__main__":
    main()
