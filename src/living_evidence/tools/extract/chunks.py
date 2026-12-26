"""Deterministic, source-linked full-document chunking for claim extraction.

The planner is deliberately model-independent.  It creates one immutable plan
per source-text hash, prefers paragraph/section boundaries, adds bounded
back-context, and records contiguous core ranges whose union covers every
non-whitespace source character.  Model adapters may then process the chunks in
any order without changing their identities.
"""
from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any


DEFAULT_MAX_CHARS = 12_000
DEFAULT_OVERLAP_CHARS = 1_200
DEFAULT_MAX_CHUNKS = 64
# A table dense with estimates is cut at row ends so that no piece holds more than
# this many intervals. One extractor writes about 1,400 characters per estimate, so
# a 65-row table with two hazard ratios a row overran its reply twice (pilot of
# 17 December 2026) and the whole chunk was lost.
DEFAULT_MAX_TABLE_ESTIMATES = 40
_INTERVAL = re.compile(r"\d\.\d+\s*(?:,|-|–|—|−|to)\s*[-−]?\d*\.\d+")


def interval_count(text: str) -> int:
    """How many 'low, high' pairs with decimals a piece of text prints: a cheap
    count of the estimates in a table."""
    return len(_INTERVAL.findall(text))


@dataclass(frozen=True)
class TextBlock:
    index: int
    start_char: int
    end_char: int
    text: str
    kind: str
    section: str | None


@dataclass(frozen=True)
class SourceChunk:
    chunk_id: str
    ordinal: int
    start_char: int
    end_char: int
    core_start_char: int
    core_end_char: int
    section: str | None
    block_start: int
    block_end: int
    text: str
    document_sha256: str

    def reference(self) -> dict[str, Any]:
        value = asdict(self)
        value.pop("text")
        value["characters"] = len(self.text)
        value["sha256"] = hashlib.sha256(self.text.encode("utf-8")).hexdigest()
        return value


@dataclass(frozen=True)
class ChunkPlan:
    document_sha256: str
    characters: int
    non_whitespace_characters: int
    max_chunk_characters: int
    overlap_characters: int
    max_chunks: int
    chunks: tuple[SourceChunk, ...]
    coverage_complete: bool
    covered_non_whitespace_characters: int

    def manifest(self) -> dict[str, Any]:
        return {
            "document_sha256": self.document_sha256,
            "characters": self.characters,
            "non_whitespace_characters": self.non_whitespace_characters,
            "max_chunk_characters": self.max_chunk_characters,
            "overlap_characters": self.overlap_characters,
            "max_chunks": self.max_chunks,
            "chunk_count": len(self.chunks),
            "coverage_complete": self.coverage_complete,
            "covered_non_whitespace_characters": self.covered_non_whitespace_characters,
            "chunks": [chunk.reference() for chunk in self.chunks],
        }


class ChunkPlanError(ValueError):
    """The source cannot be represented within the configured safe budget."""


def _kind(text: str) -> str:
    first = text.lstrip()[:80].lower()
    if first.startswith(("table ", "table\n", "table:")):
        return "table"
    if first.startswith(("figure ", "fig. ", "fig ", "figure\n")):
        return "figure"
    compact = " ".join(text.split())
    heading_terms = (
        "abstract", "introduction", "background", "methods", "method",
        "materials and methods", "patients and methods", "study design",
        "statistical analysis", "results", "discussion", "conclusion",
        "conclusions", "limitations", "funding", "conflicts of interest",
        "data availability", "supplementary material", "references",
    )
    unmarked = compact.lstrip("# ").casefold()
    if compact.startswith("#") or unmarked in heading_terms:
        return "heading"
    return "paragraph"


def text_blocks(text: str) -> list[TextBlock]:
    """Return exact non-empty double-newline-delimited source spans."""
    raw: list[tuple[int, int, str, str]] = []
    cursor = 0
    for separator in re.finditer(r"\n\s*\n", text):
        left, right = cursor, separator.start()
        while left < right and text[left].isspace():
            left += 1
        while right > left and text[right - 1].isspace():
            right -= 1
        if left < right:
            value = text[left:right]
            raw.append((left, right, value, _kind(value)))
        cursor = separator.end()
    left, right = cursor, len(text)
    while left < right and text[left].isspace():
        left += 1
    while right > left and text[right - 1].isspace():
        right -= 1
    if left < right:
        value = text[left:right]
        raw.append((left, right, value, _kind(value)))

    blocks: list[TextBlock] = []
    section: str | None = None
    for index, (start, end, value, kind) in enumerate(raw):
        if kind == "heading":
            section = " ".join(value.split())[:300]
        blocks.append(TextBlock(index, start, end, value, kind, section))
    return blocks


def _safe_cut(text: str, start: int, target: int, hard_end: int) -> int:
    """Prefer a sentence/newline/space near target without creating tiny tails."""
    if target >= hard_end:
        return hard_end
    floor = start + max(1, int((target - start) * 0.70))
    candidates = [
        text.rfind("\n", floor, target + 1),
        text.rfind(". ", floor, target + 1),
        text.rfind("; ", floor, target + 1),
        text.rfind(" ", floor, target + 1),
    ]
    cut = max(candidates)
    if cut < floor:
        return target
    if text[cut:cut + 2] in (". ", "; "):
        cut += 1
    return max(start + 1, cut)


