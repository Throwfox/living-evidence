"""What each model answered in Standardize terms and Classify estimates, read back from
the answers saved in the project. The step's own code asks the same questions again, but
of a chat that only looks answers up: nothing is ever sent."""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Any

from living_evidence.agent.concept_coder import JUDGE_VERSION, PICK_VERSION, SPLIT_VERSION, ConceptCoder
from living_evidence.agent.estimate_labeler import EstimateLabeler, LabelerUnreachable
from living_evidence.agent.json_chat import ChatAnswer, JsonChat


@lru_cache(maxsize=8)
def _answers(path: str, revision: tuple[int, int]) -> dict[str, dict]:
    return JsonChat("", cache_path=path)._cache


class SavedAnswers:
    """A chat that answers from the saved file alone and notes what it was asked."""

    def __init__(self, path: str | Path):
        self._saved: dict[str, dict] = {}
        self.found: list[tuple[str, str, dict[str, Any]]] = []    # (model, prompt version, answer)
        self.missing = 0
        path = Path(path)
        if path.is_file():
            stat = path.stat()
            self._saved = _answers(str(path), (stat.st_mtime_ns, stat.st_size))

    def is_cached(self, model: str, system: str, user: str, prompt_version: str) -> bool:
        return self._key(model, system, user, prompt_version) in self._saved

    @staticmethod
    def _key(model: str, system: str, user: str, prompt_version: str) -> str:
        return JsonChat._key(model, prompt_version, [{"role": "system", "content": system},
                                                     {"role": "user", "content": user}])

    def ask(self, model: str, system: str, user: str, prompt_version: str, max_tokens: int = 0) -> ChatAnswer:
        answer = self._saved.get(self._key(model, system, user, prompt_version))
        if answer is None:
            self.missing += 1
            return ChatAnswer(ok=False, error="not among the saved answers")
        self.found.append((model, prompt_version, answer))
        return ChatAnswer(ok=True, json=answer, cached=True)


class _NamedCandidates:
    """The vocabulary index, keeping the names of the concepts it offered."""

    def __init__(self, index):
        self._index, self.names = index, {}

    def candidates(self, *args, **kwargs):
        found = self._index.candidates(*args, **kwargs)
        self.names.update({c["concept_id"]: c["name"] for c in found})
        return found


def _text(value: Any) -> str:
    return " ".join(value.split()) if isinstance(value, str) else ""


def _ids(answer: dict) -> list[int]:
    found = answer.get("concept_ids")
    return [int(i) for i in found if str(i).isdigit()] if isinstance(found, list) else []


def term_answers(path: str | Path, index, models: dict[str, str], topic: str | None, facet: str,
                 label: str) -> dict[str, Any]:
    """Both models' answers for one term, and the third's where they differed.
    `complete` is False when some of them are not saved for these exact words."""
    chat, named = SavedAnswers(path), _NamedCandidates(index)
    coder = ConceptCoder(chat, named, models["model_a"], models["model_b"], models["judge_model"], topic=topic)
    coder.code(facet, label)
    answers: dict[str, dict] = {}
    judge = None
    for model, version, reply in chat.found:
        if version == SPLIT_VERSION:
            answers[model] = {"model": model, "terms": coder._terms(reply.get("core_terms")) or [],
                              "note": _text(reply.get("note")), "concept_ids": None, "reason": "",
                              "kind": "non_use" if reply.get("negated") is True else _text(reply.get("concept_type"))}
        elif version == PICK_VERSION and model in answers:
            answers[model].update(concept_ids=_ids(reply), reason=_text(reply.get("reason")))
        elif version == JUDGE_VERSION:
            judge = {"model": model, "concept_ids": _ids(reply), "reason": _text(reply.get("reason"))}
    return {"answers": list(answers.values()), "judge": judge, "names": named.names,
            "complete": not chat.missing}


def estimate_answers(path: str | Path, models: dict[str, str], inputs: dict[str, Any]) -> list[dict[str, Any]]:
    """Each model's saved answer for one estimate, the third's last."""
    chat = SavedAnswers(path)
    try:
        EstimateLabeler(chat, models["model_a"], models["model_b"], models["judge_model"]).label(inputs)
    except LabelerUnreachable:
        return []
    return [{"model": model, "judge": place > 1,
             **{name: reply.get(name) for name in ("analysis_type", "adjustment", "orientation")},
             "reason": _text(reply.get("reason"))}
            for place, (model, _, reply) in enumerate(chat.found)]
