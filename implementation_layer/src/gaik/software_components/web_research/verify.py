"""Checks in code that a quote stands word for word in a page's text.

The match ignores case, spacing, punctuation, quotation marks, dashes and Unicode
form, using the same word split as Source Tracing, so ``"10 %"`` matches ``10%``
and a curly quote matches a straight one. The words must still follow each other
in the page as in the quote.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

from gaik.software_components._ligatures import expand_ligatures
from gaik.software_components.source_tracing.matching import _NON_WORD, find_run, tokens

MAX_CONTEXT_CHARS = 1200
_TRAILING = set(".,;:!?%)]\"\u201d\u2019'")


def normalize_page(text: str) -> str:
    """The page text in the form quotes are checked against (NFC, ligatures expanded)."""
    return expand_ligatures(unicodedata.normalize("NFC", text))


@dataclass
class IndexedPage:
    """A page's words with where each starts and ends in the normalized text."""

    text: str
    words: list[str]
    spans: list[tuple[int, int]]

    @classmethod
    def of(cls, text: str) -> IndexedPage:
        normalized = normalize_page(text)
        spaced = _NON_WORD.sub(lambda m: " " * len(m.group()), normalized)
        words: list[str] = []
        spans: list[tuple[int, int]] = []
        start = None
        for i, ch in enumerate(spaced + " "):
            if ch != " " and start is None:
                start = i
            elif ch == " " and start is not None:
                words.append(spaced[start:i].lower())
                spans.append((start, i))
                start = None
        words, spans = _rejoin_hyphenated(normalized, words, spans)
        return cls(normalized, words, spans)


_LINE_BREAK_HYPHEN = re.compile(r"[-\u00ad\u2010]\s*\n\s*")


def _rejoin_hyphenated(
    text: str, words: list[str], spans: list[tuple[int, int]]
) -> tuple[list[str], list[tuple[int, int]]]:
    """Join a word split by a hyphen at a line end ("Ryö-\nmintätilaan"), as PDF text has it,
    so a quote that writes the word whole still matches."""
    out_words: list[str] = []
    out_spans: list[tuple[int, int]] = []
    i = 0
    while i < len(words):
        word, (begin, end) = words[i], spans[i]
        while i + 1 < len(words) and _LINE_BREAK_HYPHEN.fullmatch(text[end : spans[i + 1][0]]):
            i += 1
            word, end = word + words[i], spans[i][1]
        out_words.append(word)
        out_spans.append((begin, end))
        i += 1
    return out_words, out_spans


@dataclass
class QuoteMatch:
    excerpt: str
    context: str


def find_quote(page: IndexedPage, quote: str) -> QuoteMatch | None:
    """Where the quote stands in the page, with its paragraph, or ``None``.

    A quote of fewer than three words is not accepted: it would match too much.
    """
    needle = tokens(quote)
    if len(needle) < 3:
        return None
    at = find_run(page.words, needle)
    if at is None:
        return None
    begin = page.spans[at][0]
    end = page.spans[at + len(needle) - 1][1]
    # Keep closing punctuation that belongs to the quoted words (a full stop, a %).
    while end < len(page.text) and page.text[end] in _TRAILING:
        end += 1
    return QuoteMatch(excerpt=page.text[begin:end], context=_paragraph(page.text, begin, end))


def _paragraph(text: str, begin: int, end: int) -> str:
    """The blank-line-separated paragraph around ``[begin, end)``, cut to a bounded size."""
    left = text.rfind("\n\n", 0, begin)
    left = 0 if left < 0 else left + 2
    right = text.find("\n\n", end)
    right = len(text) if right < 0 else right
    if right - left > MAX_CONTEXT_CHARS:
        room = max(0, (MAX_CONTEXT_CHARS - (end - begin)) // 2)
        left = max(left, begin - room)
        right = min(right, end + room)
        # Do not start or end mid-word.
        while left > 0 and not text[left - 1].isspace() and left < begin:
            left += 1
        while right < len(text) and not text[right].isspace() and right > end:
            right -= 1
    return text[left:right].strip()