def _table_pieces(block: TextBlock, max_estimates: int) -> list[tuple[int, int]]:
    """Cut a table at row ends so that no piece prints more than max_estimates intervals."""
    pieces: list[tuple[int, int]] = []
    start = position = block.start_char
    count = 0
    for line in block.text.split("\n"):
        found = interval_count(line)
        if position > start and count + found > max_estimates:
            pieces.append((start, position))
            start, count = position, 0
        count += found
        position += len(line) + 1
    pieces.append((start, block.end_char))
    return pieces


def _core_ranges(text: str, blocks: list[TextBlock], max_chars: int,
                 max_table_estimates: int | None = None
                 ) -> list[tuple[int, int, int, int, str | None]]:
    ranges: list[tuple[int, int, int, int, str | None]] = []
    group_start: int | None = None
    group_end: int | None = None
    first_block = last_block = -1
    section: str | None = None
    group_estimates = 0

    def flush() -> None:
        nonlocal group_start, group_end, first_block, last_block, section, group_estimates
        if group_start is not None and group_end is not None:
            ranges.append((group_start, group_end, first_block, last_block, section))
        group_start = group_end = None
        first_block = last_block = -1
        section = None
        group_estimates = 0

    for block in blocks:
        estimates = interval_count(block.text) if max_table_estimates and block.kind == "table" else 0
        dense = bool(max_table_estimates) and estimates > max_table_estimates
        if dense or block.end_char - block.start_char > max_chars:
            flush()
            pieces = (_table_pieces(block, max_table_estimates) if dense
                      else [(block.start_char, block.end_char)])
            for piece_start, piece_end in pieces:
                start = piece_start
                while start < piece_end:
                    cut = _safe_cut(text, start, start + max_chars, piece_end)
                    ranges.append((start, cut, block.index, block.index, block.section))
                    start = cut
            continue
        if group_start is None:
            group_start, group_end = block.start_char, block.end_char
            first_block = last_block = block.index
            section = block.section
            group_estimates = estimates
            continue
        # Several small tables together must not exceed the limit either.
        fits = not (max_table_estimates and estimates
                    and group_estimates + estimates > max_table_estimates)
        if fits and block.end_char - group_start <= max_chars:
            group_end = block.end_char
            last_block = block.index
            group_estimates += estimates
            continue
        flush()
        group_start, group_end = block.start_char, block.end_char
        first_block = last_block = block.index
        section = block.section
        group_estimates = estimates
    flush()
    return ranges


def plan_chunks(text: str | None, *, max_chars: int = DEFAULT_MAX_CHARS,
                overlap_chars: int = DEFAULT_OVERLAP_CHARS,
                max_chunks: int = DEFAULT_MAX_CHUNKS,
                max_table_estimates: int | None = DEFAULT_MAX_TABLE_ESTIMATES) -> ChunkPlan:
    source = text or ""
    if max_chars < 1:
        raise ValueError("max_chars must be positive")
    if overlap_chars < 0 or overlap_chars >= max_chars:
        raise ValueError("overlap_chars must be non-negative and smaller than max_chars")
    if max_chunks < 1:
        raise ValueError("max_chunks must be positive")
    document_sha = hashlib.sha256(source.encode("utf-8")).hexdigest()
    blocks = text_blocks(source)
    cores = _core_ranges(source, blocks, max_chars, max_table_estimates)
    if len(cores) > max_chunks:
        raise ChunkPlanError(
            f"document needs {len(cores)} chunks, exceeding configured maximum {max_chunks}"
        )

    chunks: list[SourceChunk] = []
    previous: SourceChunk | None = None
    for ordinal, (core_start, core_end, block_start, block_end, section) in enumerate(cores, 1):
        start = core_start
        # The rows of a table are not context for what follows them: a chunk that
        # starts inside a table gets the table's heading instead (see
        # table_header_for_chunk), and an overlap never reaches back into a table.
        # Repeating rows only makes the models extract the same estimates twice.
        inside_table = any(b.kind == "table" and b.start_char < core_start < b.end_char
                           for b in blocks)
        if previous is not None and overlap_chars and not inside_table:
            candidate = max(previous.core_start_char, core_start - overlap_chars)
            tables = [b for b in blocks if b.kind == "table"
                      and b.end_char > candidate and b.end_char <= core_start]
            if tables:
                candidate = tables[-1].end_char
            prior_blocks = [b for b in blocks
                            if b.start_char >= candidate and b.end_char <= core_start]
            if prior_blocks:
                candidate = prior_blocks[0].start_char
            start = min(core_start, max(previous.start_char, candidate))
            if core_end - start > max_chars:
                start = core_end - max_chars
        end = core_end
        token = f"{document_sha}:{ordinal}:{core_start}:{core_end}"
        chunk_id = "ch_" + hashlib.sha1(token.encode("utf-8")).hexdigest()[:12]
        chunk = SourceChunk(
            chunk_id=chunk_id, ordinal=ordinal,
            start_char=start, end_char=end,
            core_start_char=core_start, core_end_char=core_end,
            section=section, block_start=block_start, block_end=block_end,
            text=source[start:end], document_sha256=document_sha,
        )
        chunks.append(chunk)
        previous = chunk

    total_non_ws = sum(not c.isspace() for c in source)
    covered_non_ws = sum(
        not c.isspace()
        for start, end, *_rest in cores
        for c in source[start:end]
    )
    coverage_complete = covered_non_ws == total_non_ws
    if source.strip() and (not chunks or not coverage_complete):
        raise ChunkPlanError(
            f"incomplete chunk plan: covered {covered_non_ws}/{total_non_ws} non-whitespace characters"
        )
    return ChunkPlan(
        document_sha256=document_sha,
        characters=len(source),
        non_whitespace_characters=total_non_ws,
        max_chunk_characters=max_chars,
        overlap_characters=overlap_chars,
        max_chunks=max_chunks,
        chunks=tuple(chunks),
        coverage_complete=coverage_complete,
        covered_non_whitespace_characters=covered_non_ws,
    )


