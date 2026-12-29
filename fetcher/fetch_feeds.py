"""Fetch every enabled source, clean and merge the items, and write the site files.

Run:  python fetcher/fetch_feeds.py

Writes:
  site/data/items.json    all headlines (newest first)
  site/data/status.json   last run time and the health of each source
  site/feed.xml           our own combined RSS feed
  site/index.html, about.html, sources.html   (rendered from fetcher/templates)
  site/sitemap.xml, site/robots.txt
"""

from __future__ import annotations

import html
import json
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from email.utils import format_datetime
from pathlib import Path
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common as c  # noqa: E402

TEMPLATES = Path(__file__).resolve().parent / "templates"
WORKERS = 10
NEEDS_ATTENTION_AFTER = 7   # consecutive failed runs
PICTURES_PER_RUN = 200      # article pages to check for a share picture, per run
PICTURES_PER_SITE = 25      # ...and at most this many on any one website
PICTURE_TRIES = 3           # give up on a page after this many temporary failures
VOLATILE_KEYS = {"last_run", "last_checked", "last_success", "seconds", "etag", "last_modified"}


# ---------------------------------------------------------------- file helpers

def read_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def write_if_changed(path: Path, text: str) -> bool:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists() and path.read_text(encoding="utf-8") == text:
        return False
    path.write_text(text, encoding="utf-8")
    return True


def items_to_json(items: list[dict]) -> str:
    # One item per line keeps git diffs small and readable.
    if not items:
        return "[]\n"
    return "[\n" + ",\n".join(json.dumps(i, ensure_ascii=False, sort_keys=True) for i in items) + "\n]\n"


def strip_volatile(obj):
    if isinstance(obj, dict):
        return {k: strip_volatile(v) for k, v in obj.items() if k not in VOLATILE_KEYS}
    if isinstance(obj, list):
        return [strip_volatile(v) for v in obj]
    return obj


# ---------------------------------------------------------------- fetching

def process_source(source: dict, prev: dict, cfg: dict, now: datetime) -> tuple[list[dict], dict]:
    res = c.fetch_feed(source["feed"], cfg["user_agent"], prev.get("etag"), prev.get("last_modified"))
    status = {
        "name": source["name"],
        "category": source.get("category", "News"),
        "site": source.get("site", source["feed"]),
        "feed": source["feed"],
        "last_checked": c.iso(now),
        "seconds": round(res["seconds"], 2),
    }
    items: list[dict] = []
    if res["ok"]:
        if not res["not_modified"]:
            for e in res["entries"]:
                it = c.entry_to_item(e, source, now)
                if it:
                    items.append(it)
            items = c.sort_items(c.dedupe(items))
            limit = source.get("max_per_run")
            if isinstance(limit, int) and limit > 0:
                items = items[:limit]
        status.update({
            "status": "slow" if res["seconds"] > c.SLOW_SECONDS else "ok",
            "error": "",
            "consecutive_failures": 0,
            "needs_attention": False,
            "last_success": c.iso(now) if not res["not_modified"] else prev.get("last_success", c.iso(now)),
            "etag": res["etag"],
            "last_modified": res["last_modified"],
            "items_in_feed": len(res["entries"]) if not res["not_modified"] else prev.get("items_in_feed", 0),
        })
    else:
        fails = int(prev.get("consecutive_failures", 0)) + 1
        status.update({
            "status": "broken",
            "error": res["error"],
            "consecutive_failures": fails,
            "needs_attention": fails >= NEEDS_ATTENTION_AFTER,
            "last_success": prev.get("last_success"),
            "etag": prev.get("etag"),
            "last_modified": prev.get("last_modified"),
            "items_in_feed": prev.get("items_in_feed", 0),
        })
    return items, status


# ---------------------------------------------------------------- pictures

def add_pictures(items: list[dict], new_items: list[dict], sources: dict[str, dict], cfg: dict) -> int:
    """Give every item an "image" where possible. Returns how many pages were checked.

    First choice is the picture from the feed. Otherwise the article page is checked
    for its share picture. The answer is saved ("" = none), so no page is re-checked.
    """
    from_feed = {i["id"]: i["image"] for i in new_items if i.get("image")}
    by_site: dict[str, list[dict]] = {}
    total = 0
    for it in items:  # newest first
        if "image" in it:
            continue
        if it["id"] in from_feed:
            it["image"] = from_feed[it["id"]]
            it.pop("image_tries", None)
            continue
        if sources.get(it["source"], {}).get("preview_images", True) is False:
            continue
        parts = urlsplit(it["url"])
        queue = by_site.setdefault(f"{parts.scheme}://{parts.netloc}", [])
        if total < PICTURES_PER_RUN and len(queue) < PICTURES_PER_SITE:
            queue.append(it)
            total += 1

    def check_site(root: str) -> None:
        # One page at a time per website, with a pause in between.
        rules = c.load_robots(root, cfg["user_agent"]) if by_site[root] else None
        for it in by_site[root]:
            image = None
            if rules is not None:
                if rules.can_fetch(cfg["user_agent"], it["url"]):
                    time.sleep(1)
                    image = c.fetch_share_image(it["url"], cfg["user_agent"])
                else:
                    image = ""
            if image is None:
                tries = it.get("image_tries", 0) + 1
                if tries < PICTURE_TRIES:
                    it["image_tries"] = tries
                    continue
            it["image"] = image or ""
            it.pop("image_tries", None)

    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        list(pool.map(check_site, by_site))
    return total


