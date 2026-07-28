#!/usr/bin/env python3
"""Generate funnel visuals and tables from manifest.jsonl."""

from __future__ import annotations

import csv
import json
import sys
from collections import Counter
from pathlib import Path

import matplotlib.pyplot as plt

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from lib.dedup import NEAR_DEDUP_THRESHOLD
from lib.manifest import read_manifest
from lib.metrics import (
    build_stage_rows,
    build_timing_rows,
    fetch_timing_stats,
    load_fetch_log,
)

MANIFEST = ROOT / "manifest.jsonl"
SUMMARY = ROOT / "pipeline_summary.json"
FETCH_LOG = ROOT / "fetch_log.jsonl"
REPORTS = ROOT / "reports"


STAGE_ORDER = [
    ("loaded", "Loaded (fetched)"),
    ("url_dedup", "After URL dedup"),
    ("extract", "After extract"),
    ("exact_dedup", "After exact dedup"),
    ("near_dedup", "After near dedup (MinHash)"),
    ("content_quality", "After content quality"),
    ("language", "Trainable"),
]


def stage_counts(manifest: list[dict]) -> list[tuple[str, str, int]]:
    """Compute docs surviving each stage."""
    total = len(manifest)
    after_url = sum(1 for r in manifest if r["drop_stage"] != "url_dedup")
    after_extract = sum(1 for r in manifest if r["extracted_bytes"] > 0)
    after_exact = sum(
        1 for r in manifest if r["extracted_bytes"] > 0 and r["drop_stage"] != "exact_dedup"
    )
    after_near = sum(
        1 for r in manifest if r["extracted_bytes"] > 0 and r["drop_stage"] not in ("exact_dedup", "near_dedup")
    )
    after_quality = sum(
        1 for r in manifest if r["final_status"] == "trainable" or r["drop_stage"] == "language"
    )
    trainable = sum(1 for r in manifest if r["final_status"] == "trainable")

    return [
        ("loaded", "Loaded (fetched)", total),
        ("url_dedup", "After URL dedup", after_url),
        ("extract", "After extract", after_extract),
        ("exact_dedup", "After exact dedup", after_exact),
        ("near_dedup", "After near dedup (MinHash)", after_near),
        ("content_quality", "After content quality", after_quality),
        ("language", "Trainable", trainable),
    ]


def drop_reasons(manifest: list[dict]) -> Counter:
    c: Counter = Counter()
    for r in manifest:
        if r["final_status"] != "trainable" and r["drop_reason"]:
            c[r["drop_reason"]] += 1
    return c


def bucket_survival(manifest: list[dict]) -> dict[str, dict]:
    buckets: dict[str, dict] = {}
    for r in manifest:
        b = r["bucket"]
        buckets.setdefault(b, {"total": 0, "trainable": 0})
        buckets[b]["total"] += 1
        if r["final_status"] == "trainable":
            buckets[b]["trainable"] += 1
    for b in buckets:
        t = buckets[b]["total"]
        buckets[b]["survival_pct"] = round(100 * buckets[b]["trainable"] / t, 1) if t else 0
    return buckets


def plot_funnel(counts: list[tuple[str, str, int]], out: Path) -> None:
    labels = [c[1] for c in counts]
    values = [c[2] for c in counts]
    fig, ax = plt.subplots(figsize=(10, 6))
    colors = plt.cm.Blues([0.35 + 0.1 * i for i in range(len(values))])
    bars = ax.barh(labels[::-1], values[::-1], color=colors[::-1])
    for bar, val, base in zip(bars, values[::-1], values[::-1]):
        pct = 100 * val / values[0] if values[0] else 0
        ax.text(bar.get_width() + 1, bar.get_y() + bar.get_height() / 2, f"{val} ({pct:.0f}%)", va="center", fontsize=10)
    ax.set_xlabel("Documents")
    ax.set_title("Arch Wiki Corpus Funnel — Documents by Stage")
    fig.tight_layout()
    fig.savefig(out, dpi=150)
    plt.close(fig)


