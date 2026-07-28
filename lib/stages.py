"""Pipeline stage logic: extract, content quality, language."""

from __future__ import annotations

import re
import time
from dataclasses import dataclass

MIN_WORDS = 50
MIN_PARAGRAPHS = 2
NAV_LINE_RATIO = 0.50
LANG_MIN_CONFIDENCE = 0.80
TARGET_LANG = "en"

# Gopher-style (DeepMind Gopher appendix — heuristic document filters)
MIN_MEAN_WORD_LEN = 3.0
MAX_MEAN_WORD_LEN = 10.0
MIN_STOPWORD_RATIO = 0.20  # docs with enough words to matter
STOPWORD_MIN_WORDS = 100
MAX_SYMBOL_WORD_RATIO = 0.10

# C4-style
MAX_DUPLICATE_LINE_RATIO = 0.30
MAX_LINE_OCCURRENCES = 3

STOP_WORDS = frozenset(
    """
    a about above after again against all am an and any are as at be because been
    before being below between both but by can could did do does doing down during
    each few for from further had has have having he her here hers herself him
    himself his how i if in into is it its itself just me more most my myself no
    nor not of off on once only or other our ours ourselves out over own same she
    should so some such than that the their theirs them themselves then there
    these they this those through to too under until up very was we were what when
    where which while who whom why with you your yours yourself yourselves
    """.split()
)


@dataclass
class ExtractResult:
    text: str
    extractor: str
    error: str | None = None


@dataclass
class QualityResult:
    ok: bool
    reason: str | None
    word_count: int
    paragraph_count: int
    nav_line_ratio: float
    mean_word_len: float = 0.0
    stopword_ratio: float = 0.0
    symbol_word_ratio: float = 0.0
    duplicate_line_ratio: float = 0.0


@dataclass
class LanguageResult:
    ok: bool
    reason: str | None
    lang: str | None
    confidence: float


def extract_wiki_content(html: str) -> ExtractResult:
    """Arch Wiki / MediaWiki: pull #mw-content-text."""
    try:
        from bs4 import BeautifulSoup

        soup = BeautifulSoup(html, "lxml")
        root = soup.select_one("#mw-content-text") or soup.select_one(".mw-parser-output")
        if not root:
            return ExtractResult(text="", extractor="wiki_bs4", error="extract_empty")

        for tag in root.find_all(["script", "style", "nav", "sup"]):
            tag.decompose()

        paragraphs = []
        for p in root.find_all("p"):
            t = p.get_text(" ", strip=True)
            if t:
                paragraphs.append(t)
        if paragraphs:
            text = "\n\n".join(paragraphs)
        else:
            text = root.get_text("\n", strip=True)
            text = re.sub(r"\n{3,}", "\n\n", text).strip()

        if text:
            return ExtractResult(text=text, extractor="wiki_bs4")
        return ExtractResult(text="", extractor="wiki_bs4", error="extract_empty")
    except Exception as e:
        return ExtractResult(text="", extractor="wiki_bs4", error=f"extract_failed:{e}")


def extract_text(html: str) -> ExtractResult:
    # Arch Wiki HTML — prefer MediaWiki-aware extractor
    wiki = extract_wiki_content(html)
    if wiki.text:
        return wiki

    try:
        import trafilatura

        text = trafilatura.extract(html, include_comments=False, include_tables=True)
        if text and text.strip():
            return ExtractResult(text=text.strip(), extractor="trafilatura")
    except Exception:
        pass

    try:
        from readability import Document

        doc = Document(html)
        summary = doc.summary()
        if summary:
            text = re.sub(r"<[^>]+>", " ", summary)
            text = re.sub(r"\s+", " ", text).strip()
            if text:
                return ExtractResult(text=text, extractor="readability")
    except Exception:
        pass

    return wiki if wiki.error else ExtractResult(text="", extractor="none", error="extract_empty")


def count_paragraphs(text: str) -> int:
    blocks = [p.strip() for p in re.split(r"\n\s*\n", text.strip()) if p.strip()]
    if blocks:
        return len(blocks)
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    return len(lines)


def nav_line_ratio(text: str) -> float:
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    if not lines:
        return 0.0
    nav = 0
    for ln in lines:
        if (
            ln.startswith("http")
            or "[[" in ln
            or ln.startswith("- ")
            or ln.startswith("* ")
            or ln.startswith("| ")
        ):
            nav += 1
    return nav / len(lines)


def mean_word_length(words: list[str]) -> float:
    if not words:
        return 0.0
    return sum(len(w) for w in words) / len(words)


def stopword_ratio(words: list[str]) -> float:
    if not words:
        return 0.0
    hits = sum(1 for w in words if w.lower() in STOP_WORDS)
    return hits / len(words)


