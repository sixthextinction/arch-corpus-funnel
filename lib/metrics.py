"""Aggregate bytes and timing metrics for reports."""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

EXCLUDED_BUCKETS = frozenset({"category_locale"})
FETCH_DELAY_SEC = 1.0
DEFAULT_REQUEST_MS = 450  # used when fetch_log rows lack latency_ms


def load_fetch_log(path: Path) -> list[dict]:
    if not path.exists():
        return []
    records = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            records.append(json.loads(line))
    return records


def fetch_timing_stats(records: list[dict]) -> dict:
    """Wall-clock fetch estimate from fetch_log (latency_ms if logged, else per-request default + delay)."""
    saved = [
        r
        for r in records
        if r.get("saved") and r.get("bucket") not in EXCLUDED_BUCKETS
    ]
    if not saved:
        return {
            "fetch_count": 0,
            "fetch_html_bytes": 0,
            "fetch_request_ms": 0.0,
            "fetch_delay_ms": 0.0,
            "fetch_total_ms": 0.0,
            "fetch_latency_estimated": True,
        }

    has_latency = all("latency_ms" in r for r in saved)
    if has_latency:
        request_ms = sum(float(r["latency_ms"]) for r in saved)
    else:
        request_ms = len(saved) * DEFAULT_REQUEST_MS

    delay_ms = max(len(saved) - 1, 0) * FETCH_DELAY_SEC * 1000
    return {
        "fetch_count": len(saved),
        "fetch_html_bytes": sum(int(r.get("bytes", 0)) for r in saved),
        "fetch_request_ms": round(request_ms, 1),
        "fetch_delay_ms": round(delay_ms, 1),
        "fetch_total_ms": round(request_ms + delay_ms, 1),
        "fetch_latency_estimated": not has_latency,
    }


def top_drop_by_stage(manifest: list[dict]) -> dict[str, str]:
    stages: dict[str, str] = {}
    for stage in ("url_dedup", "extract", "exact_dedup", "near_dedup", "content_quality", "language"):
        reasons = Counter(
            r["drop_reason"]
            for r in manifest
            if r.get("drop_stage") == stage and r.get("drop_reason")
        )
        if reasons:
            stages[stage] = reasons.most_common(1)[0][0]
    return stages


def build_stage_rows(summary: dict, manifest: list[dict]) -> list[dict]:
    """Stage summary: docs, bytes, seconds, top drop reason (plan §4 / §9)."""
    st = summary.get("stage_totals", {})
    drops = top_drop_by_stage(manifest)
    total = summary.get("total_input") or len(manifest) or 1

    pipeline_stages = [
        ("loaded", "Loaded (fetched)", summary.get("total_input", 0), summary.get("total_input", 0),
         st.get("loaded", {}).get("html_bytes", 0), st.get("loaded", {}).get("html_bytes", 0), "html", 0.0, None),
        ("url_dedup", "After URL dedup", summary.get("total_input", 0), summary.get("after_url_dedup", 0),
         st.get("loaded", {}).get("html_bytes", 0), st.get("url_dedup", {}).get("html_bytes", 0), "html",
         st.get("url_dedup", {}).get("ms", 0) / 1000, drops.get("url_dedup")),
        ("extract", "After extract", summary.get("after_url_dedup", 0), summary.get("after_extract", 0),
         st.get("url_dedup", {}).get("html_bytes", 0), st.get("extract", {}).get("extracted_bytes", 0), "extracted",
         st.get("extract", {}).get("ms", 0) / 1000, drops.get("extract")),
        ("exact_dedup", "After exact dedup", summary.get("after_extract", 0), summary.get("after_exact_dedup", 0),
         st.get("extract", {}).get("extracted_bytes", 0), st.get("exact_dedup", {}).get("extracted_bytes", 0), "extracted",
         st.get("exact_dedup", {}).get("ms", 0) / 1000, drops.get("exact_dedup")),
        ("near_dedup", "After near dedup (MinHash)", summary.get("after_exact_dedup", 0), summary.get("after_near_dedup", 0),
         st.get("exact_dedup", {}).get("extracted_bytes", 0), st.get("near_dedup", {}).get("extracted_bytes", 0), "extracted",
         st.get("near_dedup", {}).get("ms", 0) / 1000, drops.get("near_dedup")),
        ("content_quality", "After content quality", summary.get("after_near_dedup", 0), summary.get("after_content_quality", 0),
         st.get("near_dedup", {}).get("extracted_bytes", 0), st.get("content_quality", {}).get("extracted_bytes", 0), "extracted",
         st.get("content_quality", {}).get("ms", 0) / 1000, drops.get("content_quality")),
        ("language", "Trainable", summary.get("after_content_quality", 0), summary.get("trainable", 0),
         st.get("content_quality", {}).get("extracted_bytes", 0), st.get("language", {}).get("trainable_bytes", 0), "trainable",
         st.get("language", {}).get("ms", 0) / 1000, drops.get("language")),
    ]

    rows = []
    for key, label, docs_in, docs_out, bytes_in, bytes_out, byte_unit, seconds, top_drop in pipeline_stages:
        removed = docs_in - docs_out if key != "loaded" else 0
        rows.append({
            "stage_key": key,
            "stage": label,
            "docs_in": docs_in,
            "docs_out": docs_out,
            "docs_removed": removed,
            "bytes_in": bytes_in,
            "bytes_out": bytes_out,
            "byte_unit": byte_unit,
            "seconds": round(seconds, 3),
            "pct_docs_of_fetched": round(100 * docs_out / total, 1),
            "top_drop_reason": top_drop or "",
        })
    return rows


