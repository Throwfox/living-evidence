# BioPortal Full Normalizer Backend — Design

> **Status (2026-06-19):** **IMPLEMENTED + SHIPPED (`a8a9774`, 430 tests).** 4 TDD tasks: `BioPortalFirstNormalizer` core (`agent/bioportal_normalizer.py`), backfill-on-match, `_build_normalizer` wrap + `normalize.bioportal_first` config + `--bioportal` flag, `run_normalize` duck-typed `bioportal_grounded`/`crosswalk_backfilled` counts. Opus whole-branch review = APPROVE. Extends the normalization/canonical-coding layer (`docs/specs/2026-06-18-normalization-canonical-coding-layer.md`). Prereqs SHIPPED: the verified BioPortal crosswalk client (`agent/bioportal.py`), `crosswalk_vocab` backfill (`tools/normalize/crosswalk.py`), the single + dual LLM `FieldNormalizer`s, and 58 vocab entries already carrying verified crosswalk ids.

**Goal:** Ground facet coding in verified BioPortal ontology ids. Today the BioPortal client only backfills `VocabEntry.crosswalk` *after the fact*; facet coding in `run_normalize` is driven entirely by the LLM normalizer. This adds a deterministic, high-precision grounding layer that runs *before* the LLM: a verbatim facet label is looked up in BioPortal, the returned verified ontology ids are matched against the curated vocab's existing `crosswalk` ids, and a hit assigns that local code with no LLM call. The LLM handles only the labels BioPortal cannot ground.

**Why now:** Coding accuracy and cost. A label like "semaglutide" or "MACE" that maps cleanly to a known ontology concept should not depend on an LLM's judgement — verified crosswalk-id overlap is exact and free of model variance. Grounding the easy, ontology-anchored labels deterministically reserves LLM calls (and dual-normalizer cost) for the genuinely ambiguous long tail, and ties facet codes to external standards.

## Decisions (locked in discussion 2026-06-19)

1. **Orchestration = BioPortal first, LLM fallback.** A layered chain: synonym pre-filter (existing `vocab.match`) → BioPortal crosswalk-match (deterministic) → LLM normalizer (single or dual) for the tail. Cheapest, most-grounded layer wins; the LLM fills gaps.
2. **No-match path = fall through to the LLM.** BioPortal does exactly ONE job: match an *existing* local vocab entry via verified `(ontology, id)` overlap. If BioPortal grounds the label to ids but no local entry carries any of them (or returns nothing, or is unreachable), hand the label to the fallback LLM normalizer, which owns match-by-meaning AND open-world provisional proposal (richer: kebab-case code, synonyms, definition). One proposal path, clean separation. BioPortal never proposes new vocab entries.
3. **Backfill-on-match = yes, opportunistic.** When BioPortal grounds a label to an existing entry that is missing some of the verified ids, fill the missing ids onto that entry and save the vocab (same never-invent rule as `crosswalk_vocab`). Coding enriches the vocab as a free side effect.
4. **Composition, not a new code path.** The BioPortal layer *wraps* whatever `_build_normalizer` builds today (single `OpenRouterFieldNormalizer` or `DualFieldNormalizer`). `run_normalize` and `_resolve_code` are unchanged.

## Hard rule (inherited)

Identifiers are NEVER invented. Codes assigned by the BioPortal layer come only from verified `(ontology, id)` overlap between BioPortal's API response and the curated vocab. Backfilled ids come only from the API response. An LLM-from-memory ontology id is forbidden — that path does not exist here.

## 1. New component — `agent/bioportal_normalizer.py`

A composite `FieldNormalizer` (agent layer, because it depends on the BioPortal client).

```python
class BioPortalFirstNormalizer:
    def __init__(self, client: CrosswalkClient, fallback: FieldNormalizer,
                 ontologies=DEFAULT_ONTOLOGIES):
        self._client = client
        self._fallback = fallback
        self._ontologies = tuple(ontologies)
        self._cache: dict[str, dict[str, str]] = {}   # per-run memo, distinct label -> ids

    def normalize(self, label, dimension, vocab) -> dict:
        ids = self._lookup_cached(label)               # {} on miss or CrosswalkUnreachable
        entry = _match_by_crosswalk(ids, vocab)        # first entry sharing any (ont, id)
        if entry is not None:
            _backfill(entry, ids, vocab)               # fill missing verified ids + save if changed
            return {"code": entry.code, "confidence": 1.0, "proposed_new": None}
        return self._fallback.normalize(label, dimension, vocab)
```

- **`_lookup_cached(label)`** — return `self._cache[label]` if present; else call `client.lookup(label, ontologies)`, cache and return it. A `CrosswalkUnreachable` is caught here, cached as `{}` (so a per-label outage is not retried within the run), and treated as a miss.
- **`_match_by_crosswalk(ids, vocab)`** — iterate `vocab.entries.values()` in insertion order; return the first entry where `entry.crosswalk` shares at least one `(ontology_acronym, code)` pair with `ids`. Acronym keys are uppercase on both sides (the `_acronym` convention). `None` if `ids` is empty or no entry overlaps.
- **`_backfill(entry, ids, vocab)`** — for each `(ont, code)` in `ids` not already in `entry.crosswalk`, add it; if anything changed, `entry`'s dict is updated in place and `vocab.save()` is called. Never overwrites an existing non-empty value with a different one (logs a one-line conflict note and keeps the curated value).
- **Confidence 1.0** on a BioPortal match: a verified ontology-id overlap is exact, not probabilistic.

The fallback's return value passes through verbatim — including its `proposed_new`, which `_resolve_code` then turns into a saved provisional entry exactly as today.

## 2. Wiring — `_build_normalizer` (in `tools/schema/cli.py`)

