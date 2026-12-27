"""What each term without a code could mean, from the answers the models already gave, and
what each reading would change. Nothing is sent to a model."""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Any, Callable

from living_evidence.agent.saved_answers import term_answers

Reading = tuple[str, list[int], str | None]        # what decide_term takes, and the concepts' names


def possible_readings(facet: str, said: dict[str, Any], index) -> list[Reading]:
    """Each model's reading of a term, the first of each kind, then the third model's.
    A model that named a drug without being asked for its concept gets the vocabulary's
    best match for the name."""
    found: dict[tuple, Reading] = {}

    def add(means: str, ids: list[int]):
        names = [c.name for c in map(index.concept, ids) if c is not None]
        if means != "concept" or (ids and len(names) == len(ids)):
            found.setdefault((means, tuple(ids)), (means, list(ids), "; ".join(names) or None))
    arm = facet in ("intervention", "comparator")
    for answer in said["answers"]:
        if arm and answer["kind"] in ("non_use", "placebo", "usual_care"):
            add(answer["kind"], [])
        elif answer["concept_ids"] is not None:
            add("concept", answer["concept_ids"])
        elif arm:
            best = [index.candidates(term, facet, answer["kind"])[:1] for term in answer["terms"]]
            add("concept", [c["concept_id"] for match in best for c in match] if all(best) else [])
    if said["judge"]:
        add("concept", said["judge"]["concept_ids"])
    return list(found.values())


@lru_cache(maxsize=2)
def _index(path: str, revision: tuple):
    from living_evidence.tools.synthesis.athena import AthenaIndex
    return AthenaIndex(path)          # kept open: it remembers what it looked up


def _revision(path: Path) -> tuple:
    try:
        found = path.stat()
    except OSError:
        return ()
    return found.st_mtime_ns, found.st_size


@lru_cache(maxsize=4096)
def _kept(answers: str, answers_revision: tuple, index: str, index_revision: tuple, models: tuple,
          topic: str | None, facet: str, label: str) -> tuple[Reading, ...]:
    vocabulary = _index(index, index_revision)
    return tuple(possible_readings(facet, term_answers(answers, vocabulary, dict(models), topic, facet, label),
                                   vocabulary))


def reader(store_dir: str | Path, vocabulary) -> Callable[[list[dict]], list[list[Reading]]]:
    """Answers, for rows of `term_results`, every row's possible readings. Kept while the
    models' answers and the vocabulary stay the same, whatever else a person decides."""
    from living_evidence.tools.schema.steps import coding_topic
    answers = Path(store_dir) / "_audit" / "model-cache" / "standard-codes.jsonl"
    topic = coding_topic(store_dir)

    def read(row: dict) -> list[Reading]:
        models = {k: row["models"].get(k) or "" for k in ("model_a", "model_b", "judge_model")}
        if not (models["model_a"] and models["model_b"]):
            return []
        path = getattr(vocabulary, "path", None)
        if path is None:
            return possible_readings(row["facet"], term_answers(
                answers, vocabulary, models, topic, row["facet"], row["label"]), vocabulary)
        return list(_kept(str(answers), _revision(answers), str(path), _revision(Path(path)),
                          tuple(models.items()), topic, row["facet"], row["label"]))

    return lambda rows: [read(row) for row in rows]


def term_effects_and_readings(store_dir, cfg: dict, cfg_path, vocabulary=None) -> dict[str, Any]:
    """What `step_summary` needs to rank terms; nothing without the vocabulary index."""
    from living_evidence.tools.schema.steps import StepError, open_vocabulary, profile_for
    from living_evidence.tools.synthesis.term_effects import TermEffects
    try:
        vocabulary = vocabulary or open_vocabulary(cfg, cfg_path)
        profile = profile_for(store_dir, cfg, None, remember=False)
    except (StepError, OSError):
        return {}
    return {"effects": TermEffects(store_dir, profile, vocabulary), "readings": reader(store_dir, vocabulary)}
