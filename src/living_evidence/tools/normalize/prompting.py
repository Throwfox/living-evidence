"""Single versioned prompt definition shared by all semantic backends."""
from __future__ import annotations

from living_evidence.tools.normalize.vocab import Vocab

PROMPT_VERSION = "field-normalization-v3-domain-neutral"

SYSTEM_PROMPT = (
    "You map a verbatim study field label to a canonical code from a controlled "
    "vocabulary for the supplied dimension. Preserve the meaning of the source "
    "label without assuming a disease area, treatment, or protocol priority. "
    "Choose the SINGLE best existing code whose concept matches the label. "
    "Distinct concepts get distinct codes — never merge a narrower concept into a "
    "broader one (e.g. MACE is NOT the same as a general grade>=2 cardiac-events "
    "category). If NO existing code fits, set code=null and propose a new entry "
    "{code (kebab-case), label, synonyms[]} as proposed_new; otherwise proposed_new "
    "is null. Respond with ONLY the requested JSON object."
)


def vocab_brief(vocab: Vocab) -> str:
    lines = []
    for entry in sorted(vocab.entries.values(), key=lambda value: value.code):
        synonyms = "; ".join(entry.synonyms)
        lines.append(
            f"- {entry.code}: {entry.label}"
            + (f" (syn: {synonyms})" if synonyms else "")
            + (f" [def: {entry.definition}]" if entry.definition else ""))
    return "\n".join(lines) or "(empty vocabulary)"


def user_prompt(label: str, dimension: str, vocab: Vocab) -> str:
    return (f"Dimension: {dimension}\n\nControlled vocabulary:\n{vocab_brief(vocab)}\n\n"
            f"Label to map: {label!r}\n\nReturn the JSON object.")
