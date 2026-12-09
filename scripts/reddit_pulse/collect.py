import argparse
import json
import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path

from dotenv import load_dotenv

from scripts.reddit_pulse.monid import Monid, MonidCapError, MonidError
from scripts.reddit_pulse.terms import SEARCHES, SUBREDDITS

REPO_ROOT = Path(__file__).resolve().parents[2]
BLOCKED_SUBREDDITS = {"bootroom"}

# Pinned 2026-12-09 from POST /v1/discover + /v1/inspect: cheapest healthy no-markup routes.
LISTING_PROVIDER, LISTING_ENDPOINT = "anyapi", "/reddit.subreddit_posts"
SEARCH_PROVIDER, SEARCH_ENDPOINT = "crawl4ai", "/reddit/search"
LISTING_MAX_COST_USD = 0.002
SEARCH_MAX_COST_USD = 0.01
PAGE_SIZE = 25


def _epoch(iso):
    try:
        return int(datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp())
    except (AttributeError, ValueError):
        return 0


def _from_listing(raw, source):
    return {
        "id": raw["id"],
        "url": "https://www.reddit.com" + (raw.get("permalink") or ""),
        "subreddit": raw.get("subreddit") or "",
        "title": raw.get("title") or "",
        "text": raw.get("selftext") or "",
        "score": raw.get("score") or 0,
        "comments": raw.get("numComments") or 0,
        "created_utc": raw.get("createdUtc") or 0,
        "source": source,
    }


def _from_search(raw):
    return {
        "id": raw["id"],
        "url": raw.get("url") or "",
        "subreddit": raw.get("subreddit") or "",
        "title": raw.get("title") or "",
        "text": raw.get("text") or "",
        "score": raw.get("score") or 0,
        "comments": raw.get("comments") or 0,
        "created_utc": _epoch(raw.get("created")),
        "source": "search",
    }


def _jobs(subreddits, searches):
    for name in subreddits:
        for sort in ("hot", "new"):
            body = {"subreddit": name, "sort": sort, "limit": PAGE_SIZE}
            yield (
                f"{name} {sort}",
                (LISTING_PROVIDER, LISTING_ENDPOINT, body, LISTING_MAX_COST_USD, ("data", "posts")),
                lambda raw, s=sort: _from_listing(raw, s),
            )
    for query in searches:
        body = {"query": query, "t": "week", "sort": "relevance", "details": True, "limit": PAGE_SIZE}
        yield (
            f"search {query}",
            (SEARCH_PROVIDER, SEARCH_ENDPOINT, body, SEARCH_MAX_COST_USD, ("rows",)),
            _from_search,
        )


def sweep(client, subreddits, searches):
    if any(s.lower() in BLOCKED_SUBREDDITS for s in subreddits):
        raise ValueError("blocked subreddit in sweep list")
    posts = {}
    total = failed = 0
    failures = []
    for label, (provider, endpoint, body, max_cost, path), normalize in _jobs(subreddits, searches):
        total += 1
        try:
            rows = client.run(provider, endpoint, body, max_cost, path=path)
            fresh = [normalize(r) for r in rows if isinstance(r, dict) and r.get("id")]
        except MonidCapError as exc:
            failed += 1
            failures.append(f"{label}: {exc}")
            break
        except (MonidError, KeyError, TypeError) as exc:
            failed += 1
            failures.append(f"{label}: {type(exc).__name__}: {exc}")
            continue
        for post in fresh:
            if post["subreddit"].lower() in BLOCKED_SUBREDDITS:
                continue
            posts.setdefault(post["id"], post)
    return {
        "posts": list(posts.values()),
        "total_calls": total,
        "failed_calls": failed,
        "failures": failures,
    }


def _inside_repo(path):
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


def main(argv=None):
    parser = argparse.ArgumentParser(description="Collect this week's Reddit posts through Monid")
    parser.add_argument("--out", required=True, help="Directory outside the repo")
    args = parser.parse_args(argv)
    out_dir = Path(args.out)
    if _inside_repo(out_dir):
        print("--out must be outside any git work tree", file=sys.stderr)
        raise SystemExit(2)
    load_dotenv(REPO_ROOT / ".env")
    key = os.environ.get("MONID_API_KEY")
    if not key:
        print("MONID_API_KEY is not set", file=sys.stderr)
        raise SystemExit(2)
    client = Monid(key)
    result = sweep(client, SUBREDDITS, SEARCHES)
    result["spend_usd"] = round(client.spent_usd, 6)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "collection.json").write_text(json.dumps(result), encoding="utf-8")
    print(
        f"{len(result['posts'])} posts, {result['total_calls']} calls, "
        f"{result['failed_calls']} failed, spent ${client.spent_usd:.4f}"
    )
    for failure in result["failures"]:
        print(f"failed: {failure.split(':')[0]}", file=sys.stderr)


if __name__ == "__main__":
    main()