# --- Reading context for the extractor ----------------------------------------
# Both helpers return text the extractor reads beside a chunk. Neither changes a
# chunk, so chunk identities, quotes and offsets still refer to the source.

TABLE_HEADER_MAX_CHARS = 1_500
_TABLE_HEADER_ROWS = 2       # rendered tables do not mark header rows; two cover most
_TABLE_HEADER_MAX_LINES = 6
STUDY_CONTEXT_MAX_CHARS = 18_000
_NUMBERING = re.compile(r"^(?:[0-9]+(?:\.[0-9]+)*\.?|[ivxlc]+\.)\s+")
_SKIPPED_SECTIONS = frozenset({"introduction", "background", "introduction and background",
                               "background and aims", "background and objectives"})
_RESULTS_SECTIONS = frozenset({"results", "results and discussion", "findings"})
_METHODS_SECTIONS = frozenset({"methods", "method", "materials and methods",
                               "methods and materials", "patients and methods",
                               "subjects and methods", "participants and methods",
                               "research design and methods", "study design and methods"})


def _heading_name(value: str) -> str:
    """'## 3.1. Results of X' -> 'results of x'."""
    name = " ".join(value.lstrip().lstrip("#").split()).casefold()
    return _NUMBERING.sub("", name).rstrip(":. ")


def _heading_level(value: str) -> int:
    stripped = value.lstrip()
    return max(1, len(stripped) - len(stripped.lstrip("#")))


def table_header_for_chunk(source: str | None, chunk: SourceChunk, *,
                           max_chars: int = TABLE_HEADER_MAX_CHARS) -> str | None:
    """The opening lines of the table this chunk starts inside, or None.

    A table longer than one chunk is cut into pieces, and every piece after the
    first loses the table's label, caption and column headings, so its rows are
    bare numbers. This returns those opening lines (label and caption, then the
    first rows, which carry the column headings) for the extractor to read
    beside the chunk."""
    text = source or ""
    for block in text_blocks(text):
        if block.kind != "table" or not block.start_char < chunk.start_char < block.end_char:
            continue
        header: list[str] = []
        rows = 0
        for line in block.text.split("\n")[:_TABLE_HEADER_MAX_LINES]:
            if " | " in line:
                if rows >= _TABLE_HEADER_ROWS:
                    break
                rows += 1
            header.append(line)
        value = "\n".join(header).strip()
        if len(value) > max_chars:
            value = value[:max_chars].rstrip() + " …"
        return value or None
    return None


def study_context_source(source: str | None, *,
                         max_chars: int = STUDY_CONTEXT_MAX_CHARS) -> str:
    """The part of a paper that says who was compared with whom.

    Everything before the Results heading (title, abstract, methods), leaving
    out the Introduction or Background and their subsections, which describe
    other studies. Without a Results heading, the same rule from the start of
    the text. Capped at `max_chars`.

    A structured abstract prints its own "Results" line, which PDF text shows
    as a heading. A Results heading with a Methods heading and then another
    Results heading still to come is the abstract's: reading goes on to the
    paper's own Results. (Stopping there sent one paper's title page alone.)"""
    blocks = list(text_blocks(source or ""))
    names = [_heading_name(b.text) if b.kind == "heading" else None for b in blocks]
    paper_results = len(blocks)          # blocks from here on are the paper's Results
    for index, name in enumerate(names):
        if name not in _RESULTS_SECTIONS:
            continue
        methods = next((i for i in range(index + 1, len(names))
                        if names[i] in _METHODS_SECTIONS), None)
        if methods is None or not any(n in _RESULTS_SECTIONS for n in names[methods + 1:]):
            paper_results = index
            break
    kept: list[str] = []
    skip_level: int | None = None
    for index, block in enumerate(blocks):
        if index >= paper_results:
            break
        if block.kind == "heading":
            name, level = names[index], _heading_level(block.text)
            if skip_level is not None and level <= skip_level:
                skip_level = None
            if skip_level is None and name in _SKIPPED_SECTIONS:
                skip_level = level
        if skip_level is None:
            kept.append(block.text)
    return "\n\n".join(kept)[:max_chars]


def _quotes(draft: dict[str, Any]) -> list[tuple[str, str]]:
    result: list[tuple[str, str]] = []
    for name in ("population", "intervention", "comparator", "outcome", "finding"):
        value = draft.get(name)
        if isinstance(value, dict) and isinstance(value.get("quote"), str):
            quote = value["quote"].strip()
            if quote:
                result.append((name, quote))
    return result


_SOURCE_EQUIVALENTS = str.maketrans({
    "\u2212": "-", "\u2010": "-", "\u2011": "-", "\u2012": "-",
    "\u2013": "-", "\u2014": "-", "\u2015": "-",
    "\u2018": "'", "\u2019": "'", "\u201c": '"', "\u201d": '"',
})


