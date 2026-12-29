"""Shared helpers for the AI News Radar fetcher scripts.

Everything here is plain Python so it can be tested without network access
(see tests/test_core.py).
"""

from __future__ import annotations

import hashlib
import html
import re
import time
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit
from urllib.robotparser import RobotFileParser

import feedparser
import requests
import yaml

ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = ROOT / "config.yaml"
SOURCES_PATH = ROOT / "sources.yaml"
SITE_DIR = ROOT / "site"
DATA_DIR = SITE_DIR / "data"

EXCERPT_LEN = 200
TIMEOUT = 15          # seconds per request
SLOW_SECONDS = 5.0    # a source that takes longer than this is reported as "slow"
CATEGORIES = ["News", "Research", "Company Blog", "India", "Tools", "Policy", "Newsletter"]

DEFAULT_CONFIG = {
    "site_name": "AI News Radar",
    "tagline": "",
    "site_url": "",
    "contact_email": "contact@example.com",
    "max_items": 2000,
    "retention_days": 30,
    "feed_items": 50,
    "user_agent": "AINewsRadarBot/1.0 (RSS aggregator)",
    "topics": {},
}

# Query parameters that only track clicks and never change the page.
TRACKING_PARAMS = {
    "fbclid", "gclid", "dclid", "msclkid", "mc_cid", "mc_eid", "igshid", "yclid",
    "_hsenc", "_hsmi", "mkt_tok", "ref_src", "ref_url", "cmpid", "ncid", "ocid",
    "smid", "smtyp", "sr_share", "spm", "guccounter", "guce_referrer",
    "guce_referrer_sig", "ref",
}


# ---------------------------------------------------------------- config

def load_config(path: Path = CONFIG_PATH) -> dict:
    cfg = dict(DEFAULT_CONFIG)
    if path.exists():
        cfg.update(yaml.safe_load(path.read_text(encoding="utf-8")) or {})
    cfg["site_url"] = str(cfg.get("site_url") or "").rstrip("/")
    cfg["topics"] = cfg.get("topics") or {}
    return cfg


def load_sources(path: Path = SOURCES_PATH, include_disabled: bool = False) -> list[dict]:
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or []
    out = []
    for s in data:
        if not isinstance(s, dict) or not s.get("name") or not s.get("feed"):
            continue
        if not include_disabled and s.get("enabled", True) is False:
            continue
        s.setdefault("category", "News")
        s.setdefault("site", s["feed"])
        out.append(s)
    return out


# ---------------------------------------------------------------- text cleaning