`_build_normalizer(cfg, api_key)` keeps its current signature. Today it returns a `DualFieldNormalizer` when `normalize.dual` is set, else an `OpenRouterFieldNormalizer` — that result becomes the `base` (fallback). The new tail wraps it:

```python
def _build_normalizer(cfg, api_key):
    base = <existing: DualFieldNormalizer if normalize.dual else OpenRouterFieldNormalizer>
    nz = cfg.get("normalize", {})
    if nz.get("bioportal_first"):
        bp_key = cfg.get("bioportal_api_key")
        if not bp_key:
            print(json.dumps({"warning": "normalize.bioportal_first set but "
                              "bioportal_api_key missing — running LLM-only"}))
            return base
        from living_evidence.agent.bioportal import BioPortalCrosswalkClient
        from living_evidence.agent.bioportal_normalizer import BioPortalFirstNormalizer
        onts = nz.get("bioportal_ontologies") or DEFAULT_ONTOLOGIES
        return BioPortalFirstNormalizer(BioPortalCrosswalkClient(bp_key), base, ontologies=onts)
    return base
```

- New config keys under `normalize`: `bioportal_first` (bool, default false), `bioportal_ontologies` (list, optional → `DEFAULT_ONTOLOGIES`).
- **CLI:** there is no `--dual` flag today (dual is config-only); to keep that pattern, `--bioportal` is a NEW flag on the `normalize` subcommand that does NOT change `_build_normalizer`'s signature — the command sets `cfg.setdefault("normalize", {})["bioportal_first"] = True` before calling `_build_normalizer(cfg, api_key)`. This forces the layer on for that run, overriding a config `false`. No new subcommand; coding stays one phase.
- **Refresh path:** `run_refresh._normalize()` already calls `_build_normalizer(cfg, or_key)`, so it picks up `normalize.bioportal_first` from config automatically. `refresh` has no per-stage flags, so it relies on config (no `--bioportal` there) — expected and documented.
- **Degrade:** `bioportal_first` true but no `bioportal_api_key` → one-line JSON warning, return the unwrapped fallback. Never raises.

## 3. Counts — `run_normalize` result dict

`run_normalize` already returns `{claims_coded, fields_coded, proposed_new, unmapped, codes_assigned, controlled_flagged, needs_review}`. The BioPortal layer is invisible to `run_normalize` (it sees only a `FieldNormalizer`), so the counts are surfaced by the normalizer itself:

- `BioPortalFirstNormalizer` keeps two run counters: `grounded` (matches assigned) and `backfilled` (entries enriched).
- `run_normalize` reads them if the normalizer exposes them (duck-typed `getattr(normalizer, "grounded", None)`), adding `bioportal_grounded` and `crosswalk_backfilled` to the result dict when present. Absent (LLM-only run) → keys omitted. This avoids widening the `FieldNormalizer` Protocol.

## 4. What is NOT in scope

- BioPortal proposing new vocab entries (decision 2: fall through to LLM instead).
- Per-dimension ontology restriction (e.g. only RxNorm for interventions). v1 tries `DEFAULT_ONTOLOGIES` for every dimension; non-matching dimensions (populations, data_sources) simply fall through to the LLM. A per-dimension ontology map is a future tuning knob.
- Ontology-distance for the mismatch map (separate deferred item).
- Replacing the standalone `crosswalk` CLI — it stays as the bulk/explicit backfill tool. Coding-time backfill is opportunistic and additive, not a replacement.
- Live BioPortal calls in the test suite — all tests use `FakeCrosswalkClient`; a manual live run on `glp1-cancer` validates post-merge.

## 5. Testing (TDD, offline)

1. **Hit + matching entry** → returns that entry's `code`, confidence 1.0; fallback NOT called (spy).
2. **Hit, entry missing one id** → `_backfill` fills it, `vocab.save()` called, code returned.
3. **Backfill conflict** → entry already has a *different* id for that ontology → keep the curated value, do not overwrite; code still returned.
4. **BioPortal miss (`{}`)** → fallback `FakeNormalizer` called, its verdict (incl. `proposed_new`) returned verbatim.
5. **`CrosswalkUnreachable`** → caught, treated as miss, fallback called (not propagated).
6. **In-run cache** → same label normalized twice → `client.lookup` called once (counter on `FakeCrosswalkClient`).
7. **Protocol** → `isinstance(BioPortalFirstNormalizer(...), FieldNormalizer)` is true.
8. **`_build_normalizer`** → `bioportal_first` + key → returns a `BioPortalFirstNormalizer` wrapping the base; no key → warns + returns base unwrapped; `--bioportal` override forces wrap.
9. **Composition with dual** → `bioportal_first` + `dual` → the wrapped fallback is a `DualFieldNormalizer`; a BioPortal miss routes into it.
10. **`run_normalize` integration** → a label grounded by BioPortal increments `bioportal_grounded`; a backfilled entry increments `crosswalk_backfilled`; LLM-only run omits both keys.

## 6. Reused interfaces

`CrosswalkClient` Protocol + `FakeCrosswalkClient` + `DEFAULT_ONTOLOGIES` (`tools/normalize/crosswalk.py`); `BioPortalCrosswalkClient` (`agent/bioportal.py`); `FieldNormalizer` Protocol + `FakeNormalizer` + `NormalizerUnreachable` (`tools/normalize/normalizer.py`); `OpenRouterFieldNormalizer` / `DualFieldNormalizer` (the fallback); `Vocab` + `VocabEntry.crosswalk` + `vocab.save()` (`tools/normalize/vocab.py`); `_build_normalizer` + `normalize` subcommand (`tools/schema/cli.py`); `run_normalize` + `_resolve_code` (`tools/pipeline/normalize_run.py`). No schema change. No new ledger phase (coding stays the `normalize` phase).