def _canonical_with_offsets(value: str) -> tuple[str, list[int]]:
    """Normalize harmless rendering differences while retaining source offsets."""
    characters: list[str] = []
    offsets: list[int] = []
    source_offset = 0
    while source_offset < len(value):
        source_character = value[source_offset]
        if source_character in {"\u00ad", "\u200b", "\ufeff"}:
            source_offset += 1
            if source_character == "\u00ad":
                # A soft hyphen marks where the printer broke a word. At a line
                # end the word goes on in the next line: ``second\u00ad\nary``
                # is ``secondary``, so the line break is not a space.
                probe, line_break = source_offset, False
                while probe < len(value) and value[probe].isspace():
                    line_break = line_break or value[probe] in "\r\n"
                    probe += 1
                if line_break and probe < len(value) and value[probe].isalnum():
                    source_offset = probe
            continue
        if source_character.isspace():
            whitespace_start = source_offset
            contains_line_break = False
            while source_offset < len(value) and value[source_offset].isspace():
                contains_line_break = contains_line_break or value[source_offset] in "\r\n"
                source_offset += 1
            next_character = value[source_offset] if source_offset < len(value) else ""
            # PDF renderers often leave a printed line-end hyphen followed by
            # a newline. Fold only that whitespace so ``GLP-\n1RA`` safely
            # matches ``GLP-1RA`` while offsets still slice the original text.
            line_wrapped_hyphen = (
                contains_line_break and characters and characters[-1] == "-"
                and bool(next_character) and next_character.isalnum()
            )
            if not line_wrapped_hyphen and characters and characters[-1] != " ":
                characters.append(" ")
                offsets.append(whitespace_start)
            continue
        expanded = unicodedata.normalize("NFKC", source_character)
        expanded = expanded.translate(_SOURCE_EQUIVALENTS).casefold()
        for character in expanded:
            characters.append(character)
            offsets.append(source_offset)
        source_offset += 1
    if characters and characters[-1] == " ":
        characters.pop()
        offsets.pop()
    return "".join(characters), offsets


# A quote shorter than this (without its spaces) is never matched loosely.
LOOSE_QUOTE_MIN_CHARS = 20


def _loose_with_offsets(canonical: str, offsets: list[int]) -> tuple[str, list[int]]:
    """A canonical text without its spaces and without the hyphens that join
    two letters, each kept character still pointing at its place in the source.

    For the differences a line break leaves in text taken from a PDF. A word
    hyphenated at a line end prints as ``pancre-`` + ``atitis``; a converter
    that joins lines can turn ``all-`` + ``cause`` into ``allcause``; a model
    asked to quote writes the word as it reads it. Letters, digits, decimal
    points, signs and every other mark must still be the same, in the same
    order, so this is not a fuzzy match.
    """
    kept = [(c, o) for c, o in zip(canonical, offsets) if c != " "]
    characters: list[str] = []
    places: list[int] = []
    for index, (character, place) in enumerate(kept):
        if (character == "-" and 0 < index < len(kept) - 1
                and kept[index - 1][0].isalpha() and kept[index + 1][0].isalpha()):
            continue
        characters.append(character)
        places.append(place)
    return "".join(characters), places


def _positions(haystack: str, needle: str) -> list[int]:
    positions: list[int] = []
    cursor = 0
    while True:
        position = haystack.find(needle, cursor)
        if position < 0:
            return positions
        positions.append(position)
        cursor = position + max(1, len(needle))


def source_quote_matches(source: str, quote: str, *, unique: bool = False
                         ) -> list[tuple[int, int]]:
    """Return exact source ranges equal after safe Unicode/whitespace folding.

    Returned ranges always slice the original source; normalized/model text is
    never stored as if it were a verbatim source span. When that finds nothing,
    a quote of at least LOOSE_QUOTE_MIN_CHARS characters is looked for again
    with spaces and word-joining hyphens ignored (see `_loose_with_offsets`).
    """
    needle, needle_offsets = _canonical_with_offsets(quote.strip())
    haystack, offsets = _canonical_with_offsets(source)
    if not needle or not offsets:
        return []
    positions = _positions(haystack, needle)
    if not positions:
        loose_needle, _ = _loose_with_offsets(needle, needle_offsets)
        if len(loose_needle) < LOOSE_QUOTE_MIN_CHARS:
            return []
        haystack, offsets = _loose_with_offsets(haystack, offsets)
        needle = loose_needle
        positions = _positions(haystack, needle)
    if unique and len(positions) != 1:
        return []
    return [(offsets[position], offsets[position + len(needle) - 1] + 1)
            for position in positions]


def _source_span(field: str, chunk: SourceChunk, start: int, end: int
                 ) -> dict[str, Any]:
    return {
        "field": field, "quote": chunk.text[start:end],
        "chunk_id": chunk.chunk_id, "section": chunk.section,
        "document_sha256": chunk.document_sha256,
        "start_char": chunk.start_char + start,
        "end_char": chunk.start_char + end, "valid": True,
    }


