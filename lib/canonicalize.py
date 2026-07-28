"""URL canonicalization for Arch Wiki."""

from __future__ import annotations

from urllib.parse import parse_qs, unquote, urlparse, urlunparse

BASE = "https://wiki.archlinux.org"


def canonicalize(url: str) -> str:
    """Normalize Arch Wiki URL variants to /title/ form without fragments or tracking params."""
    parsed = urlparse(url)
    host = parsed.netloc.lower()
    if not host:
        return url

    title: str | None = None

    if parsed.path.startswith("/title/"):
        title = unquote(parsed.path[len("/title/") :])
    elif parsed.path.endswith("/index.php") or parsed.path == "/index.php":
        qs = parse_qs(parsed.query)
        titles = qs.get("title", [])
        if titles:
            title = titles[0]

    if not title:
        # Non-wiki path — strip fragment/query only
        return urlunparse((parsed.scheme, parsed.netloc, parsed.path, "", "", ""))

    title = title.replace(" ", "_")
    qs = parse_qs(parsed.query)
    # Preserve revision identity — old snapshots are not the same URL as current page
    oldid = qs.get("oldid", [None])[0]
    if oldid:
        return f"{BASE}/title/{title}?oldid={oldid}"
    return f"{BASE}/title/{title}"
