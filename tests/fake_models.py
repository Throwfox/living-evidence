"""Model servers made of nothing but a function: they answer every kind of question the
steps ask, take a while to do it, and note how many calls each server had at once.

    models = FakeModels(delay=0.02).install(monkeypatch)

It takes the place of the real transport, so the cost meter and the queues are the real ones."""
from __future__ import annotations

import io
import json
import re
import threading
import time
from collections import Counter
from urllib.error import HTTPError
from urllib.parse import urlsplit

from living_evidence.agent import concept_coder, estimate_labeler, openrouter_judge
from living_evidence.agent import dual_extractor, dual_verifier, openrouter_fidelity, openrouter_verifier
from living_evidence.agent.study_context import CONTEXT_SYSTEM

RESULT = re.compile(r"([A-Z][a-z]+ cancer) HR (\d\.\d\d) \((\d\.\d\d)-(\d\.\d\d)\)\.")


def paper(number: int, results: int = 6) -> str:
    """A paper of a few chunks (at 1,500 characters each) with its own numbers in it."""
    sites = ("Thyroid", "Breast", "Colorectal", "Pancreatic", "Liver", "Kidney", "Ovarian", "Gastric")
    filler = "Patients were followed from the index date until the end of the study period. "
    lines = [f"Methods\n\nAdults with T2D received GLP-1 RA versus DPP-4i in cohort {number}. " + filler * 4]
    for i in range(results):
        value = 0.5 + ((number * 7 + i * 13) % 90) / 100
        lines.append(f"Results {i}\n\nAdults with T2D received GLP-1 RA versus DPP-4i. "
                     f"{sites[i % len(sites)]} cancer HR {value:.2f} ({value - .1:.2f}-{value + .1:.2f}). " + filler * 5)
    return "\n\n".join(lines) + "\n"


def _drafts(text: str) -> list[dict]:
    def facet(label):
        return {"label": label, "quote": label}
    return [{"population": facet("Adults with T2D"), "intervention": facet("GLP-1 RA"), "comparator": facet("DPP-4i"),
             "outcome": facet(found[1]),
             "finding": {"effect": "HR", "value": float(found[2]), "ci": [float(found[3]), float(found[4])],
                         "quote": found[0]}} for found in RESULT.finditer(text)]


class FakeModels:
    def __init__(self, delay: float = 0.0, cost: float | None = None, on_call=None):
        self.delay, self.cost, self.on_call = delay, cost, on_call
        self.lock = threading.Lock()
        self.now: Counter[str] = Counter()          # calls at each server at this moment
        self.most: Counter[str] = Counter()         # and at its busiest
        self.log: list[tuple[str, float, float, str]] = []     # (server, start, end, question)
        self.asked: Counter[str] = Counter()        # how often each question was asked
        self.busy: list[tuple[str, dict]] = []      # (server, headers): one 429 each

    def install(self, monkeypatch) -> "FakeModels":
        monkeypatch.setattr(openrouter_judge, "_send", self)
        return self

    @property
    def calls(self) -> int:
        return len(self.log)

    def __call__(self, url, headers, body, timeout=30):
        server, started = urlsplit(url).hostname, time.monotonic()
        with self.lock:
            self.now[server] += 1
            self.most[server] = max(self.most[server], self.now[server])
            number = sum(self.asked.values()) + 1
            self.asked[body.decode()] += 1
            refusal = next((entry for entry in self.busy if entry[0] == server), None)
            if refusal:
                self.busy.remove(refusal)
        try:
            if self.on_call:
                self.on_call(number)
            if refusal:
                raise HTTPError(url, 429, "busy", refusal[1], io.BytesIO(b"{}"))
            time.sleep(self.delay)
            request = json.loads(body)
            answer = self.answer(request["messages"][0]["content"], str(request["messages"][-1]["content"]))
            usage = {"prompt_tokens": 1000, "completion_tokens": 100,
                     **({} if self.cost is None else {"cost": self.cost})}
            return json.dumps({"model": request["model"], "usage": usage, "choices": [
                {"message": {"content": json.dumps(answer)}, "finish_reason": "stop"}]}).encode()
        finally:
            with self.lock:
                self.now[server] -= 1
                self.log.append((server, started, time.monotonic(), "429" if refusal else ""))

    @staticmethod
    def answer(system: str, user: str):
        if system == CONTEXT_SYSTEM:
            return {"population": "Adults with T2D", "design": "cohort"}
        if system == dual_extractor._DECISION_JUDGE_SYSTEM:
            drafts = json.loads(user.split("Drafts:\n")[1].split("\n\nReturn the decision")[0])
            return {"claims": [{"from": [a for a in (i, i.replace("A", "B")) if a in drafts], "base": i}
                               for i in drafts if i.startswith("A")], "drop": []}
        if system in (openrouter_verifier._SYSTEM, dual_verifier._JUDGE_SYSTEM):
            return {"status": "verified", "cause": "supported", "reason": "ok", "source_value": None}
        if system == openrouter_judge._SYSTEM:
            kept = "rabbit" not in user
            return {"relevant": kept, "confidence": 0.95, "reason": user.split("Title: ")[1].split("\n")[0],
                    "study_class": "observational", "study_design": "cohort"}
        if system == openrouter_fidelity._SYSTEM:
            named = re.findall(r"- (c_\w+):", user)
            return {"headline_claims": [{"text": user.split("\n")[0], "kind": "result", "main": True,
                                         "mapped_claim_ids": named[:1], "verdict": "supported", "rationale": "r"}]}
        if system == estimate_labeler.STUDY_SYSTEM:
            return {"reference": "DPP-4i", "reason": "stated"}
        if system in (estimate_labeler.SYSTEM, estimate_labeler.JUDGE_SYSTEM):
            return {"analysis_type": "main", "adjustment": "fully_adjusted", "population_scope": "whole",
                    "author_primary": None, "orientation": "unclear", "reason": "stated"}
        if system == concept_coder.SPLIT_SYSTEM:
            term = re.search(r"LABEL: (.+)", user)[1]
            return {"core_terms": [term], "concept_type": "condition", "negated": False}
        if system in (concept_coder.PICK_SYSTEM, concept_coder.JUDGE_SYSTEM):
            return {"concept_ids": [int(i) for i in re.findall(r"- id=(\d+)", user)[:1]], "reason": "fits"}
        return _drafts(user.split("Paper text:\n")[1])


VOLATILE = re.compile(r"(_at|_ms|_at_epoch|run_id|saved_path|last_run|updated)$")


def scrubbed(value):
    """A record without the times, durations and run names that differ from run to run."""
    if isinstance(value, dict):
        return {k: scrubbed(v) for k, v in value.items() if not VOLATILE.search(k)}
    return [scrubbed(v) for v in value] if isinstance(value, list) else value


def project_files(store, *folders) -> dict[str, object]:
    return {str(path.relative_to(store)): scrubbed(json.loads(path.read_text(encoding="utf-8")))
            for folder in folders for path in sorted((store / folder).rglob("*.json"))}