def _best_ellipsis_fragment(quote: str, chunk: SourceChunk
                            ) -> dict[str, Any] | None:
    fragments = [part.strip() for part in re.split(r"(?:\.{3,}|\u2026)", quote)
                 if len(" ".join(part.split())) >= 12]
    if len(fragments) < 2:
        return None
    candidates: list[tuple[int, int]] = []
    cursor = 0
    for fragment in fragments:
        matches = [(start, end) for start, end in source_quote_matches(
            chunk.text[cursor:], fragment)][:1]
        if not matches:
            return None
        start, end = matches[0]
        start += cursor
        end += cursor
        candidates.append((start, end))
        cursor = end
    start, end = max(candidates, key=lambda pair: pair[1] - pair[0])
    return _source_span("", chunk, start, end)


def _set_field_quote(draft: dict[str, Any], field: str, quote: str) -> None:
    value = draft.get(field)
    if isinstance(value, dict):
        value = dict(value)
        value["quote"] = quote
        draft[field] = value


def anchor_draft(draft: dict[str, Any], chunk: SourceChunk) -> dict[str, Any]:
    """Attach exact source spans; unresolved model quotes are review flags.

    Existing underscore provenance is intentionally discarded.  A model may
    echo or rewrite an input draft during adjudication, but only deterministic
    matching against the persisted source is allowed to mint a valid anchor.
    """
    anchored = dict(draft)
    evidence: list[dict[str, Any]] = []
    review = list(anchored.get("_review") or [])
    for field, quote in _quotes(anchored):
        matches = source_quote_matches(chunk.text, quote)
        if not matches:
            fragment = _best_ellipsis_fragment(quote, chunk)
            if fragment is not None:
                fragment["field"] = field
                evidence.append(fragment)
                _set_field_quote(anchored, field, fragment["quote"])
                review.append(f"source quote repaired from ellipsis: {field}")
                continue
            review.append(f"unresolved source quote: {field}")
            evidence.append({
                "field": field, "quote": quote, "chunk_id": chunk.chunk_id,
                "section": chunk.section, "document_sha256": chunk.document_sha256,
                "start_char": None, "end_char": None, "valid": False,
            })
            continue
        local_start, local_end = matches[0]
        span = _source_span(field, chunk, local_start, local_end)
        evidence.append(span)
        if span["quote"] != quote:
            _set_field_quote(anchored, field, span["quote"])
            review.append(f"source quote normalized to verbatim text: {field}")
    if not evidence:
        review.append("missing source evidence anchor")
    anchored["_source_evidence"] = _dedupe_dicts(evidence)
    anchored["_review"] = sorted(set(review))
    anchored["_source_chunk"] = chunk.reference()
    return anchored


def repair_draft_evidence(draft: dict[str, Any], plan: ChunkPlan,
                          source_text: str) -> dict[str, Any]:
    """Repair unresolved spans against the immutable full document.

    Chunk-local safe normalization is preferred. A document-wide relocation is
    accepted only when the normalized quote has exactly one occurrence.
    """
    repaired = dict(draft)
    evidence: list[dict[str, Any]] = []
    review = list(repaired.get("_review") or [])
    chunks = {chunk.chunk_id: chunk for chunk in plan.chunks}
    for span in list(repaired.get("_source_evidence") or []):
        if not isinstance(span, dict) or span.get("valid"):
            evidence.append(span)
            continue
        field = str(span.get("field") or "unknown")
        replacement = repair_evidence_span(span, plan, source_text, chunks=chunks)
        if replacement is None:
            evidence.append(span)
            continue
        evidence.append(replacement)
        _set_field_quote(repaired, field, replacement["quote"])
        review.append(f"source quote deterministically repaired: {field}")
        unresolved = f"unresolved source quote: {field}"
        review = [reason for reason in review if reason != unresolved]
    repaired["_source_evidence"] = _dedupe_dicts(evidence)
    repaired["_review"] = sorted(set(review))
    return repaired


def repair_evidence_span(span: dict[str, Any], plan: ChunkPlan,
                         source_text: str, *,
                         chunks: dict[str, SourceChunk] | None = None
                         ) -> dict[str, Any] | None:
    """Return an exact replacement for one invalid span, or ``None``.

    This function deliberately refuses general fuzzy matching. It accepts only
    reversible normalization, ordered ellipsis fragments within the referenced
    chunk, or a unique document-wide normalized match.
    """
    if not isinstance(span, dict) or span.get("valid"):
        return dict(span) if isinstance(span, dict) else None
    field = str(span.get("field") or "unknown")
    quote = str(span.get("quote") or "")
    by_id = chunks or {chunk.chunk_id: chunk for chunk in plan.chunks}
    chunk = by_id.get(span.get("chunk_id"))
    if chunk is not None:
        matches = source_quote_matches(chunk.text, quote)
        if matches:
            return _source_span(field, chunk, *matches[0])
        replacement = _best_ellipsis_fragment(quote, chunk)
        if replacement is not None:
            replacement["field"] = field
            return replacement
    matches = source_quote_matches(source_text, quote, unique=True)
    if not matches:
        return None
    document_start, document_end = matches[0]
    owner = next((candidate for candidate in plan.chunks
                  if candidate.core_start_char <= document_start <
                  candidate.core_end_char), None)
    if owner is None:
        return None
    return {
        "field": field, "quote": source_text[document_start:document_end],
        "chunk_id": owner.chunk_id, "section": owner.section,
        "document_sha256": plan.document_sha256,
        "start_char": document_start, "end_char": document_end,
        "valid": True,
    }


