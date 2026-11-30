"""Offline safety checks for the paid-run harness. No live provider calls."""
import json
from pathlib import Path
import tempfile
import unittest

from full_pipeline_pilot import CachedPost, CONFIG, PilotStop, diagnose_worker, write_json


class HarnessTests(unittest.TestCase):
    def response(self, reason="stop", cost=0.1):
        return json.dumps({"choices": [{"finish_reason": reason,
            "message": {"content": "[]"}}], "usage": {"cost": cost,
            "prompt_tokens": 5, "completion_tokens": 2}}).encode()

    def test_cache_full_body_cross_arm_and_budget(self):
        with tempfile.TemporaryDirectory() as temp:
            calls = []
            def sender(url, headers, body):
                calls.append(json.loads(body))
                return self.response()
            root = Path(temp)
            common = root / "shared"
            a = CachedPost(root / "a", {**CONFIG, "extract_max_tokens": 32000}, 0.1, True, sender=sender, cache_directory=common)
            b = CachedPost(root / "b", {**CONFIG, "extract_max_tokens": 32000}, 0.1, True, sender=sender, cache_directory=common)
            body = json.dumps({"model": "fake", "messages": [{"role": "user", "content": "paper"}]}).encode()
            a.post("extractor_a", "https://example.invalid", {"Authorization": "secret"}, body)
            b.post("extractor_a", "https://example.invalid", {"Authorization": "secret"}, body)
            self.assertEqual(len(calls), 1)
            self.assertAlmostEqual(a.spent, 0.1)
            self.assertEqual(b.spent, 0)
            b.config["extract_max_tokens"] += 1
            b.post("extractor_a", "https://example.invalid", {}, body)
            self.assertEqual(len(calls), 2)
            b.config["extract_max_tokens"] += 1
            with self.assertRaises(PilotStop):
                b.post("extractor_a", "https://example.invalid", {}, body)
            self.assertNotIn("secret", "".join(p.read_text() for p in root.rglob("*.json")))

    def test_truncated_response_is_retained_but_never_success_cached(self):
        with tempfile.TemporaryDirectory() as temp:
            client = CachedPost(temp, dict(CONFIG), 1, True, sender=lambda *args:self.response("length"))
            with self.assertRaisesRegex(ValueError, "Incomplete API response"):
                client.post("extractor_a", "https://example.invalid", {}, b'{"model":"fake"}')
            self.assertEqual(len(list((Path(temp) / "responses").glob("*.json"))), 1)
            self.assertEqual(len(list((Path(temp) / "cache").glob("*.json"))), 0)
            self.assertEqual(client.records[0]["finish_reason"], "length")
            self.assertAlmostEqual(client.spent, 0.1)

    def test_unknown_cost_and_default_network_guard(self):
        with tempfile.TemporaryDirectory() as temp:
            disabled = CachedPost(Path(temp)/"disabled", dict(CONFIG), 1)
            with self.assertRaises(PilotStop):
                disabled.post("extractor_a", "https://example.invalid", {}, b'{}')
            unknown = CachedPost(Path(temp)/"unknown", dict(CONFIG), 1, True,
                                 sender=lambda *args:self.response(cost=None))
            with self.assertRaises(PilotStop):
                unknown.post("extractor_a", "https://example.invalid", {}, b'{}')
            self.assertTrue(unknown.records[0]["cost_unknown"])

    def test_diagnostics_separate_paid_and_cached_cost_and_protocol_counts(self):
        with tempfile.TemporaryDirectory() as temp:
            worker = Path(temp)
            write_json(worker / "status.json", {"status": "running"})
            write_json(worker / "store/claims/c_1.json", {"relevance": {"disposition": "protocol_specific"},
                       "extraction_check": {"status": "verified"}})
            write_json(worker / "store/claims/c_2.json", {"relevance": {"disposition": "out_of_scope"}})
            write_json(worker / "store/curated_claims/c_1.json", {"relevance": {"disposition": "protocol_specific"}})
            paid = {"role": "extractor_a", "cached": False, "actual_cost_usd": .2,
                    "usage": {"cost": .2}, "finish_reason": "stop", "request_sha256": "same"}
            replay = {**paid, "cached": True, "actual_cost_usd": 0}
            (worker / "api_calls.jsonl").write_text(json.dumps(paid)+"\n"+json.dumps(replay)+"\n"+'{"unfinished":')
            d = diagnose_worker(worker)
            self.assertEqual(d["protocol_specific_raw_claims"], 1)
            self.assertEqual(d["protocol_specific_curated_claims"], 1)
            self.assertEqual(d["raw_claims"], 2)
            self.assertAlmostEqual(d["api_cost_usd"], .2)
            self.assertAlmostEqual(d["cached_replay_reference_cost_usd"], .2)
            self.assertAlmostEqual(d["stages"]["extractor_a"]["unique_request_reference_cost_usd"], .2)
            self.assertEqual(len(d["snapshot_read_issues"]), 1)
            self.assertEqual(d["stage_completion"]["curation"]["state"], "not_started")


if __name__ == "__main__":
    unittest.main()