# ---------------------------------------------------------------- output builders

def build_rss(items: list[dict], cfg: dict) -> str:
    e = html.escape
    base = cfg["site_url"]
    rows = []
    for it in items[: int(cfg.get("feed_items", 50))]:
        pub = format_datetime(c.parse_iso(it["published"]), usegmt=True)
        rows.append(
            "    <item>\n"
            f"      <title>{e(it['title'])}</title>\n"
            f"      <link>{e(it['url'])}</link>\n"
            f"      <guid isPermaLink=\"false\">{e(it['id'])}</guid>\n"
            f"      <pubDate>{pub}</pubDate>\n"
            f"      <source url=\"{e(base + '/feed.xml')}\">{e(it['source'])}</source>\n"
            f"      <category>{e(it['category'])}</category>\n"
            f"      <description>{e(it['excerpt'] + ' (via ' + it['source'] + ')')}</description>\n"
            "    </item>"
        )
    newest = items[0]["published"] if items else "1970-01-01T00:00:00Z"
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<rss version="2.0" xmlns:atom="http://www.w3.org/2005/Atom">\n'
        "  <channel>\n"
        f"    <title>{e(cfg['site_name'])}</title>\n"
        f"    <link>{e(base + '/')}</link>\n"
        f"    <description>{e(cfg.get('tagline', ''))}</description>\n"
        f"    <atom:link href=\"{e(base + '/feed.xml')}\" rel=\"self\" type=\"application/rss+xml\"/>\n"
        "    <language>en</language>\n"
        f"    <lastBuildDate>{format_datetime(c.parse_iso(newest), usegmt=True)}</lastBuildDate>\n"
        + "\n".join(rows) + ("\n" if rows else "")
        + "  </channel>\n</rss>\n"
    )


def build_sitemap(items: list[dict], cfg: dict) -> str:
    lastmod = (items[0]["published"] if items else "1970-01-01T00:00:00Z")[:10]
    urls = "".join(
        f"  <url><loc>{html.escape(cfg['site_url'])}/{page}</loc><lastmod>{lastmod}</lastmod></url>\n"
        for page in ("", "sources.html", "about.html")
    )
    return ('<?xml version="1.0" encoding="UTF-8"?>\n'
            '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n' + urls + "</urlset>\n")


def build_robots(cfg: dict) -> str:
    return f"User-agent: *\nAllow: /\n\nSitemap: {cfg['site_url']}/sitemap.xml\n"


def sources_list_html(sources: list[dict]) -> str:
    e = html.escape
    groups: dict[str, list[dict]] = {}
    for s in sources:
        groups.setdefault(s.get("category", "News"), []).append(s)
    order = [x for x in c.CATEGORIES if x in groups] + sorted(x for x in groups if x not in c.CATEGORIES)
    parts = []
    for cat in order:
        lis = "\n".join(
            f'        <li><a href="{e(s["site"])}" target="_blank" rel="noopener noreferrer">{e(s["name"])}</a>'
            f' <a class="feed-link" href="{e(s["feed"])}" target="_blank" rel="noopener noreferrer"'
            f' aria-label="RSS feed for {e(s["name"])}">RSS</a></li>'
            for s in sorted(groups[cat], key=lambda s: s["name"].lower())
        )
        parts.append(f'    <section class="source-group">\n      <h2>{e(cat)}</h2>\n      <ul>\n{lis}\n      </ul>\n    </section>')
    return "\n".join(parts)


def render_pages(cfg: dict, sources: list[dict]) -> dict[str, str]:
    layout = (TEMPLATES / "layout.html").read_text(encoding="utf-8")
    e = html.escape
    common_vars = {
        "site_name": e(cfg["site_name"]),
        "tagline": e(cfg.get("tagline", "")),
        "site_url": e(cfg["site_url"]),
        "contact_email": e(cfg.get("contact_email", "")),
        "source_count": str(len(sources)),
        "retention_days": str(cfg.get("retention_days", 30)),
    }
    pages = {
        "index.html": ("", cfg.get("tagline", ""), "home"),
        "sources.html": ("Sources", f"All {len(sources)} news sources aggregated by {cfg['site_name']}.", "sources"),
        "about.html": ("About", f"About {cfg['site_name']}: how it works, and who owns the content.", "about"),
    }
    out = {}
    for filename, (title, desc, key) in pages.items():
        body = (TEMPLATES / filename).read_text(encoding="utf-8")
        variables = dict(common_vars)
        variables["sources_list"] = sources_list_html(sources)
        variables["page_title"] = e(f"{title} · {cfg['site_name']}" if title else f"{cfg['site_name']} · Latest AI news")
        variables["description"] = e(desc)
        variables["canonical"] = e(cfg["site_url"] + "/" + ("" if filename == "index.html" else filename))
        variables[f"nav_{key}"] = ' aria-current="page"'
        for k in ("nav_home", "nav_sources", "nav_about"):
            variables.setdefault(k, "")
        page = layout.replace("{{main}}", body)
        for k, v in variables.items():
            page = page.replace("{{" + k + "}}", v)
        out[filename] = page
    return out