def _dedupe_dicts(values: list[dict[str, Any]]) -> list[dict[str, Any]]:
    found: dict[str, dict[str, Any]] = {}
    for value in values:
        found.setdefault(json.dumps(value, sort_keys=True, ensure_ascii=False, default=str), value)
    return list(found.values())


def _norm(value: Any) -> Any:
    if isinstance(value, str):
        return " ".join(value.casefold().split())
    if isinstance(value, list):
        return [_norm(v) for v in value]
    if isinstance(value, dict):
        return {k: _norm(v) for k, v in sorted(value.items())
                if v not in (None, "", [], {}) and k not in {"quote", "confidence"}}
    return value


def _label(draft: dict[str, Any], name: str) -> str:
    value = draft.get(name)
    return _norm(value.get("label", "")) if isinstance(value, dict) else ""


def _identity(draft: dict[str, Any]) -> tuple[str, ...]:
    attrs = draft.get("estimate_attributes") or {}
    estimand = draft.get("estimand") or {}
    return (
        str(_norm(draft.get("frame") or "")),
        _label(draft, "population"), _label(draft, "intervention"),
        _label(draft, "comparator"), _label(draft, "outcome"),
        str(_norm(attrs.get("analysis_id") or "")),
        str(_norm(attrs.get("arm_ids") or [])),
        str(_norm(attrs.get("comparison_direction") or "")),
        str(_norm(attrs.get("analysis_population") or estimand.get("analysis_population") or "")),
        str(_norm(attrs.get("time_frame") or estimand.get("time_frame") or "")),
        str(_norm(attrs.get("outcome_measure") or estimand.get("outcome_measure") or "")),
    )


def _signature(draft: dict[str, Any]) -> str:
    kept = {k: v for k, v in draft.items()
            if not k.startswith("_") and k not in {"synthesis", "transparency"}}
    return json.dumps(_norm(kept), sort_keys=True, ensure_ascii=False, default=str)


def _merge_metadata(values: list[dict[str, Any]], prefix: str
                    ) -> tuple[dict[str, Any], list[str]]:
    merged: dict[str, Any] = {}
    conflicts: list[str] = []
    for value in values:
        for key, candidate in value.items():
            if candidate in (None, "", [], {}):
                continue
            if key not in merged or merged[key] in (None, "", [], {}):
                merged[key] = candidate
            elif isinstance(merged[key], list) and isinstance(candidate, list):
                merged[key] = list(dict.fromkeys([*merged[key], *candidate]))
            elif _norm(merged[key]) != _norm(candidate):
                conflicts.append(f"{prefix}.{key}: {merged[key]!r} != {candidate!r}")
    return merged, conflicts


def consolidate_drafts(drafts: list[dict[str, Any]]
                       ) -> tuple[list[dict[str, Any]], list[str]]:
    """Conservatively merge equivalent overlap drafts and surface conflicts."""
    metadata_values = {
        name: [d[name] for d in drafts if isinstance(d.get(name), dict)]
        for name in ("synthesis", "transparency")
    }
    metadata_sources = _dedupe_dicts([
        {"field": name, "source_chunk": draft["_source_chunk"]}
        for draft in drafts
        for name in ("synthesis", "transparency")
        if isinstance(draft.get(name), dict) and isinstance(draft.get("_source_chunk"), dict)
    ])
    output: list[dict[str, Any]] = []
    position: dict[tuple[tuple[str, ...], str], int] = {}
    identities: dict[tuple[str, ...], list[int]] = {}
    for incoming in drafts:
        draft = dict(incoming)
        ident = _identity(draft)
        signature = _signature(draft)
        key = (ident, signature)
        if key in position:
            index = position[key]
            current = dict(output[index])
            current["_source_evidence"] = _dedupe_dicts([
                *list(current.get("_source_evidence") or []),
                *list(draft.get("_source_evidence") or []),
            ])
            current["_review"] = sorted(set([
                *list(current.get("_review") or []),
                *list(draft.get("_review") or []),
            ]))
            output[index] = current
            continue
        same_identity = identities.get(ident, [])
        if same_identity:
            reason = "cross-chunk claim conflict: same identity with differing content"
            draft["_review"] = sorted(set([*list(draft.get("_review") or []), reason]))
            for index in same_identity:
                prior = dict(output[index])
                prior["_review"] = sorted(set([*list(prior.get("_review") or []), reason]))
                output[index] = prior
        position[key] = len(output)
        identities.setdefault(ident, []).append(len(output))
        output.append(draft)

    conflicts: list[str] = []
    for name in ("synthesis", "transparency"):
        values = metadata_values[name]
        merged, found = _merge_metadata(values, name)
        conflicts.extend(found)
        for draft in output:
            draft.pop(name, None)
        if merged and output:
            output[0][name] = merged
    if conflicts and output:
        output[0]["_study_metadata_conflicts"] = conflicts
        output[0]["_review"] = sorted(set([
            *list(output[0].get("_review") or []), "study metadata conflict",
        ]))
    if metadata_sources and output:
        output[0]["_study_metadata_sources"] = metadata_sources
    return output, conflicts


