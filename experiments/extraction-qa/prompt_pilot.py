"""A/B pilot of the extraction step on gold-standard papers (no judge/reconcile, extractors only).

usage: PYTHONPATH=<newer-branch>/src python prompt_pilot.py <payload_dir> <out_dir> <pmid> [<pmid> ...]

Two variants, each run with both extractor models of the 10/27 run:
  current  the branch's own prompt (claim-extraction-v5) on the branch's own text rendering
  new      the same prompt + LABEL RULES + a STUDY CONTEXT card (one extra call per paper,
           built from the abstract and methods), on a text rendering that also includes
           tables/figures stored in <floats-group> (the branch drops those)
Everything else (chunking, scope, title, message layout, temperature) comes from the branch code.
Calls are cached on disk, so a rerun costs nothing. Writes pilot_calls.jsonl and pilot_cards.json.
"""
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(os.path.dirname(os.path.abspath(__file__))).parent / "normalizer-pilot"))
from llm_client import ENDPOINT, Client, first_json_object  # noqa: E402
from living_evidence.agent.openrouter_extractor import PROMPT_VERSION as BASE_VERSION  # noqa: E402
from living_evidence.agent.openrouter_extractor import _json_array, _system_for  # noqa: E402
from living_evidence.tools.extract.chunks import plan_chunks  # noqa: E402
from living_evidence.tools.schema.models import Study  # noqa: E402
from living_evidence.tools.sources import pmc  # noqa: E402

MODELS = ["anthropic/claude-haiku-4.5", "google/gemini-3-flash-preview"]
CARD_MODEL = "anthropic/claude-haiku-4.5"
NEW_VERSION = BASE_VERSION + "+labels-context-v2"
CARD_VERSION = "study-card-v1"

LABEL_RULES = """LABEL RULES. These rules decide how every "label" is written.
1. A label must be understandable on its own by a reader who has not seen the paper, and must name the actual concept.
2. intervention and comparator: name the drug, drug class or procedure the group received. For a group defined by NOT taking something, say what was not taken, e.g. "No GLP-1 RA use (propensity-matched non-users)". Never write only "control group", "controls", "comparator", "comparison group", "non-users", "reference group", "matched cohort", "unexposed" or "usual care" without saying what that group did or did not receive.
3. population: name the disease or condition that defines the cohort, e.g. "Adults with type 2 diabetes" or "Adults with obesity without diabetes". A drug that people started, or a database name, is not a population.
4. outcome: name the event. For a composite outcome, list its components in parentheses, e.g. "Major adverse liver outcomes (decompensated cirrhosis, hepatocellular carcinoma, liver transplantation, liver-related death)".
5. When the passage uses shorthand such as "the control group", "the comparator cohort", "users vs non-users" or "the primary outcome", take the full definition from the STUDY CONTEXT block, which comes from this paper's own abstract and methods. If neither the passage nor the STUDY CONTEXT says what a group received, keep the paper's wording and add "(not defined)".
6. Keep subgroup, time window and analysis type out of the four labels: put the subgroup or analysis set in "analysis_population" and the time window in "time_frame". Word the same concept identically across all claims of this paper.
7. Each label's "quote" is still a verbatim span of the Paper text. If the passage only has shorthand, quote the shorthand and write the full meaning in the label.
8. Extract claims only from the Paper text block, never from the STUDY CONTEXT block. Do not create one claim per outcome or group listed in STUDY CONTEXT: emit a claim only when the Paper text itself reports a result for it (a number, or an explicit statement of the finding), and never emit a claim whose finding has no quote.

COMPLETENESS RULES.
9. Report every effect estimate that the Paper text gives with a confidence interval or p-value: primary, secondary, safety, subgroup and sensitivity results, in prose and in tables, also when the outcome is not cancer. Mark relevance in "claim_relevance" instead of leaving results out.
10. When one sentence or one table row lists several estimates (several outcomes, cohorts or comparators), emit one claim for each estimate.
11. Copy numbers exactly as printed, with all their decimals. When the text and a table give different numbers for the same result, emit the table's numbers and quote the table row."""