def plot_drop_reasons(reasons: Counter, out: Path) -> None:
    if not reasons:
        return
    items = reasons.most_common()
    labels = [k for k, _ in items]
    values = [v for _, v in items]
    fig, ax = plt.subplots(figsize=(9, 5))
    ax.barh(labels[::-1], values[::-1], color="#c0392b")
    ax.set_xlabel("Documents dropped")
    ax.set_title("Drop Reasons")
    fig.tight_layout()
    fig.savefig(out, dpi=150)
    plt.close(fig)


def plot_bytes_funnel(summary: dict, out: Path) -> None:
    html_mb = summary["total_html_bytes"] / 1_048_576
    ext_mb = summary["extracted_bytes"] / 1_048_576
    train_mb = summary["trainable_bytes"] / 1_048_576
    labels = ["HTML (fetched)", "Extracted text", "Trainable text"]
    values = [html_mb, ext_mb, train_mb]
    fig, ax = plt.subplots(figsize=(8, 5))
    ax.bar(labels, values, color=["#3498db", "#2ecc71", "#27ae60"])
    for i, v in enumerate(values):
        ax.text(i, v + 0.05, f"{v:.2f} MB", ha="center")
    ax.set_ylabel("Megabytes")
    ax.set_title("Byte Compression Through the Funnel")
    fig.tight_layout()
    fig.savefig(out, dpi=150)
    plt.close(fig)


def plot_crawl_budget(
    trainable: int,
    total: int,
    summary: dict,
    out: Path,
    target: int = 1000,
) -> None:
    survival = trainable / total if total else 0
    needed = int(target / survival) if survival else 0
    avg_html = summary.get("total_html_bytes", 0) / total if total else 0
    avg_trainable = summary.get("trainable_bytes", 0) / trainable if trainable else 0
    est_html_mb = needed * avg_html / 1_048_576
    # Trainable bytes scale with surviving docs (target), not with pages fetched (needed).
    est_train_mb = target * avg_trainable / 1_048_576
    fig, ax = plt.subplots(figsize=(8, 4.5))
    ax.axis("off")
    lines = [
        f"Target corpus:        {target:,} docs",
        f"Measured survival:    {100 * survival:.1f}%  ({trainable}/{total})",
        f"Pages to fetch:       ~{needed:,}",
        f"Est. HTML volume:     ~{est_html_mb:.0f} MB fetched",
        f"Est. trainable text:  ~{est_train_mb:.0f} MB",
        "",
        f"Formula: ceil({target} / {survival:.3f}) = {needed:,}",
    ]
    ax.text(0.05, 0.88, "Crawl Budget", fontsize=16, fontweight="bold", transform=ax.transAxes)
    ax.text(0.05, 0.62, "\n".join(lines), fontsize=12, family="monospace", transform=ax.transAxes, verticalalignment="top")
    fig.savefig(out, dpi=150, bbox_inches="tight")
    plt.close(fig)


def plot_stage_timing(timing_rows: list[dict], out: Path) -> None:
    """Bar chart: fetch vs pipeline stages (plan §9 'fetch dominates')."""
    plot_rows = [r for r in timing_rows if r["stage_key"] not in ("pipeline_total", "end_to_end")]
    plot_rows.sort(key=lambda r: r["seconds"])
    labels = [r["stage"] for r in plot_rows]
    values = [r["seconds"] for r in plot_rows]
    colors = ["#e74c3c" if r["stage_key"] == "fetch" else "#3498db" for r in plot_rows]
    fig, ax = plt.subplots(figsize=(10, 5))
    bars = ax.barh(labels, values, color=colors)
    for bar, r in zip(bars, plot_rows):
        suffix = " (est.)" if r.get("estimated") else ""
        ax.text(
            bar.get_width() + max(values) * 0.01,
            bar.get_y() + bar.get_height() / 2,
            f"{r['seconds']:.2f}s ({r['pct_of_total']:.0f}%){suffix}",
            va="center",
            fontsize=9,
        )
    ax.set_xlabel("Wall-clock seconds")
    ax.set_title("Stage Timing — Fetch Dominates")
    fig.tight_layout()
    fig.savefig(out, dpi=150)
    plt.close(fig)