def claim_evidence_context(claim: Any, source_text: str | None, *,
                           window_chars: int = 2_000,
                           max_chars: int = DEFAULT_MAX_CHARS
                           ) -> tuple[str | None, str | None]:
    """Resolve source-linked local context for verification.

    New Claims use exact EvidenceSpan offsets bound to a document hash.  Legacy
    Claims get a whole-document quote search and are accepted only when the
    source is itself bounded; a long source with neither anchors nor locatable
    quotes is never silently reduced to its prefix.

    When the finding's own quote could not be located (text taken from a PDF:
    a sentence broken by a caption or running head, a table row put together
    from its cells), the places where the claim's estimate and interval are
    printed are added, ahead of the other spans. Without them the verifier read
    windows around the population or outcome quotes only, never saw the result
    and called real results unsupported (2026-12-19: 18 of 139 claims in the
    first six studies of the full run; all 18 were verified once the passage
    was shown). A number printed nowhere adds nothing, so a claim whose numbers
    are not in the paper stays unsupported.

    The same places are added when the finding's quote was located but what is
    shown does not print the numbers: the quote is a figure caption or a prose
    line, and the result is in a table or a figure reading further on
    (2026-12-19, re-verification of the 94 papers: 15 of the 76 claims not
    verified, 4 of them verified before). When what is shown already prints the
    numbers, it stays exactly as it was.
    """
    source = source_text or ""
    if not source:
        return None, "source text is empty"
    source_sha = hashlib.sha256(source.encode("utf-8")).hexdigest()
    ranges: list[tuple[int, int]] = []
    printed: list[tuple[int, int]] = []
    estimate_spans: list[tuple[int, int]] = []
    finding_located = False

    def around(spans: list[tuple[int, int]]) -> list[tuple[int, int]]:
        return [(max(0, start - window_chars), min(len(source), end + window_chars))
                for start, end in spans]

    evidence = list(getattr(claim, "evidence", None) or [])
    if evidence:
        for item in evidence:
            if not getattr(item, "valid", False):
                continue
            if getattr(item, "document_sha256", None) != source_sha:
                return None, "claim evidence is bound to a different source version"
            start = getattr(item, "start_char", None)
            end = getattr(item, "end_char", None)
            quote = getattr(item, "quote", None)
            if not isinstance(start, int) or not isinstance(end, int) or not quote:
                continue
            if start < 0 or end > len(source) or start >= end or source[start:end] != quote:
                return None, "claim evidence offset or quote is stale"
            ranges.append((max(0, start - window_chars), min(len(source), end + window_chars)))
            finding_located = finding_located or getattr(item, "field", None) == "finding"
        estimate_spans = printed_estimate_spans(getattr(claim, "finding", None), source)
        if not finding_located:
            printed = around(estimate_spans)
        if not ranges and not printed:
            return None, "claim has no valid source evidence span"
    else:
        quotes: list[str] = []
        for name in ("population", "intervention", "comparator", "outcome"):
            facet = getattr(claim, name, None)
            quote = getattr(facet, "quote", None) if facet is not None else None
            if isinstance(quote, str) and quote:
                quotes.append(quote)
        finding = getattr(claim, "finding", None)
        finding_quote = getattr(finding, "quote", None) if finding is not None else None
        if isinstance(finding_quote, str) and finding_quote:
            quotes.append(finding_quote)
        for quote in quotes:
            start = source.find(quote)
            if start >= 0:
                ranges.append((max(0, start - window_chars),
                               min(len(source), start + len(quote) + window_chars)))
        if not ranges:
            if len(source) <= max_chars:
                return source, None
            return None, "long source has no resolvable Claim evidence"

    def shown(estimate_windows: list[tuple[int, int]]) -> list[tuple[int, int]]:
        # The passages that print the estimate come first, so the budget cannot cut
        # them; each stretch of the source is shown once.
        merged = _merge_ranges(estimate_windows + ranges)
        with_estimate = [m for m in merged
                         if any(s < m[1] and e > m[0] for s, e in estimate_windows)]
        stretches: list[tuple[int, int]] = []
        used = 0
        for start, end in with_estimate + [m for m in merged if m not in with_estimate]:
            allowance = max_chars - used
            if allowance <= 0:
                break
            stop = min(end, start + allowance)
            stretches.append((start, stop))
            used += stop - start
        return stretches

    stretches = shown(printed)
    if finding_located and estimate_spans and not any(
            printed_estimate_spans(getattr(claim, "finding", None), source[start:stop])
            for start, stop in stretches):
        # The quote was found, but nothing shown prints the claim's numbers. What is
        # shown is searched itself: numbers that many table rows share are listed for
        # their first three places only, and the quote's own row can be a later one.
        stretches = shown(around(estimate_spans))
    if not stretches:
        return None, "evidence context exceeded configured verifier budget"
    return "\n\n".join(f"[source characters {start}:{stop}]\n{source[start:stop]}"
                       for start, stop in stretches), None


def _merge_ranges(ranges: list[tuple[int, int]]) -> list[list[int]]:
    merged: list[list[int]] = []
    for start, end in sorted(ranges):
        if merged and start <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    return merged


_MAX_PRINTED_SPANS = 3


def _printed_forms(number: float, scale: int, suffix: str) -> list[str]:
    """How a paper may print a number: with trailing zeros ("0.9" as "0.90"),
    without the leading zero (".63"), or as a percentage of it ("-3.2%" for a
    risk difference of -0.032). The sign is left out: it only locates the text."""
    x = abs(float(number)) * scale
    raw = f"{x:.6f}".rstrip("0").rstrip(".") or "0"
    decimals = len(raw.split(".")[1]) if "." in raw else 0
    forms = {raw} | {f"{x:.{k}f}" for k in range(decimals, 4)}
    forms |= {form[1:] for form in forms if form.startswith("0.")}
    return sorted((form + suffix for form in forms), key=len, reverse=True)