def symbol_word_ratio(words: list[str]) -> float:
    if not words:
        return 0.0
    bad = sum(1 for w in words if sum(c.isalpha() for c in w) / max(len(w), 1) < 0.5)
    return bad / len(words)


def duplicate_line_ratio(text: str) -> float:
    """C4-style: fraction of lines that are duplicates of an earlier line."""
    lines = [re.sub(r"\s+", " ", ln.strip().lower()) for ln in text.splitlines() if ln.strip()]
    if not lines:
        return 0.0
    seen: dict[str, int] = {}
    dup_lines = 0
    for ln in lines:
        seen[ln] = seen.get(ln, 0) + 1
        if seen[ln] > 1:
            dup_lines += 1
    return dup_lines / len(lines)


def has_excessive_repeated_line(text: str) -> bool:
    """C4: drop if any line appears more than MAX_LINE_OCCURRENCES times."""
    lines = [re.sub(r"\s+", " ", ln.strip().lower()) for ln in text.splitlines() if ln.strip()]
    counts: dict[str, int] = {}
    for ln in lines:
        counts[ln] = counts.get(ln, 0) + 1
        if counts[ln] > MAX_LINE_OCCURRENCES:
            return True
    return False


def check_content_quality(text: str) -> QualityResult:
    words = text.split()
    word_count = len(words)
    paragraph_count = count_paragraphs(text)
    nav_ratio = nav_line_ratio(text)
    mwlen = mean_word_length(words)
    sw_ratio = stopword_ratio(words)
    sym_ratio = symbol_word_ratio(words)
    dup_ratio = duplicate_line_ratio(text)

    base = QualityResult(
        True, None, word_count, paragraph_count, nav_ratio, mwlen, sw_ratio, sym_ratio, dup_ratio
    )

    if word_count < MIN_WORDS:
        return QualityResult(False, "too_short", word_count, paragraph_count, nav_ratio, mwlen, sw_ratio, sym_ratio, dup_ratio)
    if paragraph_count < MIN_PARAGRAPHS:
        return QualityResult(False, "too_few_paragraphs", word_count, paragraph_count, nav_ratio, mwlen, sw_ratio, sym_ratio, dup_ratio)
    if nav_ratio > NAV_LINE_RATIO:
        return QualityResult(False, "nav_heavy", word_count, paragraph_count, nav_ratio, mwlen, sw_ratio, sym_ratio, dup_ratio)

    # Gopher-style
    if mwlen < MIN_MEAN_WORD_LEN or mwlen > MAX_MEAN_WORD_LEN:
        return QualityResult(False, "gopher_mean_word_length", word_count, paragraph_count, nav_ratio, mwlen, sw_ratio, sym_ratio, dup_ratio)
    if word_count >= STOPWORD_MIN_WORDS and sw_ratio < MIN_STOPWORD_RATIO:
        return QualityResult(False, "gopher_low_stopwords", word_count, paragraph_count, nav_ratio, mwlen, sw_ratio, sym_ratio, dup_ratio)
    if sym_ratio > MAX_SYMBOL_WORD_RATIO:
        return QualityResult(False, "gopher_symbol_heavy", word_count, paragraph_count, nav_ratio, mwlen, sw_ratio, sym_ratio, dup_ratio)

    # C4-style
    if dup_ratio > MAX_DUPLICATE_LINE_RATIO:
        return QualityResult(False, "c4_duplicate_lines", word_count, paragraph_count, nav_ratio, mwlen, sw_ratio, sym_ratio, dup_ratio)
    if has_excessive_repeated_line(text):
        return QualityResult(False, "c4_repeated_line", word_count, paragraph_count, nav_ratio, mwlen, sw_ratio, sym_ratio, dup_ratio)

    return base


def check_language(text: str) -> LanguageResult:
    try:
        from langdetect import DetectorFactory, detect_langs

        DetectorFactory.seed = 0
        sample = text[:5000] if len(text) > 5000 else text
        scores = detect_langs(sample)
        if not scores:
            return LanguageResult(False, "lang_low_confidence", None, 0.0)
        top = scores[0]
        if top.lang != TARGET_LANG:
            return LanguageResult(False, "wrong_language", top.lang, top.prob)
        if top.prob < LANG_MIN_CONFIDENCE:
            return LanguageResult(False, "lang_low_confidence", top.lang, top.prob)
        return LanguageResult(True, None, top.lang, top.prob)
    except Exception:
        return LanguageResult(False, "lang_detect_error", None, 0.0)


def timed(fn, *args, **kwargs) -> tuple[object, float]:
    start = time.perf_counter()
    result = fn(*args, **kwargs)
    return result, (time.perf_counter() - start) * 1000
