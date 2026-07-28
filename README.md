# arch-corpus-funnel

Miniature LLM training-data quality funnel — fetch → canonicalize → extract → dedup → filter → manifest.

Companion code for the Medium article on building web training corpora. Demo source: [Arch Linux Wiki](https://wiki.archlinux.org).

## Quick start

```bash
pip install -r requirements.txt

# Step 1 — fetch HTML (uses bundled seeds-arch.txt; ~500 URLs, ~1 req/sec)
py -3 fetch_from_seeds.py

# Steps 2–8 — funnel over saved HTML (offline, no network)
py -3 funnel.py

# Reports — funnel charts + crawl budget
py -3 report.py
```

Optional Bright Data residential proxy — copy `.env.example` to `.env`, fill credentials; loaded automatically on fetch:

```bash
copy .env.example .env
# edit .env, then:
py -3 fetch_from_seeds.py
```

For `oldid=` revision URLs, `lib/fetch.py` falls back to the MediaWiki API automatically.

## Skip the crawl (sample outputs)

Pre-built manifest from the article run (286/500 trainable) lives in `samples/`. See [samples/README.md](samples/README.md).

## Custom URL lists

Replace or edit `seeds-arch.txt` (or pass `--seeds your-file.txt`). Tab-separated format:

```
url	bucket	title
https://wiki.archlinux.org/title/Pacman	article	Pacman
https://example.com/docs/guide	custom	My guide
```

- **url** — fetched as-is
- **bucket** — free-form label copied into manifest/reports
- **title** — optional; used for logging and HTML filenames

Re-run with `--fresh` to wipe `data/` and `fetch_log.jsonl` before a new crawl.

## Layout

```
arch-corpus-funnel/
├── seeds-arch.txt       # frozen 500-URL demo crawl list
├── fetch_from_seeds.py  # read seeds → fetch → fetch_log.jsonl
├── funnel.py            # run_pipeline over data/
├── report.py            # charts and CSV tables
├── samples/             # pre-built manifest + summary (286/500 run)
├── lib/
│   ├── fetch.py         # direct → proxy → MediaWiki API
│   ├── canonicalize.py
│   ├── stages.py        # extract, Gopher/C4 quality, language
│   ├── dedup.py         # MinHash LSH near-dedup
│   ├── manifest.py      # content_hash, read/write manifest
│   └── metrics.py
├── data/                # raw HTML (gitignored)
├── fetch_log.jsonl      # fetch audit log (gitignored)
└── manifest.jsonl       # funnel output (gitignored)
```

## Outputs

| File | Purpose |
|------|---------|
| `fetch_log.jsonl` | One row per fetch attempt |
| `manifest.jsonl` | One row per URL — drop stage/reason, metrics, checksum |
| `pipeline_summary.json` | Aggregate counts + timing |
| `reports/*.png`, `reports/*.csv` | Funnel visuals and tables |

Article numbers (500 fetched → 286 trainable, 57.2% survival) apply to the bundled `seeds-arch.txt`. Your own URL list will produce different survival rates.