def _number_pattern(forms: list[str]) -> re.Pattern[str]:
    # not inside a longer number: "0.9" must not be found in "0.95" or "10.9"
    return re.compile(r"(?<![\d.])(?:" + "|".join(re.escape(f) for f in forms) + r")(?!\d)")


def _decimal_points(source: str) -> str:
    """Some journals print the decimal point as a middle dot ("0·63"). One
    character for one, so positions in the result are positions in the source."""
    return source.replace("\u00b7", ".")


def interval_printed(finding: Any, source: str | None) -> bool | None:
    """Does the source print this finding's confidence interval: the lower bound
    followed within 30 characters by the upper bound, as given, with trailing
    zeros, without the leading zero, or as percentages. None when the finding
    has no interval or there is no source (nothing to check).

    Extractors sometimes write an interval the paper does not print: the average
    of a printed range, an interval from the neighbouring comparison, a number
    put on a conclusion sentence. Two verifiers accepted 9 such claims among the
    3,159 verified claims with an interval in the 94-paper run of 2026-12-19;
    every claim this check flagged there and on the five dev papers was one of
    those, none a format it does not know."""
    interval = getattr(finding, "ci", None)
    if not source or not isinstance(interval, (list, tuple)) or len(interval) != 2 \
            or any(bound is None for bound in interval):
        return None
    text = _decimal_points(source)
    for scale, suffix in ((1, ""), (100, "%"), (100, "")):
        low = _number_pattern(_printed_forms(interval[0], scale, suffix))
        high = _number_pattern(_printed_forms(interval[1], scale, suffix))
        for match in low.finditer(text):
            upper = high.search(text, match.end())
            if upper is not None and upper.start() <= match.end() + 30:
                return True
    return False


def printed_estimate_spans(finding: Any, source: str) -> list[tuple[int, int]]:
    """Where the source prints this finding's estimate with its interval: the
    estimate within 60 characters before the lower bound and the upper bound
    within 30 characters after it, as in "HR 0.63 (95% CI 0.58-0.68)",
    ".63 (.58-.68)" or a table cell. At most three places; none when the finding
    has no value or interval, or when the numbers are not printed like that."""
    value = getattr(finding, "value", None)
    interval = getattr(finding, "ci", None)
    if value is None or not isinstance(interval, (list, tuple)) or len(interval) != 2 \
            or any(bound is None for bound in interval):
        return []
    source = _decimal_points(source)
    # as given; as percentages ("-3.2% (-3.7%, -2.7%)"); as percentages with one sign
    # for the whole interval ("-3.2 (-3.7 to -2.7)%")
    for scale, suffix in ((1, ""), (100, "%"), (100, "")):
        low = _number_pattern(_printed_forms(interval[0], scale, suffix))
        high = _number_pattern(_printed_forms(interval[1], scale, suffix))
        estimate = _number_pattern(_printed_forms(value, scale, suffix))
        spans: list[tuple[int, int]] = []
        for match in low.finditer(source):
            upper = high.search(source, match.end())
            if upper is None or upper.start() > match.end() + 30:
                continue
            first = next((m for m in estimate.finditer(source, max(0, match.start() - 60))
                          if m.end() <= match.start()), None)
            if first is None:
                continue
            spans.append((first.start(), upper.end()))
            if len(spans) == _MAX_PRINTED_SPANS:
                break
        if spans:
            return spans
    return []


_REDO_MARK = "redo-started"          # not .json: never taken for a saved answer


def redo_started(checkpoint_root: Path) -> bool:
    """True while a study being read again has not finished."""
    return (Path(checkpoint_root) / _REDO_MARK).is_file()


def start_redo(checkpoint_root: Path, label: str) -> int:
    """Set a study's saved answers aside so that it is read again in full. They are
    moved to replaced/<label>, not deleted. After a redo that stopped part way nothing
    is moved: the answers it already paid for are used. Returns how many were moved."""
    root = Path(checkpoint_root)
    if redo_started(root):
        return 0
    saved = sorted(root.glob("*.json"))          # the chunks and the study summary card
    if saved:
        aside = root / "replaced" / label
        aside.mkdir(parents=True, exist_ok=True)
        for path in saved:
            path.replace(aside / path.name)
    root.mkdir(parents=True, exist_ok=True)
    (root / _REDO_MARK).write_text(label, encoding="utf-8")
    return len(saved)


def finish_redo(checkpoint_root: Path) -> None:
    (Path(checkpoint_root) / _REDO_MARK).unlink(missing_ok=True)


def mark_chunk_checkpoints_failed(checkpoint_root: Path | None, error: str) -> int:
    """Make a study's cached chunk results ineligible for reuse.

    Used when the model's output for a study turns out to be unusable after it
    was cached: the next run must call the model again, not replay the cache.
    The files are kept as the record of what was returned. Returns how many
    cached successes were marked.
    """
    if checkpoint_root is None or not Path(checkpoint_root).is_dir():
        return 0
    marked = 0
    for path in sorted(Path(checkpoint_root).glob("*.json")):
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(payload, dict) or payload.get("status") != "success":
            continue
        payload.update({"status": "failure", "error": error})
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(path)
        marked += 1
    return marked
