#!/usr/bin/env python3
"""Fetch HTML for URLs listed in a seeds TSV file."""

from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
import time
from pathlib import Path
from urllib.parse import unquote, urlparse

from lib.env import load_env
from lib.fetch import fetch_page

DELAY_SEC = 1.0

ROOT = Path(__file__).resolve().parent
DATA_DIR = ROOT / "data"
DEFAULT_SEEDS = ROOT / "seeds-arch.txt"
FETCH_LOG = ROOT / "fetch_log.jsonl"


def slugify(title_or_url: str, max_len: int = 60) -> str:
    s = title_or_url
    if s.startswith("http"):
        path = urlparse(s).path
        if "/title/" in s:
            s = unquote(path.split("/title/", 1)[-1])
        elif "title=" in s:
            s = unquote(s.split("title=", 1)[1].split("&")[0])
        else:
            s = path.replace("/", "_")
    s = re.sub(r"[^\w\-]+", "_", s)
    s = re.sub(r"_+", "_", s).strip("_")
    s = s.encode("ascii", "ignore").decode("ascii")
    return s[:max_len] or "page"


def load_seeds(path: Path) -> list[tuple[str, str, str | None]]:
    """Read TSV: url, bucket, title (header row required)."""
    lines = path.read_text(encoding="utf-8").splitlines()
    if not lines:
        return []
    seeds: list[tuple[str, str, str | None]] = []
    for line in lines[1:]:
        if not line.strip():
            continue
        parts = line.split("\t")
        if len(parts) < 2:
            continue
        url, bucket = parts[0], parts[1]
        title = parts[2] if len(parts) > 2 and parts[2] else None
        seeds.append((url, bucket, title))
    return seeds


def fresh_start() -> None:
    if FETCH_LOG.exists():
        FETCH_LOG.unlink()
    if DATA_DIR.exists():
        shutil.rmtree(DATA_DIR)
    DATA_DIR.mkdir(parents=True, exist_ok=True)


def fetch_all(seeds: list[tuple[str, str, str | None]]) -> None:
    done_idxs: set[int] = set()
    if FETCH_LOG.exists():
        for line in FETCH_LOG.read_text(encoding="utf-8").splitlines():
            if line.strip():
                rec = json.loads(line)
                if rec.get("saved"):
                    done_idxs.add(rec["idx"])

    ok = len(done_idxs)
    failed = 0
    for idx, (url, bucket, title) in enumerate(seeds, start=1):
        if idx in done_idxs:
            continue
        print(f"[{idx}/{len(seeds)}] {bucket}: {title or url}")
        result = fetch_page(url)
        slug = slugify(title or url)
        fname = f"{idx:04d}_{bucket}_{slug}.html"
        fpath = DATA_DIR / fname

        record = {
            "idx": idx,
            "url": url,
            "bucket": bucket,
            "title": title,
            "file": fname,
            "status": result.status,
            "bytes": len(result.body),
            "latency_ms": round(result.latency_ms, 1),
            "fetch_method": result.fetch_method,
            "proxy_used": result.proxy_used,
            "bot_detected": result.bot_detected,
            "error": result.error,
        }
        if result.revision_id:
            record["revision_id"] = result.revision_id

        if result.error:
            failed += 1
            record["saved"] = False
            print(f"  SKIP ({result.error}, via {result.fetch_method})")
        else:
            fpath.write_bytes(result.body)
            ok += 1
            record["saved"] = True
            via = result.fetch_method
            if result.proxy_used and result.fetch_method != "proxy":
                via += " (proxy attempted)"
            print(f"  OK {len(result.body):,} bytes via {via} -> {fname}", flush=True)

        with FETCH_LOG.open("a", encoding="utf-8") as lf:
            lf.write(json.dumps(record) + "\n")

        if idx < len(seeds):
            time.sleep(DELAY_SEC)

    print(f"\nDone: {ok} saved, {failed} failed, {len(seeds)} total")
    print(f"Seeds: {DEFAULT_SEEDS}")
    print(f"HTML:  {DATA_DIR}")
    print(f"Log:   {FETCH_LOG}")


def main() -> None:
    load_env()
    parser = argparse.ArgumentParser(description="Fetch URLs from a seeds TSV file")
    parser.add_argument(
        "--seeds",
        type=Path,
        default=DEFAULT_SEEDS,
        help="TSV file: url, bucket, title (default: seeds-arch.txt)",
    )
    parser.add_argument(
        "--fresh",
        action="store_true",
        help="Clear fetch log and data/ before fetching",
    )
    args = parser.parse_args()

    if not args.seeds.exists():
        print(f"Missing seeds file: {args.seeds}", file=sys.stderr)
        sys.exit(1)

    DATA_DIR.mkdir(parents=True, exist_ok=True)
    if args.fresh:
        fresh_start()

    seeds = load_seeds(args.seeds)
    if not seeds:
        print(f"No URLs in {args.seeds}", file=sys.stderr)
        sys.exit(1)

    print(f"Loaded {len(seeds)} URLs from {args.seeds}")
    fetch_all(seeds)


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    main()
