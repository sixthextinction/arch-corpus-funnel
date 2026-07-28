#!/usr/bin/env python3
"""Run the corpus quality funnel over saved HTML in data/."""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from lib.canonicalize import canonicalize
from lib.dedup import NearDedupIndex
from lib.manifest import content_hash, write_manifest
from lib.stages import (
    check_content_quality,
    check_language,
    extract_text,
    timed,
)

DATA_DIR = ROOT / "data"
FETCH_LOG = ROOT / "fetch_log.jsonl"
MANIFEST_OUT = ROOT / "manifest.jsonl"

# Locale-variant category pages — excluded from funnel metrics (see seeds-arch.txt)
EXCLUDED_BUCKETS = frozenset({"category_locale"})


def load_fetch_log() -> list[dict]:
    records = []
    with FETCH_LOG.open(encoding="utf-8") as f:
        for line in f:
            if line.strip():
                rec = json.loads(line)
                if rec.get("bucket") not in EXCLUDED_BUCKETS:
                    records.append(rec)
    return sorted(records, key=lambda r: r["idx"])


def run_pipeline() -> list[dict]:
    fetch_records = load_fetch_log()
    manifest: list[dict] = []

    seen_canonical: set[str] = set()
    seen_content_hashes: set[str] = set()
    near_dedup_index = NearDedupIndex()

    stage_totals = {
        "loaded": {"docs": 0, "html_bytes": 0, "ms": 0.0},
        "url_dedup": {"docs": 0, "html_bytes": 0, "ms": 0.0},
        "extract": {"docs": 0, "extracted_bytes": 0, "ms": 0.0},
        "exact_dedup": {"docs": 0, "extracted_bytes": 0, "ms": 0.0},
        "near_dedup": {"docs": 0, "extracted_bytes": 0, "ms": 0.0},
        "content_quality": {"docs": 0, "extracted_bytes": 0, "ms": 0.0},
        "language": {"docs": 0, "trainable_bytes": 0, "ms": 0.0},
    }

    t0 = time.perf_counter()
    loaded_records = [r for r in fetch_records if r.get("saved")]
    stage_totals["loaded"]["docs"] = len(loaded_records)

    for rec in fetch_records:
        if not rec.get("saved"):
            manifest.append(
                {
                    "idx": rec["idx"],
                    "url": rec["url"],
                    "url_canonical": canonicalize(rec["url"]),
                    "bucket": rec["bucket"],
                    "title": rec.get("title"),
                    "source_file": rec.get("file"),
                    "html_bytes": 0,
                    "extracted_bytes": 0,
                    "trainable_bytes": 0,
                    "final_status": "dropped",
                    "drop_stage": "fetch",
                    "drop_reason": rec.get("error") or "fetch_failed",
                    "near_dup_of": None,
                    "near_dup_jaccard": None,
                    "extractor": None,
                    "content_hash": None,
                    "word_count": 0,
                    "paragraph_count": 0,
                    "nav_line_ratio": 0.0,
                    "mean_word_len": 0.0,
                    "stopword_ratio": 0.0,
                    "symbol_word_ratio": 0.0,
                    "duplicate_line_ratio": 0.0,
                    "lang": None,
                    "lang_confidence": None,
                    "stage_timings_ms": {},
                }
            )
            continue

        html_path = DATA_DIR / rec["file"]
        if not html_path.exists():
            continue

        html = html_path.read_bytes()
        html_bytes = len(html)
        stage_totals["loaded"]["html_bytes"] += html_bytes

        url = rec["url"]
        url_canonical = canonicalize(url)
        timings: dict[str, float] = {}

        row: dict = {
            "idx": rec["idx"],
            "url": url,
            "url_canonical": url_canonical,
            "bucket": rec["bucket"],
            "title": rec.get("title"),
            "source_file": rec["file"],
            "html_bytes": html_bytes,
            "extracted_bytes": 0,
            "trainable_bytes": 0,
            "final_status": "dropped",
            "drop_stage": None,
            "drop_reason": None,
            "near_dup_of": None,
            "near_dup_jaccard": None,
            "extractor": None,
            "content_hash": None,
            "word_count": 0,
            "paragraph_count": 0,
            "nav_line_ratio": 0.0,
            "mean_word_len": 0.0,
            "stopword_ratio": 0.0,
            "symbol_word_ratio": 0.0,
            "duplicate_line_ratio": 0.0,
            "lang": None,
            "lang_confidence": None,
            "stage_timings_ms": timings,
        }

        # URL dedup
        t_start = time.perf_counter()
        if url_canonical in seen_canonical:
            row["drop_stage"] = "url_dedup"
            row["drop_reason"] = "duplicate_url"
            timings["url_dedup"] = (time.perf_counter() - t_start) * 1000
            stage_totals["url_dedup"]["ms"] += timings["url_dedup"]
            manifest.append(row)
            continue
        seen_canonical.add(url_canonical)
        timings["url_dedup"] = (time.perf_counter() - t_start) * 1000
        stage_totals["url_dedup"]["ms"] += timings["url_dedup"]
        stage_totals["url_dedup"]["docs"] += 1
        stage_totals["url_dedup"]["html_bytes"] += html_bytes

        # Extract
        extract_result, extract_ms = timed(extract_text, html.decode("utf-8", errors="replace"))
        timings["extract"] = extract_ms
        row["extractor"] = extract_result.extractor

        if extract_result.error or not extract_result.text:
            row["drop_stage"] = "extract"
            row["drop_reason"] = extract_result.error or "extract_empty"
            manifest.append(row)
            continue

        text = extract_result.text
        extracted_bytes = len(text.encode("utf-8"))
        row["extracted_bytes"] = extracted_bytes
        stage_totals["extract"]["docs"] += 1
        stage_totals["extract"]["extracted_bytes"] += extracted_bytes
        stage_totals["extract"]["ms"] += extract_ms

        # Exact content hash dedup
        t_start = time.perf_counter()
        chash = content_hash(text)
        row["content_hash"] = chash
        if chash in seen_content_hashes:
            row["drop_stage"] = "exact_dedup"
            row["drop_reason"] = "duplicate_content_hash"
            timings["exact_dedup"] = (time.perf_counter() - t_start) * 1000
            stage_totals["exact_dedup"]["ms"] += timings["exact_dedup"]
            manifest.append(row)
            continue
        seen_content_hashes.add(chash)
        timings["exact_dedup"] = (time.perf_counter() - t_start) * 1000
        stage_totals["exact_dedup"]["ms"] += timings["exact_dedup"]
        stage_totals["exact_dedup"]["docs"] += 1
        stage_totals["exact_dedup"]["extracted_bytes"] += extracted_bytes

        # MinHash near-dedup (production-style; catches formatting/whitespace variants)
        t_start = time.perf_counter()
        dedup_key = f"doc_{rec['idx']}"
        near_match, near_jaccard = near_dedup_index.find_duplicate(text)
        if near_match:
            row["drop_stage"] = "near_dedup"
            row["drop_reason"] = "duplicate_near_minhash"
            row["near_dup_of"] = near_match
            row["near_dup_jaccard"] = round(near_jaccard, 4) if near_jaccard is not None else None
            timings["near_dedup"] = (time.perf_counter() - t_start) * 1000
            stage_totals["near_dedup"]["ms"] += timings["near_dedup"]
            manifest.append(row)
            continue
        near_dedup_index.add(dedup_key, text)
        timings["near_dedup"] = (time.perf_counter() - t_start) * 1000
        stage_totals["near_dedup"]["ms"] += timings["near_dedup"]
        stage_totals["near_dedup"]["docs"] += 1
        stage_totals["near_dedup"]["extracted_bytes"] += extracted_bytes

        # Content quality (Gopher/C4-style heuristics + wiki gates)
        quality, quality_ms = timed(check_content_quality, text)
        timings["content_quality"] = quality_ms
        row["word_count"] = quality.word_count
        row["paragraph_count"] = quality.paragraph_count
        row["nav_line_ratio"] = round(quality.nav_line_ratio, 4)
        row["mean_word_len"] = round(quality.mean_word_len, 2)
        row["stopword_ratio"] = round(quality.stopword_ratio, 4)
        row["symbol_word_ratio"] = round(quality.symbol_word_ratio, 4)
        row["duplicate_line_ratio"] = round(quality.duplicate_line_ratio, 4)
        stage_totals["content_quality"]["ms"] += quality_ms

        if not quality.ok:
            row["drop_stage"] = "content_quality"
            row["drop_reason"] = quality.reason
            manifest.append(row)
            continue

        stage_totals["content_quality"]["docs"] += 1
        stage_totals["content_quality"]["extracted_bytes"] += extracted_bytes

        # Language
        lang_result, lang_ms = timed(check_language, text)
        timings["language"] = lang_ms
        row["lang"] = lang_result.lang
        row["lang_confidence"] = round(lang_result.confidence, 4)
        stage_totals["language"]["ms"] += lang_ms

        if not lang_result.ok:
            row["drop_stage"] = "language"
            row["drop_reason"] = lang_result.reason
            manifest.append(row)
            continue

        row["final_status"] = "trainable"
        row["trainable_bytes"] = extracted_bytes
        row["drop_stage"] = None
        row["drop_reason"] = None
        stage_totals["language"]["docs"] += 1
        stage_totals["language"]["trainable_bytes"] += extracted_bytes
        manifest.append(row)

    total_ms = (time.perf_counter() - t0) * 1000
    summary = {
        "total_input": len(fetch_records),
        "total_html_bytes": stage_totals["loaded"]["html_bytes"],
        "after_url_dedup": stage_totals["url_dedup"]["docs"],
        "after_extract": stage_totals["extract"]["docs"],
        "after_exact_dedup": stage_totals["exact_dedup"]["docs"],
        "after_near_dedup": stage_totals["near_dedup"]["docs"],
        "after_content_quality": stage_totals["content_quality"]["docs"],
        "trainable": stage_totals["language"]["docs"],
        "extracted_bytes": stage_totals["extract"]["extracted_bytes"],
        "trainable_bytes": stage_totals["language"]["trainable_bytes"],
        "dedup_removals": {
            "duplicate_url": sum(1 for r in manifest if r.get("drop_reason") == "duplicate_url"),
            "duplicate_content_hash": sum(1 for r in manifest if r.get("drop_reason") == "duplicate_content_hash"),
            "duplicate_near_minhash": sum(1 for r in manifest if r.get("drop_reason") == "duplicate_near_minhash"),
        },
        "total_pipeline_ms": round(total_ms, 1),
        "stage_totals": stage_totals,
    }

    summary_path = ROOT / "pipeline_summary.json"
    summary_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")

    return manifest


def main() -> None:
    if not FETCH_LOG.exists():
        print(f"Missing {FETCH_LOG}")
        sys.exit(1)
    if not DATA_DIR.exists():
        print(f"Missing {DATA_DIR}")
        sys.exit(1)

    print("Running funnel over saved HTML...")
    manifest = run_pipeline()
    write_manifest(manifest, MANIFEST_OUT)

    trainable = sum(1 for r in manifest if r["final_status"] == "trainable")
    total = len(manifest)
    near = sum(1 for r in manifest if r.get("drop_reason") == "duplicate_near_minhash")
    exact = sum(1 for r in manifest if r.get("drop_reason") == "duplicate_content_hash")
    print(f"Manifest: {MANIFEST_OUT} ({total} rows, {trainable} trainable)")
    print(f"Survival: {trainable}/{total} = {100 * trainable / total:.1f}%")
    print(f"Dedup: exact_hash={exact}, near_minhash={near}")
    print("Run: py -3 report.py")


if __name__ == "__main__":
    main()
