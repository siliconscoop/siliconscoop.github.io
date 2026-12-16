"""Test every source in sources.yaml and print a health report.

Run:  python fetcher/check_sources.py          (enabled sources only)
      python fetcher/check_sources.py --all    (include disabled ones)

Nothing is changed; this only reads the feeds.
"""

from __future__ import annotations

import argparse
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common as c  # noqa: E402


def check(source: dict, ua: str) -> dict:
    res = c.fetch_feed(source["feed"], ua)
    dates = [d for d in (c.entry_datetime(e) for e in res["entries"]) if d]
    if not res["ok"]:
        status = "BROKEN"
    elif res["seconds"] > c.SLOW_SECONDS:
        status = "SLOW"
    else:
        status = "OK"
    return {
        "name": source["name"] + ("" if source.get("enabled", True) else " (disabled)"),
        "status": status,
        "items": len(res["entries"]),
        "newest": max(dates).strftime("%Y-%m-%d %H:%M") if dates else "-",
        "secs": f"{res['seconds']:.1f}s",
        "error": res["error"],
    }


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Check every news source")
    ap.add_argument("--all", action="store_true", help="also check disabled sources")
    args = ap.parse_args(argv)

    cfg = c.load_config()
    sources = c.load_sources(include_disabled=args.all)
    print(f"Checking {len(sources)} sources...\n")
    with ThreadPoolExecutor(max_workers=10) as pool:
        rows = list(pool.map(lambda s: check(s, cfg["user_agent"]), sources))

    w = max([len(r["name"]) for r in rows] + [6])
    print(f"{'SOURCE':<{w}}  {'STATUS':<7} {'ITEMS':>5}  {'NEWEST ITEM (UTC)':<17}  TIME   NOTE")
    print("-" * (w + 52))
    for r in sorted(rows, key=lambda r: ({"BROKEN": 0, "SLOW": 1, "OK": 2}[r["status"]], r["name"].lower())):
        print(f"{r['name']:<{w}}  {r['status']:<7} {r['items']:>5}  {r['newest']:<17}  {r['secs']:>5}  {r['error']}")

    broken = [r for r in rows if r["status"] == "BROKEN"]
    print(f"\n{len(rows) - len(broken)} working, {len(broken)} broken.")

    # Show sources the hourly job has flagged after repeated failures.
    try:
        status = json.loads((c.DATA_DIR / "status.json").read_text(encoding="utf-8"))
        flagged = status.get("needs_attention") or []
        if flagged:
            print("Flagged by the hourly updater (failed 7+ runs in a row): " + ", ".join(flagged))
    except (FileNotFoundError, json.JSONDecodeError):
        pass
    if broken:
        print("To pause a broken source, set 'enabled: false' for it in sources.yaml.")
    return 1 if broken else 0


if __name__ == "__main__":
    sys.exit(main())