# ---------------------------------------------------------------- main

def run(now: datetime | None = None) -> bool:
    now = now or datetime.now(timezone.utc)
    cfg = c.load_config()
    sources = c.load_sources()
    items_path = c.DATA_DIR / "items.json"
    status_path = c.DATA_DIR / "status.json"

    existing = read_json(items_path, [])
    old_status = read_json(status_path, {})
    prev_by_name = {s["name"]: s for s in old_status.get("sources", [])}

    print(f"Fetching {len(sources)} sources with {WORKERS} workers...")
    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        results = list(pool.map(lambda s: process_source(s, prev_by_name.get(s["name"], {}), cfg, now), sources))

    new_items: list[dict] = []
    statuses = []
    for items, st in results:
        new_items.extend(items)
        statuses.append(st)
        flag = "  NEEDS ATTENTION" if st["needs_attention"] else ""
        detail = st["error"] or f"{len(items)} items"
        print(f"  [{st['status']:>6}] {st['name']}: {detail}{flag}")

    known_sources = {s["name"]: s for s in c.load_sources(include_disabled=True)}
    # Headlines from a source deleted from sources.yaml leave the site too (paused ones stay).
    existing = [i for i in existing if i["source"] in known_sources]
    merged = c.merge(existing, new_items)
    # Re-apply category and topic tags so config edits take effect on old items too.
    for it in merged:
        it["category"] = known_sources[it["source"]].get("category", it["category"])
        it["topics"] = c.tag_topics(f"{it['title']} {it['excerpt']}", cfg["topics"])
    final = c.apply_retention(merged, now, int(cfg["retention_days"]), int(cfg["max_items"]))
    checked = add_pictures(final, new_items, known_sources, cfg)
    print(f"Pictures: {sum(1 for i in final if i.get('image'))} of {len(final)} items "
          f"({checked} article pages checked).")

    existing_ids = {i["id"] for i in existing}
    counts: dict[str, int] = {}
    for it in final:
        counts[it["source"]] = counts.get(it["source"], 0) + 1
    for st in statuses:
        st["items_on_site"] = counts.get(st["name"], 0)
        st["new_items"] = sum(1 for i in final if i["source"] == st["name"] and i["id"] not in existing_ids)
        newest = next((i["published"] for i in final if i["source"] == st["name"]), None)
        st["newest_item"] = newest

    status = {
        "last_run": c.iso(now),
        "site_name": cfg["site_name"],
        "total_items": len(final),
        "sources_ok": sum(1 for s in statuses if s["status"] != "broken"),
        "sources_broken": sum(1 for s in statuses if s["status"] == "broken"),
        "needs_attention": [s["name"] for s in statuses if s["needs_attention"]],
        "sources": statuses,
    }

    changed = False
    changed |= write_if_changed(items_path, items_to_json(final))
    changed |= write_if_changed(c.SITE_DIR / "feed.xml", build_rss(final, cfg))
    changed |= write_if_changed(c.SITE_DIR / "sitemap.xml", build_sitemap(final, cfg))
    changed |= write_if_changed(c.SITE_DIR / "robots.txt", build_robots(cfg))
    for name, text in render_pages(cfg, sources).items():
        changed |= write_if_changed(c.SITE_DIR / name, text)
    status_changed = strip_volatile(old_status) != strip_volatile(status)
    changed |= status_changed
    # Always refresh status.json so "last updated" is accurate on the live site.
    write_if_changed(status_path, json.dumps(status, ensure_ascii=False, indent=1, sort_keys=True) + "\n")

    added = len([i for i in final if i["id"] not in existing_ids])
    print(f"Done: {len(final)} items on site ({added} new), "
          f"{status['sources_ok']} sources OK, {status['sources_broken']} broken.")
    if status["needs_attention"]:
        print("Needs attention (failed 7+ runs in a row): " + ", ".join(status["needs_attention"]))
    print("Content changed." if changed else "No content changes.")

    # Tell GitHub Actions whether there is anything worth committing.
    gh_out = os.environ.get("GITHUB_OUTPUT")
    if gh_out:
        with open(gh_out, "a", encoding="utf-8") as f:
            f.write(f"changed={'true' if changed else 'false'}\n")
    return changed


if __name__ == "__main__":
    run()