def write_stage_table(counts: list[tuple[str, str, int]], manifest: list[dict], summary: dict, out: Path) -> None:
    """Legacy doc-only table (kept for backward compat)."""
    rows = []
    prev = counts[0][2]
    for key, label, val in counts:
        removed = prev - val if key != "loaded" else 0
        pct_prev = 100 * val / prev if prev and key != "loaded" else 100.0
        pct_total = 100 * val / counts[0][2] if counts[0][2] else 0
        rows.append(
            {
                "stage": label,
                "docs_in": prev if key != "loaded" else val,
                "docs_out": val,
                "removed": removed if key != "loaded" else 0,
                "pct_of_previous": round(pct_prev, 1) if key != "loaded" else 100.0,
                "pct_of_fetched": round(pct_total, 1),
            }
        )
        prev = val

    with out.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=rows[0].keys())
        w.writeheader()
        w.writerows(rows)


def write_stage_metrics_table(stage_rows: list[dict], out: Path) -> None:
    """Full stage summary: docs, bytes, seconds, top drop reason."""
    fieldnames = [
        "stage", "docs_in", "docs_out", "docs_removed",
        "bytes_in", "bytes_out", "byte_unit", "seconds",
        "pct_docs_of_fetched", "top_drop_reason",
    ]
    with out.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fieldnames, extrasaction="ignore")
        w.writeheader()
        w.writerows(stage_rows)


def write_timing_table(timing_rows: list[dict], out: Path) -> None:
    with out.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(
            f,
            fieldnames=["stage", "seconds", "pct_of_total", "estimated", "note"],
        )
        w.writeheader()
        for r in timing_rows:
            w.writerow({
                "stage": r["stage"],
                "seconds": r["seconds"],
                "pct_of_total": r["pct_of_total"],
                "estimated": r.get("estimated", False),
                "note": r.get("note", ""),
            })


def write_bytes_table(summary: dict, out: Path) -> None:
    """Article-ready byte compression summary."""
    total = summary.get("total_input") or 1
    trainable = summary.get("trainable") or 1
    rows = [
        {
            "stage": "Crawled (HTML on disk)",
            "pages": total,
            "bytes": summary.get("total_html_bytes", 0),
            "mb": round(summary.get("total_html_bytes", 0) / 1_048_576, 2),
        },
        {
            "stage": "After extraction",
            "pages": summary.get("after_extract", 0),
            "bytes": summary.get("extracted_bytes", 0),
            "mb": round(summary.get("extracted_bytes", 0) / 1_048_576, 2),
        },
        {
            "stage": "Trainable text",
            "pages": trainable,
            "bytes": summary.get("trainable_bytes", 0),
            "mb": round(summary.get("trainable_bytes", 0) / 1_048_576, 2),
        },
    ]
    with out.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["stage", "pages", "bytes", "mb"])
        w.writeheader()
        w.writerows(rows)


def write_drop_table(reasons: Counter, out: Path) -> None:
    total_drops = sum(reasons.values())
    with out.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["drop_reason", "count", "pct_of_drops"])
        for reason, count in reasons.most_common():
            pct = round(100 * count / total_drops, 1) if total_drops else 0
            w.writerow([reason, count, pct])


def write_near_dup_table(manifest: list[dict], out: Path) -> None:
    """CSV of designed near_dup pairs with MinHash Jaccard scores."""
    by_idx = {r["idx"]: r for r in manifest}
    rows = []
    for r in manifest:
        if r.get("bucket") != "near_dup":
            continue
        anchor_key = r.get("near_dup_of") or ""
        anchor_idx = int(anchor_key.replace("doc_", "")) if anchor_key.startswith("doc_") else None
        anchor = by_idx.get(anchor_idx) if anchor_idx is not None else None
        jaccard = r.get("near_dup_jaccard")
        rows.append(
            {
                "old_revision_title": r.get("title"),
                "old_revision_idx": r.get("idx"),
                "current_title": anchor.get("title") if anchor else None,
                "current_idx": anchor_idx,
                "jaccard_similarity": jaccard,
                "lsh_threshold": NEAR_DEDUP_THRESHOLD,
                "confirmed_at_or_above_threshold": jaccard is not None and jaccard >= NEAR_DEDUP_THRESHOLD,
                "exact_hash_match": r.get("content_hash") == anchor.get("content_hash") if anchor else None,
            }
        )
    rows.sort(key=lambda x: x["jaccard_similarity"] or 0)

    with out.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=rows[0].keys() if rows else [])
        if rows:
            w.writeheader()
            w.writerows(rows)


