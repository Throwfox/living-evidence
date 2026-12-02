"""The standard vocabulary as the synthesis sees it: concepts and their ancestors.

Grouping needs three things from SNOMED CT, RxNorm and ATC: look a concept up,
look one up by its code, and walk up the hierarchy. `Vocabulary` is that
interface. The Athena index implements it for real use; `InMemoryVocabulary`
implements it for tests, which never touch the real files.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class Concept:
    concept_id: int
    vocabulary: str          # "SNOMED" | "RxNorm" | "RxNorm Extension" | "ATC"
    code: str
    name: str
    concept_class: str = ""  # e.g. "ATC 4th", "Ingredient", "Disorder"
    domain: str = ""


class Vocabulary(Protocol):
    def concept(self, concept_id: int) -> Concept | None: ...

    def by_code(self, vocabulary: str, code: str) -> Concept | None: ...

    def ancestors(self, concept_id: int) -> dict[int, int]:
        """Every ancestor of the concept, itself included at distance 0, mapped
        to the fewest steps up the hierarchy needed to reach it."""
        ...


class InMemoryVocabulary:
    """A small vocabulary held in memory: concepts plus child-to-parent links."""

    def __init__(self, concepts: Iterable[Concept],
                 parents: Mapping[int, Iterable[int]] | None = None):
        self._concepts = {c.concept_id: c for c in concepts}
        self._by_code = {(c.vocabulary, c.code): c for c in self._concepts.values()}
        self._parents = {child: list(ps) for child, ps in (parents or {}).items()}

    def concept(self, concept_id: int) -> Concept | None:
        return self._concepts.get(concept_id)

    def by_code(self, vocabulary: str, code: str) -> Concept | None:
        return self._by_code.get((vocabulary, code))

    def ancestors(self, concept_id: int) -> dict[int, int]:
        found = {concept_id: 0}
        frontier = [concept_id]
        while frontier:
            current = frontier.pop(0)
            for parent in self._parents.get(current, ()):
                if parent not in found:
                    found[parent] = found[current] + 1
                    frontier.append(parent)
        return found


def is_under(vocabulary: Vocabulary, concept_id: int, anchors: Iterable[int]) -> bool:
    """True when the concept is one of the anchors or a descendant of one."""
    above = vocabulary.ancestors(concept_id)
    return any(anchor in above for anchor in anchors)


def nearest(vocabulary: Vocabulary, concept_id: int, anchors: Iterable[int]) -> int | None:
    """The closest of the anchors at or above the concept, or None. Anchors at the
    same distance are decided by their order in `anchors`."""
    above = vocabulary.ancestors(concept_id)
    candidates = [(above[a], order, a) for order, a in enumerate(anchors) if a in above]
    return min(candidates)[2] if candidates else None
