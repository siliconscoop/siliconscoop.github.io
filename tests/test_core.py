"""Tests for the fetcher's core logic. Run:  python -m pytest tests"""

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "fetcher"))
import common as c  # noqa: E402
import add_source  # noqa: E402

NOW = datetime(2026, 6, 1, 12, 0, tzinfo=timezone.utc)


def item(url, title, source="A", days_ago=0, **kw):
    d = {"id": c.item_id(url), "title": title, "url": c.normalize_url(url), "source": source,
         "category": "News", "published": c.iso(NOW - timedelta(days=days_ago)), "excerpt": ""}
    d.update(kw)
    return d


# ---------------- URL normalisation

def test_strips_tracking_params_and_fragment():
    u = "HTTPS://Example.COM/news/story?utm_source=rss&utm_medium=feed&id=42&fbclid=abc#comments"
    assert c.normalize_url(u) == "https://example.com/news/story?id=42"


def test_keeps_meaningful_params_and_default_ports():
    assert c.normalize_url("https://example.com:443/a?page=2") == "https://example.com/a?page=2"
    assert c.normalize_url("http://example.com:80") == "http://example.com/"


def test_url_key_ignores_www_and_trailing_slash():
    assert c.url_key("https://www.example.com/a/") == c.url_key("https://example.com/a?utm_campaign=x")
    assert c.item_id("https://www.example.com/a/") == c.item_id("https://example.com/a")


# ---------------- excerpts

def test_excerpt_strips_html_and_entities():
    raw = "<p>Hello <b>world</b> &amp; friends</p><script>alert(1)</script><img src='x.png'>"
    assert c.clean_excerpt(raw) == "Hello world & friends"


def test_excerpt_is_capped_at_word_boundary():
    raw = "word " * 100
    out = c.clean_excerpt(raw)
    assert len(out) <= 200
    assert out.endswith("…")
    assert not out[:-1].endswith(" ")


def test_excerpt_removes_arxiv_prefix_and_wordpress_footer():
    assert c.clean_excerpt("arXiv:2412.01234v1 Announce Type: new Abstract: We propose X.") == "We propose X."
    assert c.clean_excerpt("Great story. The post Great story appeared first on Example News.") == "Great story."


# ---------------- dedupe

def test_dedupe_by_url():
    a = item("https://example.com/x?utm_source=a", "First")
    b = item("https://www.example.com/x/", "Different title")
    assert [i["title"] for i in c.dedupe([a, b])] == ["First"]


def test_dedupe_near_identical_title_same_source_only():
    a = item("https://example.com/1", "OpenAI launches new model today", source="A")
    b = item("https://example.com/2", "OpenAI launches new model today!", source="A")
    other = item("https://other.com/3", "OpenAI launches new model today", source="B")
    out = c.dedupe([a, b, other])
    assert [i["url"] for i in out] == ["https://example.com/1", "https://other.com/3"]


def test_different_titles_are_kept():
    a = item("https://example.com/1", "Google releases Gemini 3", source="A")
    b = item("https://example.com/2", "Meta releases Llama 5", source="A")
    assert len(c.dedupe([a, b])) == 2


# ---------------- retention, sorting, merging

def test_retention_drops_old_and_future_items_and_caps():
    items = [item(f"https://e.com/{n}", f"Story {n}", days_ago=n) for n in range(40)]
    items.append(item("https://e.com/future", "From the future", days_ago=-1))
    kept = c.apply_retention(items, NOW, retention_days=30, max_items=1000)
    assert all(i["title"] != "From the future" for i in kept)
    assert len(kept) == 31  # days 0..30 inclusive
    assert kept[0]["title"] == "Story 0"  # newest first
    assert len(c.apply_retention(items, NOW, 30, 5)) == 5


def test_merge_keeps_existing_and_is_idempotent():
    old = [item("https://e.com/1", "Old story", days_ago=1, excerpt="original")]
    new = [item("https://e.com/1", "Old story (updated)", excerpt="changed"),
           item("https://e.com/2", "New story")]
    once = c.merge(old, new)
    twice = c.merge(once, new)
    assert once == twice
    assert {i["title"] for i in once} == {"Old story", "New story"}


# ---------------- entries and topics

class Entry(dict):
    def get(self, k, default=None):
        return super().get(k, default)


