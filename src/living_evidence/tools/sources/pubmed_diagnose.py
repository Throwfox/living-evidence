"""Explain a zero-hit PubMed search: which clause empties it.

A Boolean query is split into its top-level AND / NOT blocks and counted
cumulatively (`A`, `A AND B`, `A AND B NOT C`, ...) with esearch `retmax=0`, so
the first block whose cumulative count is 0 is the one that kills the search.
Informational and fail-open: any problem returns None / None counts, never an
exception. No LLM; the fetcher is injected so tests stay offline.
"""
from __future__ import annotations

import json
import re
import time
from collections.abc import Callable

from living_evidence.tools.sources.pubmed import _default_fetch, _esearch_url

_OPS = (" AND ", " NOT ")
_CLAUSE_CHARS = 90
_LONG_PHRASE_WORDS = 8
_FIELD_PHRASE = re.compile(r'"([^"]*)"\s*\[(?:tiab|ti|ab|tw|mh)\]', re.IGNORECASE)


def split_blocks(query: str) -> list[tuple[str, str]]:
    """Split on top-level ` AND ` / ` NOT ` (outside quotes, depth 0 of () and [])."""
    blocks: list[tuple[str, str]] = []
    op, start, depth, in_quote, i = "", 0, 0, False, 0
    while i < len(query):
        ch = query[i]
        if ch == '"':
            in_quote = not in_quote
        elif not in_quote:
            if ch in "([":
                depth += 1
            elif ch in ")]":
                depth = max(0, depth - 1)
            elif depth == 0:
                found = next((o for o in _OPS if query.startswith(o, i)), None)
                if found:
                    blocks.append((op, query[start:i].strip()))
                    op, start = found.strip(), i + len(found)
                    i = start
                    continue
        i += 1
    blocks.append((op, query[start:].strip()))
    return [(o, t) for o, t in blocks if t]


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


def _wrapped(text: str) -> bool:
    """True when one pair of parentheses encloses the whole text."""
    if not (text.startswith("(") and text.endswith(")")):
        return False
    depth, in_quote = 0, False
    for i, ch in enumerate(text):
        if ch == '"':
            in_quote = not in_quote
        elif not in_quote:
            depth += ch == "("
            depth -= ch == ")"
            if depth == 0 and i < len(text) - 1:
                return False
    return True


def _operand(text: str) -> str:
    # PubMed evaluates left to right, so an un-parenthesised `b OR c` block must be
    # wrapped or `a AND b OR c` would silently mean `(a AND b) OR c`.
    return text if _wrapped(text) or " OR " not in text else f"({text})"


def _short(text: str) -> str:
    return text if len(text) <= _CLAUSE_CHARS else text[:_CLAUSE_CHARS - 1].rstrip() + "…"


def _message(culprit: str | None, blocks: list[dict], idx: int | None, phrases: list[str]) -> str:
    if culprit is None or idx is None:
        msg = ("Could not pinpoint a clause that empties the search; the query may be "
               "malformed or PubMed may be temporarily unavailable.")
    else:
        clause = _short(blocks[idx]["text"])
        if culprit == "clause_alone":
            msg = f"This clause matches no PubMed records on its own, so the whole search is empty: {clause}"
        elif culprit == "exclusion":
            msg = f"Everything the earlier clauses found is removed by this exclusion: {clause}"
        else:
            msg = ("Each clause matches papers, but adding this clause to the earlier ones leaves "
                   f"none ({blocks[idx - 1]['cumulative']} -> 0): {clause}. The clauses together "
                   "are too narrow — try removing or loosening it.")
    if phrases:
        shown = ", ".join(f'"{p}"' for p in phrases[:3])
        msg += f" These look like sentence fragments, not search terms: {shown} (showing up to 3)."
    return msg


def explain_zero_hits(query: str, *, fetch: Callable[[str], bytes] = _default_fetch,
                      api_key: str | None = None, sleep: Callable[[float], None] = time.sleep,
                      max_blocks: int = 10) -> dict | None:
    """Pinpoint the clause that makes `query` return nothing, or None (fail-open)
    when the query is blank or the very first count fails."""
    if not query or not query.strip():
        return None
    pending = split_blocks(query)[:max_blocks]
    if not pending:
        return None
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
    cumulative_term = ""
    for k, (op, text) in enumerate(pending):
        cumulative_term = (_operand(text) if k == 0
                           else f"{cumulative_term} {op} {_operand(text)}")
        n = count(cumulative_term)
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
                alone = count(_operand(text))
                blocks[k]["alone"] = alone
                culprit = (None if alone is None
                           else "clause_alone" if alone == 0 else "combination")
            break

    phrases = suspicious_phrases(query)
    return {"blocks": blocks, "first_zero_block": first_zero, "culprit": culprit,
            "suspicious_phrases": phrases,
            "message": _message(culprit, blocks, first_zero, phrases)}
