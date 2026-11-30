"""Offline stub checks only; these never run the three real-paper replays."""
import json
from pathlib import Path
import socket
import tempfile
import unittest

from full_pipeline_pilot import CONFIG, digest, write_json
from replay_working_pilot import (CacheOnlyPost, CacheMiss, NetworkForbidden,
                                  compare_semantics, copy_rejected_fixture, network_disabled)


class ReplayTests(unittest.TestCase):
    def test_rejected_length_fixture_preserves_failure_and_requires_exact_request(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            frozen, replay = root / "frozen", root / "replay"
            config = {**CONFIG, "reconcile_max_tokens": 64000}
            request = {"url": "https://example.invalid", "body": {"model": "stub-judge",
                       "messages": [{"role": "user", "content": "fixture"}],
                       "max_tokens": 64000, "usage": {"include": True}}}
            key = digest(json.dumps(request, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode())
            write_json(frozen / "requests" / f"{key}.json", request)
            raw = json.dumps({"choices": [{"finish_reason": "length", "message": {"content": '[{"partial":'}}],
                              "usage": {"cost": 1.25, "completion_tokens": 64000}}).encode()
            response_path = frozen / "responses" / "rejected.json"
            response_path.parent.mkdir()
            response_path.write_bytes(raw)
            record = {"request_sha256": key, "response_path": str(response_path), "role": "reconciliation",
                      "finish_reason": "length", "actual_cost_usd": 1.25}
            entry = copy_rejected_fixture(frozen, replay, record, 0)
            write_json(replay / "replay_response_order.json", {f"reconciliation:{key}": [entry]})
            client = CacheOnlyPost(replay, config, root / "normal-cache")
            original_body = json.dumps({k:v for k,v in request["body"].items() if k not in {"usage", "max_tokens"}}).encode()
            with network_disabled():
                with self.assertRaisesRegex(ValueError, "Incomplete API response: finish_reason=length"):
                    client.post("reconciliation", request["url"], {"Authorization": "dummy"}, original_body)
                client.config["reconcile_max_tokens"] = 64001
                with self.assertRaises(CacheMiss):
                    client.post("reconciliation", request["url"], {}, original_body)
            self.assertEqual(client.spent, 0)
            self.assertEqual(client.records[0]["finish_reason"], "length")
            self.assertEqual(client.records[0]["replay_fixture_kind"], "rejected_response_fixture")
            self.assertFalse(client.records[0]["response_accepted"])
            self.assertFalse((root / "normal-cache" / f"{key}.json").exists())
            fixture = json.loads((replay / entry["path"]).read_text())
            self.assertEqual((replay / fixture["raw_response_path"]).read_bytes(), raw)

    def test_cache_hit_uses_dummy_and_miss_stops_before_network(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            client = CacheOnlyPost(root / "worker", dict(CONFIG), root / "cache")
            self.assertFalse(client.execute)
            request = {"model": "stub", "messages": [{"role": "user", "content": "fixture"}], "usage": {"include": True}}
            url = "https://example.invalid"
            key = digest(json.dumps({"url": url, "body": request}, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode())
            write_json(root / "cache" / f"{key}.json", {"request_sha256": key,
                "response": {"choices": [{"finish_reason": "stop", "message": {"content": "[]"}}],
                             "usage": {"cost": .25, "prompt_tokens": 3, "completion_tokens": 2}}})
            body = json.dumps({k:v for k,v in request.items() if k != "usage"}).encode()
            with network_disabled():
                response = client.post("extractor_a", url, {"Authorization": "dummy-only"}, body)
                self.assertEqual(json.loads(response)["choices"][0]["message"]["content"], "[]")
                with self.assertRaises(CacheMiss):
                    client.post("extractor_a", url, {}, b'{"model":"different"}')
                with self.assertRaises(NetworkForbidden):
                    socket.getaddrinfo("example.invalid", 443)
            self.assertEqual(client.spent, 0)
            self.assertTrue(client.records[0]["cached"])
            self.assertFalse(json.loads((root / "worker/cache_miss.json").read_text())["network_attempted"])
            self.assertNotIn("dummy-only", "".join(p.read_text() for p in root.rglob("*.json")))

    def test_semantic_digest_ignores_run_metadata_and_detects_findings(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            a = {"claim_id": "c_one", "study_id": "s_one", "finding": {"effect": "HR", "value": .9},
                 "provenance": {"path": "/old", "date": "old"},
                 "relevance": {"disposition": "protocol_specific", "decided_at": "old"},
                 "extraction_check": {"status": "verified", "checked_at": "old", "attempts": 2}}
            b = {**a, "provenance": {"path": "/new", "date": "new"},
                 "relevance": {"disposition": "protocol_specific", "decided_at": "new"},
                 "extraction_check": {"status": "verified", "checked_at": "new", "attempts": 1}}
            write_json(root / "frozen/claims/c_one.json", a)
            write_json(root / "working/claims/c_one.json", b)
            self.assertTrue(compare_semantics(root / "frozen", root / "working", "claims")["semantic_equal"])
            b["finding"] = {"effect": "HR", "value": 1.1}
            write_json(root / "working/claims/c_one.json", b)
            result = compare_semantics(root / "frozen", root / "working", "claims")
            self.assertFalse(result["semantic_equal"])
            self.assertEqual(result["changed_claim_fields"][0]["changed_fields"], ["finding"])


if __name__ == "__main__":
    unittest.main()