def test_entry_to_item_future_date_and_fallback():
    src = {"name": "Src", "category": "News"}
    future = Entry(title="T", link="https://e.com/a?utm_source=x",
                   published_parsed=(NOW + timedelta(days=2)).timetuple(), summary="<p>Hi</p>")
    it = c.entry_to_item(future, src, NOW)
    assert it["published"] == c.iso(NOW)
    assert it["url"] == "https://e.com/a"
    assert it["excerpt"] == "Hi"
    undated = Entry(title="T2", link="https://e.com/b")
    assert c.entry_to_item(undated, src, NOW)["published"] == c.iso(NOW)
    assert c.entry_to_item(Entry(title="", link="https://e.com/c"), src, NOW) is None


def test_topic_tagging_whole_words():
    topics = {"Meta": ["Meta", "Llama"], "Google": ["Gemini"]}
    assert c.tag_topics("Meta ships Llama 5", topics) == ["Meta"]
    assert c.tag_topics("Metadata pipelines explained", topics) == []
    assert c.tag_topics("gemini update", topics) == ["Google"]


# ---------------- feed discovery helpers

def test_find_feed_links_in_html():
    page = """<html><head>
      <link rel="alternate" type="application/rss+xml" href="/feed/">
      <link rel="alternate" type="application/rss+xml" href="/comments/feed/">
      <link rel="stylesheet" href="/x.css"></head></html>"""
    assert c.find_feed_links(page, "https://blog.example.com/post/1") == ["https://blog.example.com/feed/"]


def test_duplicate_detection_in_add_source():
    sources = [{"name": "Example", "feed": "https://www.example.com/feed/"}]
    assert add_source.existing_duplicate("https://example.com/feed", "Other", sources)
    assert add_source.existing_duplicate("https://new.com/rss", "example", sources)
    assert add_source.existing_duplicate("https://new.com/rss", "New", sources) is None


# ---------------- pictures

def test_entry_image_prefers_card_sized_media():
    e = Entry(media_content=[{"url": "https://i.com/s.jpg", "width": "140"},
                             {"url": "https://i.com/m.jpg", "width": "700"},
                             {"url": "https://i.com/l.jpg", "width": "4000"},
                             {"url": "https://i.com/v.mp4", "width": "650", "medium": "video"}])
    assert c.entry_image(e) == "https://i.com/m.jpg"


def test_entry_image_from_enclosure_and_html():
    assert c.entry_image(Entry(links=[{"rel": "enclosure", "type": "image/png", "href": "http://i.com/a.png"}])) == "https://i.com/a.png"
    html = '<img src="https://t.com/p.gif" width="1" height="1"><img src="/pic.jpg?a=1&#038;b=2">'
    assert c.entry_image(Entry(summary=html), "https://e.com/post") == "https://e.com/pic.jpg?a=1&b=2"
    assert c.entry_image(Entry(summary="<p>no picture</p>")) == ""


def test_find_share_image():
    page = '<head><meta name="twitter:image" content="https://e.com/t.jpg"><meta property="og:image" content="/o.jpg"></head>'
    assert c.find_share_image(page, "https://e.com/a") == "https://e.com/o.jpg"
    assert c.find_share_image("<head></head>", "https://e.com/a") == ""
    assert c.clean_image_url("javascript:alert(1)") == ""


def test_add_pictures(monkeypatch):
    import fetch_feeds as f
    calls = []

    class Rules:
        def can_fetch(self, ua, url):
            return "private" not in url

    def share(url, ua):
        calls.append(url)
        return None if "flaky" in url else "https://e.com/og.jpg"

    monkeypatch.setattr(f.c, "load_robots", lambda root, ua: Rules())
    monkeypatch.setattr(f.c, "fetch_share_image", share)
    monkeypatch.setattr(f.time, "sleep", lambda s: None)
    items = [item("https://e.com/" + p, p) for p in ("feed", "page", "private", "flaky")]
    items.append(item("https://x.com/off", "off", source="Off"))
    fresh = [dict(items[0], image="https://e.com/feed.jpg")]
    sources = {"A": {}, "Off": {"preview_images": False}}
    for _ in range(4):
        f.add_pictures(items, fresh, sources, {"user_agent": "x"})
    assert [i.get("image") for i in items] == ["https://e.com/feed.jpg", "https://e.com/og.jpg", "", "", None]
    assert calls.count("https://e.com/page") == 1      # never re-checked once answered
    assert calls.count("https://e.com/flaky") == f.PICTURE_TRIES