CARD_SYSTEM = """You read the title, abstract and methods of one observational study and summarize who was compared with whom, so that results reported later in shorthand ("the control group", "non-users") can be understood. Copy the paper's own definitions; do not infer. If a group is defined by not receiving a drug, say which drug or drug class. Use null when the text does not say.

Return only JSON:
{"population": "<who was studied: the defining disease or condition and key inclusion criteria, one sentence>",
 "exposure_groups": [{"name": "<as the paper calls the group>", "definition": "<drug(s) or class, and how exposure was defined>"}],
 "comparator_groups": [{"name": "<as the paper calls the group>", "definition": "<what the group received or did not receive>"}],
 "outcomes": [{"name": "...", "definition": "<definition; for a composite, its components>", "primary": true|false}],
 "design": "<e.g. retrospective cohort, 1:1 propensity score matching, active-comparator new-user design>",
 "data_source": "...", "follow_up": "...", "subgroups": ["..."]}"""


class TextClient(Client):
    """Raw-text calls with the same cache and key handling as the pilot client."""

    def ask_text(self, model, system, user, prompt_version, max_tokens=32000, attempts=2, timeout=900):
        messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
        key = self._key_for(model, prompt_version, messages)
        with self._lock:
            if key in self._cache:
                return {**self._cache[key]["result"], "_cached": True}
        payload = {"model": model, "messages": messages, "temperature": 0, "max_tokens": max_tokens,
                   "usage": {"include": True}}
        last = None
        for attempt in range(attempts):
            try:
                req = urllib.request.Request(
                    ENDPOINT, data=json.dumps(payload).encode(),
                    headers={"Authorization": f"Bearer {self._key}", "Content-Type": "application/json",
                             "X-Title": "living-evidence extraction pilot"})
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    data = json.loads(resp.read())
                choice = data["choices"][0]
                usage = data.get("usage") or {}
                result = {"ok": True, "text": choice["message"].get("content") or "",
                          "finish_reason": choice.get("finish_reason"), "cost": float(usage.get("cost") or 0.0),
                          "prompt_tokens": usage.get("prompt_tokens"), "completion_tokens": usage.get("completion_tokens")}
                with self._lock:
                    self.spent += result["cost"]
                    self.calls += 1
                    self._cache[key] = {"key": key, "model": model, "prompt_version": prompt_version, "result": result}
                    with self._cache_path.open("a", encoding="utf-8") as fh:
                        fh.write(json.dumps(self._cache[key], ensure_ascii=False) + "\n")
                return result
            except urllib.error.HTTPError as e:
                last = f"HTTP {e.code}"
                if e.code not in (408, 429, 500, 502, 503, 504):
                    break
            except (OSError, ValueError, KeyError, IndexError, TypeError) as e:
                last = f"{type(e).__name__}: {e}"
            time.sleep(3 * (attempt + 1))
        return {"ok": False, "error": last}


def jats_to_text_with_floats(raw: bytes) -> str:
    """Branch rendering plus the tables/figures that sit outside <body> (e.g. in <floats-group>)."""
    base = pmc.jats_to_text(raw)
    try:
        root = ET.fromstring(raw)
    except ET.ParseError:
        return base
    body = root.find(".//body")
    in_body = {id(e) for e in body.iter()} if body is not None else set()
    extra = []
    for el in root.iter():
        if id(el) in in_body:
            continue
        tag = pmc._localname(el.tag)
        text = pmc._render_table(el) if tag == "table-wrap" else pmc._render_fig(el) if tag == "fig" else ""
        if text and text not in base and text not in extra:
            extra.append(text)
    return base + ("\n\n## Tables and figures\n\n" + "\n\n".join(extra) if extra else "")


def methods_head(text: str, cap: int = 18000) -> str:
    m = re.search(r"\n## (?:\d+(?:\.\d+)*\.?\s*)?results?\b", text, re.I)
    head = text[: m.start()] if m and m.start() > 2500 else text[:14000]
    return head[:cap]


def salvage_array(text: str) -> list:
    """Complete claim objects from a JSON array that was cut off (output limit reached)."""
    out, dec = [], json.JSONDecoder()
    i = text.find("[")
    if i < 0:
        return out
    i += 1
    while True:
        i = re.compile(r"[\s,]*").match(text, i).end()
        if i >= len(text) or text[i] != "{":
            break
        try:
            obj, i = dec.raw_decode(text, i)
        except json.JSONDecodeError:
            break
        if isinstance(obj, dict):
            out.append(obj)
    return out