def build_timing_rows(summary: dict, fetch_stats: dict) -> list[dict]:
    """End-to-end timing: fetch + pipeline stages ('fetch dominates' table)."""
    st = summary.get("stage_totals", {})
    rows = [
        ("fetch", "Fetch (HTTP + rate-limit delay)", fetch_stats["fetch_total_ms"],
         "I/O-bound; sequential DELAY_SEC between requests"),
        ("extract", "Extract (wiki_bs4)", st.get("extract", {}).get("ms", 0), "CPU; largest pipeline stage"),
        ("near_dedup", "Near dedup (MinHash LSH)", st.get("near_dedup", {}).get("ms", 0), ""),
        ("content_quality", "Content quality heuristics", st.get("content_quality", {}).get("ms", 0), ""),
        ("language", "Language (langdetect)", st.get("language", {}).get("ms", 0), ""),
        ("url_dedup", "URL canonicalization dedup", st.get("url_dedup", {}).get("ms", 0), ""),
        ("exact_dedup", "Exact content-hash dedup", st.get("exact_dedup", {}).get("ms", 0), ""),
    ]
    pipeline_ms = summary.get("total_pipeline_ms") or sum(r[2] for r in rows[1:])
    total_ms = fetch_stats["fetch_total_ms"] + pipeline_ms

    out = []
    for key, label, ms, note in rows:
        out.append({
            "stage_key": key,
            "stage": label,
            "seconds": round(ms / 1000, 3),
            "pct_of_total": round(100 * ms / total_ms, 1) if total_ms else 0.0,
            "note": note,
            "estimated": key == "fetch" and fetch_stats.get("fetch_latency_estimated", False),
        })
    out.append({
        "stage_key": "pipeline_total",
        "stage": "Funnel pipeline (saved HTML → manifest)",
        "seconds": round(pipeline_ms / 1000, 3),
        "pct_of_total": round(100 * pipeline_ms / total_ms, 1) if total_ms else 0.0,
        "note": "Re-runnable offline on data/",
        "estimated": False,
    })
    out.append({
        "stage_key": "end_to_end",
        "stage": "End-to-end (fetch + funnel)",
        "seconds": round(total_ms / 1000, 1),
        "pct_of_total": 100.0,
        "note": "",
        "estimated": fetch_stats.get("fetch_latency_estimated", False),
    })
    return out
