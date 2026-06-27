"""Bootstrap vocabulary from a store's existing claims.

collect_labels gathers the distinct facet labels per dimension; seed_vocab hands
them to a clusterer (an LLM in production, a fake in tests) that proposes
VocabEntry objects, then merges them as 'provisional' into the dimension files
WITHOUT clobbering any existing entry (a validated curated entry always wins).
"""
from __future__ import annotations

from pathlib import Path

from living_evidence.tools.normalize.vocab import Vocab, VocabEntry
from living_evidence.tools.schema.mdio import read_node

_FACET_DIMENSION = {"population": "populations", "intervention": "interventions",
                    "comparator": "comparators", "outcome": "outcomes"}
_PLACEHOLDER = "(unspecified)"


def collect_labels(store_dir) -> dict[str, list[str]]:
    store = Path(store_dir)
    acc: dict[str, list[str]] = {d: [] for d in _FACET_DIMENSION.values()}
    seen: dict[str, set[str]] = {d: set() for d in _FACET_DIMENSION.values()}
    for cf in sorted((store / "claims").glob("c_*.json")):
        c = read_node(cf)
        for facet_name, dim in _FACET_DIMENSION.items():
            f = getattr(c, facet_name)
            if not f or not f.label or f.label == _PLACEHOLDER:
                continue
            if f.label not in seen[dim]:
                seen[dim].add(f.label)
                acc[dim].append(f.label)
    return acc


def seed_vocab(store_dir, clusterer, vocab_root: Path | None = None) -> dict:
    labels = collect_labels(store_dir)
    added: dict[str, int] = {}
    for dim, labs in labels.items():
        if not labs:
            added[dim] = 0
            continue
        vocab = Vocab.load(dim, root=vocab_root)
        n = 0
        for entry in clusterer(labs, dim):
            if entry.code in vocab.entries:          # never clobber an existing entry
                continue
            entry.status = "provisional"
            vocab.add_provisional(entry)
            n += 1
        vocab.save()
        added[dim] = n
    return added
