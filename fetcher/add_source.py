"""Add a news source by giving any web address. The feed is found automatically.

Examples:
  python fetcher/add_source.py https://www.example.com
  python fetcher/add_source.py https://www.example.com/blog --category News
  python fetcher/add_source.py https://example.com --name "Example AI" --category Tools --max-per-run 20

It will:
  1. look for the site's RSS/Atom feed (page <link> tags, then common addresses like /feed),
  2. check the feed works and has recent items,
  3. ask you for a category if you did not give one,
  4. add it to the end of sources.yaml (it refuses duplicates).
"""

from __future__ import annotations

import argparse
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common as c  # noqa: E402

RECENT_DAYS = 90


def newest_date(entries) -> datetime | None:
    dates = [d for d in (c.entry_datetime(e) for e in entries) if d]
    return max(dates) if dates else None


def try_feed(url: str, ua: str) -> dict | None:
    res = c.fetch_feed(url, ua, retries=0)
    if res["ok"] and res["entries"]:
        res["url"] = url
        res["newest"] = newest_date(res["entries"])
        return res
    return None


def discover(url: str, ua: str, verbose: bool = True) -> list[dict]:
    """Return working feeds for a URL, best first."""
    found: list[dict] = []
    tried: set[str] = set()

    def check(candidate: str):
        if candidate in tried:
            return None
        tried.add(candidate)
        r = try_feed(candidate, ua)
        if r:
            found.append(r)
        return r

    # 1. Maybe the address already is a feed.
    try:
        resp = c.http_get(url, ua)
    except Exception as ex:  # noqa: BLE001
        print(f"Could not open {url}: {type(ex).__name__}")
        return []
    if resp.status_code >= 400:
        print(f"The site answered with HTTP {resp.status_code}. Trying common feed addresses anyway...")
    final_url = resp.url or url
    ctype = resp.headers.get("Content-Type", "").lower()
    if any(t in ctype for t in ("xml", "rss", "atom")) or resp.text.lstrip()[:200].lower().startswith(("<?xml", "<rss", "<feed")):
        if check(final_url):
            return found

    # 2. <link rel="alternate"> tags in the page.
    if "html" in ctype:
        links = c.find_feed_links(resp.text, final_url)
        if verbose and links:
            print(f"Found {len(links)} feed link(s) in the page.")
        for link in links:
            check(link)
        if found:
            return found

    # 3. Common feed addresses.
    if verbose:
        print("No feed link in the page; trying common feed addresses...")
    for cand in c.candidate_paths(final_url):
        if check(cand):
            break
    return found


def existing_duplicate(feed_url: str, name: str, sources: list[dict]) -> dict | None:
    key = c.url_key(feed_url)
    for s in sources:
        if c.url_key(s["feed"]) == key or s["name"].strip().lower() == name.strip().lower():
            return s
    return None


def ask_category() -> str:
    if not sys.stdin.isatty():
        print("Please give a category with --category (one of: " + ", ".join(c.CATEGORIES) + ")")
        sys.exit(2)
    print("Which category fits this source?")
    for i, cat in enumerate(c.CATEGORIES, 1):
        print(f"  {i}. {cat}")
    while True:
        ans = input("Type a number: ").strip()
        if ans.isdigit() and 1 <= int(ans) <= len(c.CATEGORIES):
            return c.CATEGORIES[int(ans) - 1]
        print("Please type one of the numbers above.")


def yaml_value(v) -> str:
    return yaml.safe_dump(v, default_flow_style=True, allow_unicode=True, width=1000).strip().removesuffix("...").strip()


def append_source(entry: dict, path: Path = c.SOURCES_PATH) -> None:
    lines = ["", f"- name: {yaml_value(entry['name'])}"]
    for key in ("feed", "site", "category", "enabled", "max_per_run"):
        if key in entry and entry[key] is not None:
            lines.append(f"  {key}: {yaml_value(entry[key])}")
    text = path.read_text(encoding="utf-8")
    if not text.endswith("\n"):
        text += "\n"
    path.write_text(text + "\n".join(lines) + "\n", encoding="utf-8")


def normalise_category(cat: str) -> str:
    for known in c.CATEGORIES:
        if cat.strip().lower() == known.lower():
            return known
    return cat.strip()


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Add a news source to sources.yaml")
    ap.add_argument("url", help="any page of the website, or the feed address itself")
    ap.add_argument("--category", help="one of: " + ", ".join(c.CATEGORIES))
    ap.add_argument("--name", help="display name (default: the feed's own title)")
    ap.add_argument("--max-per-run", type=int, help="limit items taken per update (for very busy feeds)")
    args = ap.parse_args(argv)

    url = args.url.strip()
    if "://" not in url:
        url = "https://" + url
    cfg = c.load_config()
    all_sources = c.load_sources(include_disabled=True)

    print(f"Looking for a feed at {url} ...")
    feeds = discover(url, cfg["user_agent"])
    if not feeds:
        print("\nNo RSS or Atom feed was found for this site, so it can't be added.")
        print("Tip: look for an orange RSS icon or a 'Subscribe' link on the site, and try that address instead.")
        return 1

    cutoff = datetime.now(timezone.utc) - timedelta(days=RECENT_DAYS)
    feeds.sort(key=lambda f: (f["newest"] is not None and f["newest"] >= cutoff, len(f["entries"])), reverse=True)
    feed = feeds[0]
    newest = feed["newest"]
    print(f"Found feed: {feed['url']}")
    print(f"  Title: {feed['title'] or '(none)'}")
    print(f"  Items: {len(feed['entries'])}, newest: {newest.date() if newest else 'unknown'}")
    if newest and newest < cutoff:
        print(f"  Warning: the newest item is older than {RECENT_DAYS} days. The site may not post often.")

    name = (args.name or feed["title"] or urlsplit(url).netloc).strip()
    dup = existing_duplicate(feed["url"], name, all_sources)
    if dup:
        print(f"\nNot added: this is already in sources.yaml as \"{dup['name']}\" ({dup['feed']}).")
        if dup.get("enabled") is False:
            print("It is currently disabled. Set 'enabled: true' for it in sources.yaml to turn it back on.")
        return 1

    category = normalise_category(args.category) if args.category else ask_category()
    site = feed.get("link") or url
    if not str(site).startswith("http"):
        site = url
    entry = {"name": name, "feed": feed["url"], "site": site, "category": category, "enabled": True,
             "max_per_run": args.max_per_run}
    append_source(entry)
    print(f"\nAdded \"{name}\" ({category}) to sources.yaml.")
    if not args.name:
        print("(To use a different display name, edit the 'name:' line at the end of sources.yaml.)")
    print("It will appear on the site after the next update (usually within a few hours once online),")
    print("or run:  python fetcher/fetch_feeds.py")
    return 0


if __name__ == "__main__":
    sys.exit(main())
