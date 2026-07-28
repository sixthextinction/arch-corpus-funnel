This is the accompanying repo for my article on how AI companies build LLM training data from the web: [https://ai.plainenglish.io/how-ai-companies-build-llm-training-data-from-the-web-b46a0b4bb90e](https://ai.plainenglish.io/how-ai-companies-build-llm-training-data-from-the-web-b46a0b4bb90e)

This also contains pre-built outputs from the article's demo crawl — **286 trainable / 500 fetched (57.2%)**.

Use these to run `report.py` without fetching or re-running the funnel:

```bash
copy samples\manifest.jsonl .
copy samples\pipeline_summary.json .
copy samples\fetch_log.jsonl .
py -3 report.py
```

(Linux/macOS: use `cp samples/*` for the three files.)