def main():
    payload, out_dir, pmids = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3:]
    out_dir.mkdir(parents=True, exist_ok=True)
    scope = (json.loads((payload / "state.json").read_text(encoding="utf-8")).get("protocol") or {}).get("scope_string")
    studies = {}
    for f in (payload / "studies").glob("*.json"):
        s = json.loads(f.read_text(encoding="utf-8"))
        studies[str((s.get("identifiers") or {}).get("pmid"))] = s
    client = TextClient(Path.home() / "living-evidence-work/pilot/extraction_pilot_cache.jsonl")

    jobs, cards = [], {}
    for pmid in pmids:
        s = studies[pmid]
        try:
            study_type = Study.model_validate(s).study_type
        except Exception:  # noqa: BLE001
            study_type = None
        f = sorted((payload / "fulltext" / "versions" / s["study_id"]).glob("*"))[-1]
        raw = f.read_bytes()
        texts = {"current": pmc.jats_to_text(raw), "new": jats_to_text_with_floats(raw)}
        card_resp = client.ask_text(CARD_MODEL, CARD_SYSTEM, f"Title: {s.get('title')}\n\nText (abstract and methods):\n{methods_head(texts['new'])}",
                                    CARD_VERSION, max_tokens=2500, timeout=240)
        try:
            card = first_json_object(card_resp.get("text") or "")
        except ValueError:
            card = {"error": "study card not parseable"}
        cards[pmid] = card
        print(f"{pmid}: text current {len(texts['current'])} chars, new {len(texts['new'])} chars; study_type={study_type}; "
              f"card groups: {[g.get('name') for g in card.get('comparator_groups') or []]}")
        for variant, text in texts.items():
            system = _system_for(study_type) + ("\n\n" + LABEL_RULES if variant == "new" else "")
            for chunk in plan_chunks(text).chunks:
                context = ("STUDY CONTEXT (from this paper's abstract and methods; use it to write complete labels, "
                           "do not extract claims from it):\n" + json.dumps(card, ensure_ascii=False, indent=1) + "\n\n") if variant == "new" else ""
                user = (f"Scope: {scope or '(none)'}\n\nTitle: {s.get('title') or '(no title)'}\n\n{context}"
                        f"Source chunk: {chunk.chunk_id} ({chunk.ordinal})\nSection: {chunk.section or '(unknown)'}\n"
                        f"Paper text:\n{chunk.text or '(no text)'}\n\nExtract the claims as the specified JSON array.")
                for model in MODELS:
                    jobs.append({"pmid": pmid, "variant": variant, "model": model, "ordinal": chunk.ordinal,
                                 "section": chunk.section, "chars": len(chunk.text), "system": system, "user": user})
    json.dump(cards, open(out_dir / "pilot_cards.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(f"jobs: {len(jobs)} extractor calls")

    def work(job):
        r = client.ask_text(job["model"], job["system"], job["user"], NEW_VERSION if job["variant"] == "new" else BASE_VERSION)
        rec = {k: job[k] for k in ("pmid", "variant", "model", "ordinal", "section", "chars")}
        rec.update({"ok": r.get("ok"), "cost": r.get("cost"), "finish_reason": r.get("finish_reason"),
                    "completion_tokens": r.get("completion_tokens"), "error": r.get("error"), "drafts": []})
        if r.get("ok"):
            try:
                rec["drafts"] = [d for d in _json_array(r["text"]) if isinstance(d, dict)]
            except Exception as e:  # noqa: BLE001
                rec["drafts"] = salvage_array(r["text"])
                rec["error"] = f"array not complete ({type(e).__name__}); kept the {len(rec['drafts'])} complete claims"
        return rec

    with ThreadPoolExecutor(max_workers=8) as ex, open(out_dir / "pilot_calls.jsonl", "w", encoding="utf-8") as fh:
        for rec in ex.map(work, jobs):
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
            print(f"  {rec['pmid']} {rec['variant']:7s} {rec['model'].split('/')[1][:22]:22s} chunk {rec['ordinal']} "
                  f"({(rec['section'] or '')[:26]:26s}) drafts {len(rec['drafts']):3d} out_tok {rec['completion_tokens']} "
                  f"{rec['finish_reason']} {rec['error'] or ''}")
    print(f"new calls {client.calls}, cost ${client.spent:.3f}")


if __name__ == "__main__":
    main()
