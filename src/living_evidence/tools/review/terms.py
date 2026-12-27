"""What a person decided a term means, when the models could not or read it wrongly.

Kept in reviews/term-decisions.json by the kind of term and its wording, so a decision
holds for every finding that uses the wording and lasts through any rerun:

    {"version": 1, "decisions": [{"facet": "comparator", "label": "...", "means": "concept",
      "concept_type": "drug", "concept_ids": [21600783], "names": ["Sulfonylureas"], "note": "...", "at": "..."}]}

Group by question uses the decision in place of the saved code. The codes themselves,
in standard_codes/, stay as the models made them.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from living_evidence.tools.synthesis.codes import CodedFacet, StandardCodes

FILE = "reviews/term-decisions.json"
FACETS = ("population", "intervention", "comparator", "outcome")
# "concept": the standard terms named. The others are arms that name no drug.
MEANINGS = ("concept", "non_use", "placebo", "usual_care")

Decisions = dict[tuple[str, str], dict[str, Any]]


def read_term_decisions(store_dir: str | Path) -> Decisions:
    try:
        saved = json.loads((Path(store_dir) / FILE).read_text(encoding="utf-8"))
        return {(d["facet"], d["label"]): d for d in saved["decisions"]
                if d["facet"] in FACETS and d["means"] in MEANINGS}
    except FileNotFoundError:
        return {}
    except (OSError, ValueError, KeyError, TypeError) as exc:
        # Going on without them would quietly undo what a person decided.
        raise ValueError(f"{FILE} cannot be read: {exc}") from exc


def _write(store_dir: str | Path, decisions: Decisions) -> None:
    target = Path(store_dir) / FILE
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_suffix(".tmp")
    temporary.write_text(json.dumps({"version": 1, "decisions": [decisions[k] for k in sorted(decisions)]},
                                    indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    temporary.replace(target)


def decide_term(store_dir: str | Path, facet: str, label: str, means: str, *, concept_ids=(),
                vocabulary=None, note: str | None = None, now: str | None = None) -> dict[str, Any] | None:
    """Record what a wording of this project means; "undo" takes the decision back."""
    from living_evidence.tools.claims.curation import active_claim_paths
    from living_evidence.tools.file_memory import shared_node
    decisions, key, ids = read_term_decisions(store_dir), (facet, label), list(concept_ids)
    if means == "undo":
        if key not in decisions:
            raise ValueError(f"no decision about this {facet}: {label}")
        del decisions[key]
        _write(store_dir, decisions)
        return None
    if facet not in FACETS or means not in MEANINGS:
        raise ValueError(f"cannot decide {means!r} about {facet!r}")
    if not any((found := getattr(shared_node(path), facet)) is not None and found.label == label
               for path in active_claim_paths(store_dir)):
        raise ValueError(f"no finding in this project has this {facet}: {label}")
    if means == "concept":
        if not ids or vocabulary is None:
            raise ValueError("name the standard terms by their concept number")
        concepts = [vocabulary.concept(i) for i in ids]
        if missing := [str(i) for i, c in zip(ids, concepts) if c is None]:
            raise ValueError(f"not in the vocabulary index: {', '.join(missing)}")
        names = [c.name for c in concepts]
        kind = ("condition" if facet in ("population", "outcome") else
                "procedure" if all(c.domain == "Procedure" for c in concepts) else "drug")
    elif facet not in ("intervention", "comparator") or ids:
        raise ValueError(f"{means} is for a treatment or comparison arm, without a concept")
    else:
        names, kind = [], means
    decisions[key] = {"facet": facet, "label": label, "means": means, "concept_type": kind,
                      "concept_ids": ids, "names": names,
                      "note": (note or "").strip() or None,
                      "at": now or datetime.now(timezone.utc).isoformat()}
    _write(store_dir, decisions)
    return decisions[key]


def with_term_decisions(codes: StandardCodes | None, decisions: Decisions) -> StandardCodes | None:
    """The codes with each decided wording as the person decided it."""
    if codes is None or not decisions:
        return codes
    changed = {}
    for name in FACETS:
        facet = getattr(codes, name)
        said = decisions.get((name, facet.label)) if facet is not None else None
        if said is not None:
            changed[name] = CodedFacet(label=facet.label, concept_ids=said["concept_ids"], status="coded",
                                       concept_type=said["concept_type"], source="person")
    return codes.model_copy(update=changed) if changed else codes


def decisions_digest(decisions: Decisions) -> str:
    """Changes when a decision's meaning does; not with its note or date."""
    kept = [[*key, d["concept_type"], d["concept_ids"]] for key, d in sorted(decisions.items())]
    return hashlib.sha256(json.dumps(kept).encode("utf-8")).hexdigest()