class _TextExtractor(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self._skip += 1
        elif tag in ("p", "br", "div", "li", "h1", "h2", "h3", "h4"):
            self.parts.append(" ")

    def handle_endtag(self, tag):
        if tag in ("script", "style") and self._skip:
            self._skip -= 1

    def handle_data(self, data):
        if not self._skip:
            self.parts.append(data)


def strip_html(text: str | None) -> str:
    """Turn an HTML fragment into plain text with tidy whitespace."""
    if not text:
        return ""
    parser = _TextExtractor()
    try:
        parser.feed(text)
        parser.close()
        out = "".join(parser.parts)
    except Exception:  # very broken HTML: fall back to a regex
        out = re.sub(r"<[^>]+>", " ", text)
    out = html.unescape(out)
    return re.sub(r"\s+", " ", out).strip()


_ARXIV_PREFIX = re.compile(r"^arXiv:\S+\s+Announce Type:\s*\S+\s*Abstract:\s*", re.I)
_READ_MORE = re.compile(r"\s*(The post .{0,200} appeared first on .{0,100}|Continue reading.*|Read more.*|\[(…|\.\.\.)\])\s*$", re.I)


def clean_excerpt(text: str | None, limit: int = EXCERPT_LEN) -> str:
    """Plain-text excerpt, at most `limit` characters, cut at a word boundary."""
    plain = strip_html(text)
    plain = _ARXIV_PREFIX.sub("", plain)
    plain = _READ_MORE.sub("", plain).strip()
    if len(plain) <= limit:
        return plain
    cut = plain[: limit - 1]
    if " " in cut[limit // 2:]:
        cut = cut[: cut.rfind(" ")]
    return cut.rstrip(" ,;:.-–—") + "…"


def clean_title(text: str | None) -> str:
    return strip_html(text)[:300]


def title_key(title: str) -> str:
    """Normalised title used to spot near-duplicate headlines."""
    t = title.lower()
    t = re.sub(r"[^\w\s]", " ", t)
    return re.sub(r"\s+", " ", t).strip()


# ---------------------------------------------------------------- URLs

def normalize_url(url: str) -> str:
    """Clean an article URL: drop tracking params and fragments, lowercase the host."""
    url = (url or "").strip()
    if not url:
        return ""
    parts = urlsplit(url)
    scheme = (parts.scheme or "https").lower()
    netloc = parts.netloc.lower()
    if netloc.endswith(":80") and scheme == "http":
        netloc = netloc[:-3]
    if netloc.endswith(":443") and scheme == "https":
        netloc = netloc[:-4]
    query = [
        (k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True)
        if not k.lower().startswith("utm_") and k.lower() not in TRACKING_PARAMS
    ]
    return urlunsplit((scheme, netloc, parts.path or "/", urlencode(query), ""))


def url_key(url: str) -> str:
    """Looser form of a URL used only for duplicate detection."""
    parts = urlsplit(normalize_url(url))
    host = parts.netloc[4:] if parts.netloc.startswith("www.") else parts.netloc
    path = parts.path.rstrip("/") or "/"
    return f"{host}{path}" + (f"?{parts.query}" if parts.query else "")


def item_id(url: str) -> str:
    return hashlib.sha1(url_key(url).encode("utf-8")).hexdigest()[:12]


# ---------------------------------------------------------------- dates

def iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).replace(microsecond=0).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_iso(s: str) -> datetime:
    return datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def entry_datetime(entry) -> datetime | None:
    for key in ("published_parsed", "updated_parsed", "created_parsed"):
        t = entry.get(key)
        if t:
            try:
                return datetime(*t[:6], tzinfo=timezone.utc)
            except (TypeError, ValueError):
                continue
    return None


# ---------------------------------------------------------------- HTTP

def http_get(url: str, user_agent: str, etag: str | None = None,
             last_modified: str | None = None, timeout: int = TIMEOUT) -> requests.Response:
    headers = {
        "User-Agent": user_agent,
        "Accept": "application/rss+xml, application/atom+xml, application/xml;q=0.9, text/xml;q=0.9, text/html;q=0.8, */*;q=0.5",
    }
    if etag:
        headers["If-None-Match"] = etag
    if last_modified:
        headers["If-Modified-Since"] = last_modified
    return requests.get(url, headers=headers, timeout=timeout, allow_redirects=True)


def fetch_feed(url: str, user_agent: str, etag: str | None = None,
               last_modified: str | None = None, retries: int = 1) -> dict:
    """Download and parse one feed. Never raises; returns a result dict.

    Keys: ok, not_modified, entries, title, etag, last_modified, error, seconds
    """
    start = time.monotonic()
    last_error = ""
    for attempt in range(retries + 1):
        try:
            r = http_get(url, user_agent, etag, last_modified)
            if r.status_code == 304:
                return {"ok": True, "not_modified": True, "entries": [], "title": "",
                        "etag": etag, "last_modified": last_modified, "error": "",
                        "seconds": time.monotonic() - start}
            if r.status_code >= 400:
                raise RuntimeError(f"HTTP {r.status_code}")
            parsed = feedparser.parse(r.content)
            if not parsed.entries and not parsed.get("version"):
                raise RuntimeError("not a valid RSS/Atom feed")
            return {"ok": True, "not_modified": False, "entries": parsed.entries,
                    "title": strip_html(parsed.feed.get("title", "")),
                    "link": parsed.feed.get("link", ""),
                    "etag": r.headers.get("ETag"), "last_modified": r.headers.get("Last-Modified"),
                    "error": "", "seconds": time.monotonic() - start}
        except requests.Timeout:
            last_error = f"timed out after {TIMEOUT}s"
        except requests.RequestException as ex:
            last_error = f"network error: {type(ex).__name__}"
        except Exception as ex:  # noqa: BLE001 - one source must never break the run
            last_error = str(ex) or type(ex).__name__
        if attempt < retries:
            time.sleep(2)
    return {"ok": False, "not_modified": False, "entries": [], "title": "", "etag": None,
            "last_modified": None, "error": last_error, "seconds": time.monotonic() - start}


# ---------------------------------------------------------------- pictures
# We store only the picture's address. The visitor's browser loads it from the publisher.

GOOD_WIDTH = 600              # wide enough for a card; avoids picking huge originals
PAGE_HEAD_LIMIT = 600_000     # bytes: never read more of an article page than this
_NOT_A_PICTURE = re.compile(
    r"gravatar\.com|feedburner|s\.w\.org/|/emoji/|1x1|spacer|/pixel|doubleclick|stats\.wordpress|\.svg(\?|$)", re.I)


def clean_image_url(url: str | None, base: str = "") -> str:
    """An https picture address, or "" if it isn't usable."""
    url = html.unescape((url or "").strip())
    if not url:
        return ""
    url = urljoin(base, url)
    if url.startswith("http://"):          # browsers block http pictures on an https page
        url = "https://" + url[7:]
    if not url.startswith("https://") or re.search(r"\s", url) or _NOT_A_PICTURE.search(url):
        return ""
    return url


def _int(value) -> int:
    m = re.match(r"\d+", str(value or ""))
    return int(m.group()) if m else 0


class _ImageFinder(HTMLParser):
    """Collects <img> addresses and the share-picture <meta> tags."""
    META = ("og:image:secure_url", "og:image", "og:image:url", "twitter:image", "twitter:image:src")

    def __init__(self):
        super().__init__()
        self.images: list[str] = []
        self.meta: dict[str, str] = {}

    def handle_starttag(self, tag, attrs):
        a = {k.lower(): (v or "") for k, v in attrs}
        if tag == "img" and a.get("src"):
            small = any(0 < _int(a.get(k)) < 100 for k in ("width", "height"))
            if not small:
                self.images.append(a["src"])
        elif tag == "meta":
            key = (a.get("property") or a.get("name") or "").lower()
            if key in self.META and a.get("content"):
                self.meta.setdefault(key, a["content"])


def _find_images(text: str) -> _ImageFinder:
    finder = _ImageFinder()
    try:
        finder.feed(text)
    except Exception:  # noqa: BLE001 - broken HTML: use whatever was found so far
        pass
    return finder


def entry_image(entry, base: str = "") -> str:
    """The picture a feed supplies for an entry, or ""."""
    media = []
    for m in entry.get("media_content") or []:
        kind = f"{m.get('medium', '')} {m.get('type', '')}".lower()
        url = "" if "video" in kind or "audio" in kind else clean_image_url(m.get("url"), base)
        if url:
            media.append((_int(m.get("width")), url))
    if media:
        enough = [m for m in media if m[0] >= GOOD_WIDTH]
        return (min(enough, key=lambda m: m[0]) if enough else max(media, key=lambda m: m[0]))[1]
    for link in entry.get("links") or []:
        if link.get("rel") == "enclosure" and str(link.get("type", "")).startswith("image"):
            url = clean_image_url(link.get("href"), base)
            if url:
                return url
    for m in entry.get("media_thumbnail") or []:
        url = clean_image_url(m.get("url"), base)
        if url:
            return url
    markup = (entry.get("summary") or "") + "".join(x.get("value", "") for x in entry.get("content") or [])
    for src in _find_images(markup).images:
        url = clean_image_url(src, base)
        if url:
            return url
    return ""


def find_share_image(page_html: str, base: str) -> str:
    """The share picture a page declares (the one shown when a link is pasted in a chat app)."""
    meta = _find_images(page_html).meta
    for key in _ImageFinder.META:
        url = clean_image_url(meta.get(key), base)
        if url:
            return url
    return ""


def load_robots(root: str, user_agent: str) -> RobotFileParser | None:
    """A site's robots.txt rules, or None if they couldn't be read (then we stay away)."""
    rules = RobotFileParser()
    try:
        r = http_get(root + "/robots.txt", user_agent, timeout=10)
    except requests.RequestException:
        return None
    if r.status_code >= 500:
        return None
    rules.parse(r.text.splitlines() if r.status_code < 400 else [])
    return rules


def fetch_share_image(url: str, user_agent: str) -> str | None:
    """Read the top of an article page and return its share picture.

    "" means the page has none (or refuses us); None means a temporary problem.
    """
    try:
        with requests.get(url, headers={"User-Agent": user_agent, "Accept": "text/html"},
                          timeout=10, stream=True) as r:
            if r.status_code == 429 or r.status_code >= 500:
                return None
            if r.status_code >= 400 or "html" not in r.headers.get("Content-Type", "html"):
                return ""
            head = b""
            for chunk in r.iter_content(16384):
                head += chunk
                if b"</head" in head or len(head) > PAGE_HEAD_LIMIT:
                    break
            return find_share_image(head.decode(r.encoding or "utf-8", "replace"), r.url)
    except (requests.RequestException, LookupError):
        return None


# ---------------------------------------------------------------- items

def tag_topics(text: str, topics: dict) -> list[str]:
    found = []
    for topic, words in topics.items():
        for w in words or []:
            if re.search(r"(?<!\w)" + re.escape(str(w)) + r"(?!\w)", text, re.I):
                found.append(topic)
                break
    return found


def entry_to_item(entry, source: dict, now: datetime) -> dict | None:
    link = entry.get("link") or ""
    if not link and entry.get("links"):
        link = entry["links"][0].get("href", "")
    url = normalize_url(link)
    title = clean_title(entry.get("title"))
    if not url or not title or not url.startswith(("http://", "https://")):
        return None
    raw = entry.get("summary") or ""
    if not raw and entry.get("content"):
        raw = entry["content"][0].get("value", "")
    published = entry_datetime(entry) or now
    if published > now:  # never show items dated in the future
        published = now
    item = {
        "id": item_id(url),
        "title": title,
        "url": url,
        "source": source["name"],
        "category": source.get("category", "News"),
        "published": iso(published),
        "excerpt": clean_excerpt(raw),
    }
    image = entry_image(entry, url)
    if image:
        item["image"] = image
    return item


def _similar(a: str, b: str) -> bool:
    from difflib import SequenceMatcher
    if abs(len(a) - len(b)) > max(len(a), len(b)) * 0.1:
        return False
    sm = SequenceMatcher(None, a, b)
    return sm.quick_ratio() >= 0.93 and sm.ratio() >= 0.93


def dedupe(items: list[dict]) -> list[dict]:
    """Keep the first of any items sharing a URL, or with a near-identical
    title from the same source. Order of the input decides who wins."""
    seen_urls: set[str] = set()
    titles_by_source: dict[str, list[str]] = {}
    out = []
    for it in items:
        uk = url_key(it["url"])
        if uk in seen_urls:
            continue
        tk = title_key(it["title"])
        prior = titles_by_source.setdefault(it["source"], [])
        if tk and (tk in prior or any(_similar(tk, p) for p in prior)):
            continue
        seen_urls.add(uk)
        prior.append(tk)
        out.append(it)
    return out


def sort_items(items: list[dict]) -> list[dict]:
    return sorted(items, key=lambda i: (i["published"], i["id"]), reverse=True)


def apply_retention(items: list[dict], now: datetime, retention_days: int, max_items: int) -> list[dict]:
    cutoff = now.timestamp() - retention_days * 86400
    kept = [i for i in items if parse_iso(i["published"]).timestamp() >= cutoff
            and parse_iso(i["published"]) <= now]
    return sort_items(kept)[:max_items]


def merge(existing: list[dict], new: list[dict]) -> list[dict]:
    """Existing items win so their first-seen data stays stable between runs."""
    return sort_items(dedupe(sort_items(existing) + sort_items(new)))


# ---------------------------------------------------------------- feed discovery

class _LinkFinder(HTMLParser):
    FEED_TYPES = ("application/rss+xml", "application/atom+xml", "application/feed+json",
                  "application/json+feed", "application/rdf+xml", "text/xml", "application/xml")

    def __init__(self):
        super().__init__()
        self.feeds: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag not in ("link", "a"):
            return
        a = {k.lower(): (v or "") for k, v in attrs}
        rel = a.get("rel", "").lower().split()
        typ = a.get("type", "").lower().split(";")[0].strip()
        if tag == "link" and "alternate" in rel and typ in self.FEED_TYPES and a.get("href"):
            self.feeds.append(a["href"])


def find_feed_links(page_html: str, base_url: str) -> list[str]:
    finder = _LinkFinder()
    try:
        finder.feed(page_html)
    except Exception:
        pass
    out = []
    for href in finder.feeds:
        full = urljoin(base_url, href)
        if full not in out and not re.search(r"/comments/feed/?$", full):
            out.append(full)
    return out


COMMON_FEED_PATHS = ["feed", "feed/", "rss", "rss/", "rss.xml", "atom.xml", "feed.xml",
                     "index.xml", "feeds/posts/default", "blog/feed", "blog/rss.xml", "news/rss.xml"]


def candidate_paths(url: str) -> list[str]:
    parts = urlsplit(url)
    root = f"{parts.scheme}://{parts.netloc}/"
    page = url if url.endswith("/") else url + "/"
    out = []
    for base in ([page, root] if page != root else [root]):
        for p in COMMON_FEED_PATHS:
            c = urljoin(base, p)
            if c not in out:
                out.append(c)
    return out