def write_bucket_table(buckets: dict[str, dict], out: Path) -> None:
    with out.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["bucket", "total", "trainable", "survival_pct"])
        for bucket in sorted(buckets):
            b = buckets[bucket]
            w.writerow([bucket, b["total"], b["trainable"], b["survival_pct"]])


def main() -> None:
    if not MANIFEST.exists():
        print("Run funnel.py first")
        sys.exit(1)

    REPORTS.mkdir(exist_ok=True)
    manifest = read_manifest(MANIFEST)
    summary = json.loads(SUMMARY.read_text(encoding="utf-8")) if SUMMARY.exists() else {}

    counts = stage_counts(manifest)
    reasons = drop_reasons(manifest)
    buckets = bucket_survival(manifest)
    trainable = counts[-1][2]
    total = counts[0][2]

    fetch_stats = fetch_timing_stats(load_fetch_log(FETCH_LOG))
    stage_rows = build_stage_rows(summary, manifest) if summary else []
    timing_rows = build_timing_rows(summary, fetch_stats) if summary else []

    plot_funnel(counts, REPORTS / "funnel.png")
    plot_drop_reasons(reasons, REPORTS / "drop_reasons.png")
    if summary:
        plot_bytes_funnel(summary, REPORTS / "bytes_funnel.png")
        plot_crawl_budget(trainable, total, summary, REPORTS / "crawl_budget.png")
    if timing_rows:
        plot_stage_timing(timing_rows, REPORTS / "stage_timing.png")

    write_stage_table(counts, manifest, summary, REPORTS / "stage_table.csv")
    if stage_rows:
        write_stage_metrics_table(stage_rows, REPORTS / "stage_metrics.csv")
    if timing_rows:
        write_timing_table(timing_rows, REPORTS / "timing_table.csv")
    if summary:
        write_bytes_table(summary, REPORTS / "bytes_table.csv")
    write_drop_table(reasons, REPORTS / "drop_reasons.csv")
    write_bucket_table(buckets, REPORTS / "bucket_table.csv")
    write_near_dup_table(manifest, REPORTS / "near_dup_scores.csv")

    print(f"Reports written to {REPORTS}/")
    print("\n=== Stage summary ===")
    for _, label, val in counts:
        print(f"  {label}: {val}")
    print(f"\n=== Survival: {trainable}/{total} = {100*trainable/total:.1f}% ===")
    print("\n=== Drop reasons ===")
    for reason, count in reasons.most_common():
        print(f"  {reason}: {count}")
    print("\n=== By bucket ===")
    for bucket, b in sorted(buckets.items()):
        print(f"  {bucket}: {b['trainable']}/{b['total']} ({b['survival_pct']}%)")
    if summary and timing_rows:
        fetch_row = next((r for r in timing_rows if r["stage_key"] == "fetch"), None)
        if fetch_row:
            est = " (estimated)" if fetch_row.get("estimated") else ""
            print(f"\n=== Timing: fetch {fetch_row['seconds']:.1f}s = {fetch_row['pct_of_total']:.0f}% of end-to-end{est} ===")
    if summary:
        html_mb = summary.get("total_html_bytes", 0) / 1_048_576
        train_mb = summary.get("trainable_bytes", 0) / 1_048_576
        print(f"\n=== Bytes: {html_mb:.1f} MB HTML -> {train_mb:.1f} MB trainable ===")


if __name__ == "__main__":
    main()
