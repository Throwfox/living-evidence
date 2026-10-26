"""Bootstrap vocabulary from a store's existing claims.

collect_labels gathers the distinct facet labels per dimension; seed_vocab hands
them to a clusterer (an LLM in production, a fake in tests) that proposes
VocabEntry objects. Proposals go through the same run-scoped pool and review
delta as Normalize; seed never mutates the published vocabulary.
"""
from __future__ import annotations

from pathlib import Path

from living_evidence.tools.audit import start_run, write_artifact
from living_evidence.tools.claims.curation import active_claim_paths
from living_evidence.tools.normalize.governance import (
    DIMENSIONS, ProposalPool, vocabulary_identity,
)
from living_evidence.tools.normalize.vocab import Vocab, VocabEntry
from living_evidence.tools.schema.mdio import read_node

_FACET_DIMENSION = {"population": "populations", "intervention": "interventions",
                    "comparator": "comparators", "outcome": "outcomes"}
_PLACEHOLDER = "(unspecified)"


def collect_labels(store_dir) -> dict[str, list[str]]:
    store = Path(store_dir)
    acc: dict[str, list[str]] = {d: [] for d in _FACET_DIMENSION.values()}
    seen: dict[str, set[str]] = {d: set() for d in _FACET_DIMENSION.values()}
    for cf in active_claim_paths(store):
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
    store = Path(store_dir)
    root = Path(vocab_root) if vocab_root is not None else None
    if root is None:
        from living_evidence.tools.normalize.vocab import VOCAB_ROOT
        root = VOCAB_ROOT
    run_id, run_dir = start_run(store, "vocab-seed")
    identity = vocabulary_identity(root, DIMENSIONS)
    vocabs = {dim: Vocab.load(dim, root=root, read_only=True) for dim in DIMENSIONS}
    pool = ProposalPool(
        store / "_audit" / "proposal-pools" / f"{run_id}.json",
        pool_id=run_id, base_vocabulary=identity, vocabs=vocabs)
    labels = collect_labels(store_dir)
    added: dict[str, int] = {}
    for dim, labs in labels.items():
        if not labs:
            added[dim] = 0
            continue
        n = 0
        for entry in clusterer(labs, dim):
            if not isinstance(entry, VocabEntry):
                entry = VocabEntry(**entry)
            result = pool.admit(
                entry.model_dump(), dimension=dim, source_label=entry.label,
                decision_identity={
                    "backend": type(clusterer).__name__, "role": "seed_clusterer",
                    "prompt_version": getattr(clusterer, "prompt_version", "seed-v1"),
                    "decision_policy_version": "normalization-decision-v2",
                    "vocabulary_version": identity["version"],
                    "vocabulary_fingerprint": identity["fingerprint"],
                },
                occurrence={"claim_id": None, "claim_identity": "seed",
                            "field_path": f"seed/{dim}/{entry.code}",
                            "work_key": f"seed:{dim}:{entry.code}"},
            )
            n += int(result["disposition"] in {"proposed", "normalizer_matched"})
        added[dim] = n
    delta = pool.write_delta(run_dir / "proposed-vocabulary-delta.json")
    write_artifact(run_dir / "proposal-pool.json", pool.data)
    result = {**added, "run_id": run_id, "proposal_pool": pool.summary(),
              "proposal_delta_id": delta["delta_id"],
              "published_vocabulary_unchanged": True}
    write_artifact(run_dir / "result.json", result)
    return result
