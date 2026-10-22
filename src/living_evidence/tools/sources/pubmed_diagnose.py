"""Explain a zero-hit PubMed search: which clause empties it.

A Boolean query is split into its top-level AND / NOT blocks and counted
cumulatively with esearch `retmax=0` -- each step counts a prefix of the query
exactly as typed (`A`, `A AND B`, `A AND B NOT C`, ...), so the explainer counts
what the search really ran. The first block whose cumulative count is 0 is the
one that kills the search.
Informational and fail-open: any problem returns None / None counts, never an
exception. No LLM; the fetcher is injected so tests stay offline.
"""
from __future__ import annotations

import json
import re
import time
from collections.abc import Callable

from living_evidence.tools.sources.pubmed import _default_fetch, _esearch_url

_OP = re.compile(r"\s+(AND|NOT)\s+")  # uppercase only: what PubMed treats as operators
_LEADING_NOT = re.compile(r"\s*NOT\s+")
_CLAUSE_CHARS = 90
_LONG_PHRASE_WORDS = 8
_FIELD_PHRASE = re.compile(
    r'"([^"]*)"\s*\[(?:tiab(?::~\d+)?|ti|ab|tw|mh|majr|mesh|title/abstract|all fields|text word)\]',
    re.IGNORECASE)
_WS = re.compile(r"\s+")


def _split(query: str) -> list[tuple[str, str, int]]:
    """(op, text, end) per top-level block; `end` is the block text's end offset in
    `query`. Operators are whitespace-delimited uppercase AND / NOT at depth 0 of
    () and [], outside quotes (whitespace includes newlines)."""
    blocks: list[tuple[str, str, int]] = []
    op, start, depth, in_quote, i = "", 0, 0, False, 0
    lead = _LEADING_NOT.match(query)
    if lead:
        op, start, i = "NOT", lead.end(), lead.end()
    while i < len(query):
        ch = query[i]
        if ch == '"':
            in_quote = not in_quote
        elif not in_quote:
            if ch in "([":
                depth += 1
            elif ch in ")]":
                depth = max(0, depth - 1)
            elif depth == 0 and ch.isspace():
                m = _OP.match(query, i)
                if m:
                    blocks.append((op, query[start:i].strip(), i))
                    op, start = m.group(1), m.end()
                    i = start
                    continue
        i += 1
    blocks.append((op, query[start:].strip(), len(query.rstrip())))
    return [b for b in blocks if b[1]]


def split_blocks(query: str) -> list[tuple[str, str]]:
    """Split on top-level AND / NOT (outside quotes, depth 0 of () and []).
    Returns (op, text); op is "" for the first block, else "AND" or "NOT"
    (a query that starts with NOT keeps that NOT on its first block)."""
    return [(op, text) for op, text, _ in _split(query)]


def suspicious_phrases(query: str) -> list[str]:
    """Quoted, field-tagged phrases that look like sentence fragments: unbalanced
    brackets/parentheses, or long (>= 8 words). De-duplicated, in order."""
    out: list[str] = []
    for m in _FIELD_PHRASE.finditer(query):
        phrase = m.group(1)
        unbalanced = (phrase.count("(") != phrase.count(")")
                      or phrase.count("[") != phrase.count("]"))
        if (unbalanced or len(phrase.split()) >= _LONG_PHRASE_WORDS) and phrase not in out:
            out.append(phrase)
    return out


def count_hits(term: str, *, fetch: Callable[[str], bytes], api_key: str | None) -> int | None:
    """PubMed record count for `term` (esearch, retmax=0), or None on any failure."""
    try:
        data = json.loads(fetch(_esearch_url(term, 0, api_key)))
        return int(data["esearchresult"]["count"])
    except Exception:  # noqa: BLE001 -- informational only; never break a Find run
        return None


def _collapse(text: str) -> str:
    return _WS.sub(" ", text).strip()


def _short(text: str) -> str:
    return text if len(text) <= _CLAUSE_CHARS else text[:_CLAUSE_CHARS - 1].rstrip() + "…"


def _message(culprit: str | None, blocks: list[dict], idx: int | None, phrases: list[str]) -> str:
    if idx is None:
        msg = ("Could not pinpoint a clause that empties the search; the query may be "
               "malformed or PubMed may be temporarily unavailable.")
    else:
        clause = _short(blocks[idx]["text"])
        if culprit == "clause_alone":
            msg = f"This clause matches no PubMed records on its own, so the whole search is empty: {clause}"
        elif culprit == "exclusion" and idx == 0:
            msg = ("This query starts with NOT; PubMed needs a positive clause before an "
                   f"exclusion: {clause}")
        elif culprit == "exclusion":
            msg = f"Everything the earlier clauses found is removed by this exclusion: {clause}"
        elif culprit == "combination":
            msg = ("Each clause matches papers, but adding this clause to the earlier ones leaves "
                   f"none ({blocks[idx - 1]['cumulative']} -> 0): {clause}. The clauses together "
                   "are too narrow — try removing or loosening it.")
        else:  # the clause's own count is unknown, so no cause can be named
            msg = f"Adding this clause leaves no matches: {clause}"
    if phrases:
        shown = ", ".join(f'"{p}"' for p in phrases[:3])
        more = f" and {len(phrases) - 3} more" if len(phrases) > 3 else ""
        msg += f" These look like sentence fragments, not search terms: {shown}{more}."
    return msg


def explain_zero_hits(query: str, *, fetch: Callable[[str], bytes] = _default_fetch,
                      api_key: str | None = None, sleep: Callable[[float], None] = time.sleep,
                      max_blocks: int = 10) -> dict | None:
    """Pinpoint the clause that makes `query` return nothing, or None (fail-open)
    when the query is blank or the very first count fails."""
    if not query or not query.strip():
        return None
    pending = _split(query)[:max_blocks]
    if not pending:
        return None
    phrases = suspicious_phrases(query)
    if pending[0][0] == "NOT":
        # Nothing positive to search before the exclusion; no counts needed.
        blocks = [{"op": "NOT", "text": pending[0][1], "cumulative": None, "alone": None}]
        return {"blocks": blocks, "first_zero_block": 0, "culprit": "exclusion",
                "suspicious_phrases": phrases,
                "message": _message("exclusion", blocks, 0, phrases)}
    gap = 0.12 if api_key else 0.34
    calls = 0

    def count(term: str) -> int | None:
        nonlocal calls
        if calls:
            sleep(gap)
        calls += 1
        return count_hits(term, fetch=fetch, api_key=api_key)

    blocks: list[dict] = []
    first_zero: int | None = None
    culprit: str | None = None
    for k, (op, text, end) in enumerate(pending):
        n = count(_collapse(query[:end]))  # the prefix as typed, not a re-join
        if n is None and k == 0:
            return None
        blocks.append({"op": op, "text": text, "cumulative": n, "alone": None})
        if n is None:
            break  # can't go on without a count; no verdict
        if n == 0:
            first_zero = k
            if op == "NOT":
                culprit = "exclusion"
            elif k == 0:
                blocks[k]["alone"] = 0
                culprit = "clause_alone"
            else:
                alone = count(_collapse(text))
                blocks[k]["alone"] = alone
                culprit = (None if alone is None
                           else "clause_alone" if alone == 0 else "combination")
            break

    return {"blocks": blocks, "first_zero_block": first_zero, "culprit": culprit,
            "suspicious_phrases": phrases,
            "message": _message(culprit, blocks, first_zero, phrases)}
