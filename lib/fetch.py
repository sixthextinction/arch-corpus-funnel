"""Shared fetch layer: direct HTTP → residential proxy → MediaWiki API."""

from __future__ import annotations

import os
import re
import time
from dataclasses import dataclass
from urllib.parse import parse_qs, quote, unquote, urlparse

import requests

API = "https://wiki.archlinux.org/api.php"
USER_AGENT = "arch-corpus-funnel/0.1 (research; sequential fetch)"
TIMEOUT_SEC = 90

BOT_MARKERS = (
    b"not a bot",
    b"Making sure you",
    b"xess.min.css",
    b"within.website",
)


@dataclass
class FetchResult:
    status: int
    body: bytes
    error: str | None
    latency_ms: float
    fetch_method: str  # direct | proxy | mediawiki_api_parse
    bot_detected: bool = False
    proxy_used: bool = False
    revision_id: str | None = None


def build_proxy() -> dict[str, str] | None:
    """Residential proxy from env (same vars as concurrency-trap-bench)."""
    user = os.environ.get("BRIGHT_DATA_PROXY_RESIDENTIAL_USERNAME")
    password = os.environ.get("BRIGHT_DATA_PROXY_RESIDENTIAL_PASSWORD")
    if not user or not password:
        return None
    host = os.environ.get("BRIGHT_DATA_PROXY_HOST", "brd.superproxy.io")
    port = os.environ.get("BRIGHT_DATA_PROXY_PORT", "33335")
    proxy_url = f"http://{quote(user, safe='')}:{quote(password, safe='')}@{host}:{port}"
    return {"http": proxy_url, "https": proxy_url}


def is_bot_page(body: bytes) -> bool:
    lower = body.lower()
    if len(body) < 8000:
        for marker in BOT_MARKERS:
            if marker.lower() in lower:
                return True
    return b"not a bot" in lower


def parse_oldid_from_url(url: str) -> tuple[str, str] | None:
    qs = parse_qs(urlparse(url).query)
    oldids = qs.get("oldid", [])
    titles = qs.get("title", [])
    if not oldids:
        return None
    title = unquote(titles[0]).replace("_", " ") if titles else ""
    return oldids[0], title


def _fetch_http(
    url: str,
    *,
    proxies: dict[str, str] | None = None,
    retries: int = 3,
    user_agent: str = USER_AGENT,
) -> tuple[int, bytes, str | None, float]:
    headers = {"User-Agent": user_agent}
    last_err: str | None = None
    for attempt in range(retries):
        try:
            t0 = time.perf_counter()
            r = requests.get(
                url,
                headers=headers,
                timeout=TIMEOUT_SEC,
                allow_redirects=True,
                proxies=proxies,
            )
            latency_ms = (time.perf_counter() - t0) * 1000
            body = r.content
            if r.status_code >= 400:
                return r.status_code, body, f"http_{r.status_code}", latency_ms
            if not body:
                return r.status_code, body, "empty_body", latency_ms
            if is_bot_page(body):
                return r.status_code, body, "bot_detected", latency_ms
            return r.status_code, body, None, latency_ms
        except requests.RequestException as exc:
            last_err = type(exc).__name__
            if attempt < retries - 1:
                time.sleep(2 * (attempt + 1))
    return 0, b"", last_err or "fetch_error", 0.0


def fetch_api_revision(
    oldid: str,
    *,
    api_base: str = API,
    user_agent: str = USER_AGENT,
) -> tuple[bytes, str | None, dict]:
    headers = {"User-Agent": user_agent}
    r = requests.get(
        api_base,
        params={
            "action": "parse",
            "oldid": oldid,
            "prop": "text|revid|displaytitle",
            "format": "json",
        },
        headers=headers,
        timeout=TIMEOUT_SEC,
    )
    r.raise_for_status()
    data = r.json()
    if "error" in data:
        return b"", data["error"].get("info", "api_error"), {}
    parse = data.get("parse", {})
    revid = str(parse.get("revid", ""))
    if revid != oldid:
        return b"", f"revid_mismatch:expected_{oldid}_got_{revid}", parse
    inner = parse.get("text", {}).get("*", "")
    if not inner.strip():
        return b"", "api_empty", parse
    title = re.sub(r"<[^>]+>", "", parse.get("displaytitle", parse.get("title", "Revision")))
    html = f"""<!DOCTYPE html>
<html lang="en">
<head><meta charset="UTF-8"><title>{title} (oldid={oldid})</title></head>
<body>
<div id="mw-content-text">{inner}</div>
</body>
</html>"""
    return html.encode("utf-8"), None, parse


def fetch_page(
    url: str,
    *,
    retries: int = 3,
    api_base: str = API,
    user_agent: str = USER_AGENT,
) -> FetchResult:
    """Direct HTTP → residential proxy → MediaWiki API (oldid URLs only)."""
    status, body, err, latency_ms = _fetch_http(url, retries=retries, user_agent=user_agent)
    if err is None:
        return FetchResult(
            status=status,
            body=body,
            error=None,
            latency_ms=latency_ms,
            fetch_method="direct",
        )

    bot_on_direct = err == "bot_detected"
    proxy_attempted = False
    proxies = build_proxy()
    if proxies is not None:
        proxy_attempted = True
        p_status, p_body, p_err, p_latency_ms = _fetch_http(
            url, proxies=proxies, retries=retries, user_agent=user_agent
        )
        if p_err is None:
            return FetchResult(
                status=p_status,
                body=p_body,
                error=None,
                latency_ms=p_latency_ms,
                fetch_method="proxy",
                bot_detected=bot_on_direct,
                proxy_used=True,
            )
        err = p_err
        body = p_body
        status = p_status
        latency_ms = p_latency_ms

    parsed = parse_oldid_from_url(url)
    if parsed is not None:
        oldid, _title = parsed
        api_body, api_err, meta = fetch_api_revision(oldid, api_base=api_base, user_agent=user_agent)
        if api_err is None:
            return FetchResult(
                status=200,
                body=api_body,
                error=None,
                latency_ms=latency_ms,
                fetch_method="mediawiki_api_parse",
                bot_detected=bot_on_direct,
                proxy_used=proxy_attempted,
                revision_id=str(meta.get("revid", oldid)),
            )
        err = api_err

    return FetchResult(
        status=status,
        body=body,
        error=err,
        latency_ms=latency_ms,
        fetch_method="failed",
        bot_detected=bot_on_direct,
        proxy_used=proxy_attempted,
    )
