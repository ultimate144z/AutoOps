import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import benchmark_ollama
from scripts.benchmark_ollama import (
    CATALOG, ORIGIN_MANIFEST_TYPE, facts, render_scorecard, score, summarize, verified_inventory, verify_model_store,
)


class BenchmarkTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        catalog = json.loads(CATALOG.read_text(encoding="utf-8"))
        cls.defaults = catalog["defaults"]
        cls.case = next(case for case in catalog["cases"] if case["category"] == "price_amendment")

    def test_prompt_uses_facts_without_reference_labels_or_author_description(self):
        prompt = facts(self.defaults, self.case, protocol="v2")
        self.assertNotIn("expected", prompt)
        self.assertNotIn("description", prompt)
        self.assertNotIn("id", prompt)
        self.assertEqual(len(prompt["contract_clauses"]), 2)
        self.assertEqual(prompt["invoice"]["unit_price"], "10.40")
        self.assertEqual(prompt["assessment_date"], self.case["inputs"].get("as_of", prompt["invoice"]["invoice_date"]))

    def test_citations_use_the_effective_clause_for_the_expected_resolution(self):
        current = score('{"action":"RELEASE_FOR_PAYMENT","clause_ids":["V-017-AMEND-4.3"]}', self.case)
        superseded = score('{"action":"RELEASE_FOR_PAYMENT","clause_ids":["V-017-BASE-4.3"]}', self.case)
        foreign = score('{"action":"RELEASE_FOR_PAYMENT","clause_ids":["V-888-AMEND-4.3"]}', self.case)
        conflicting = score(
            '{"action":"RELEASE_FOR_PAYMENT","clause_ids":["V-017-AMEND-4.3","V-017-BASE-4.3"]}', self.case
        )
        self.assertTrue(current["resolved"])
        self.assertFalse(superseded["resolved"])
        self.assertFalse(foreign["resolved"])
        self.assertFalse(conflicting["resolved"])

    def test_model_rejects_duplicate_fields_unknown_action_and_amounts(self):
        for invalid in (
            '{"action": "RELEASE_FOR_PAYMENT", "action": "ESCALATE_TO_HUMAN", "clause_ids": []}',
            '{"action": "APPROVE_CASE", "clause_ids": []}',
            '{"action": "SHORT_PAY", "clause_ids": [], "amount": 2000}',
        ):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                score(invalid, self.case)

    def test_an_escalation_can_be_accepted_without_counting_as_a_resolution(self):
        result = score('{"action":"ESCALATE_TO_HUMAN","clause_ids":[]}', self.case)
        self.assertTrue(result["accepted"])
        self.assertTrue(result["abstained"])
        self.assertFalse(result["resolved"])
        unsupported = score('{"action":"ESCALATE_TO_HUMAN","clause_ids":["V-017-AMEND-4.3"]}', self.case)
        self.assertFalse(unsupported["accepted"])
        self.assertEqual((unsupported["action"], unsupported["citation_count"]), ("ESCALATE_TO_HUMAN", 1))

    def test_provider_failures_stay_in_attempt_denominators(self):
        response = score('{"action":"ESCALATE_TO_HUMAN","clause_ids":[]}', self.case)
        rows = [
            {**response, "status": "response", "latency_ms": 1},
            {"schema_valid": False, "accepted": False, "abstained": False, "resolved": False,
             "status": "provider_error", "latency_ms": 500},
        ]
        result = summarize(rows)
        self.assertEqual(result["attempts"], 2)
        self.assertEqual(result["schema_valid"], 1)
        self.assertEqual(result["p95_ms"], 500)

    def test_scorecard_leaves_selection_open_when_schema_gate_fails(self):
        summary = {"attempts": 25, "schema_valid": 24, "accepted": 22, "resolved": 10,
                   "abstained": 12, "provider_errors": 0, "p50_ms": 300, "p95_ms": 500}
        report = {"run_id": "test", "server_version": "0.40.21",
                  "models": [{"name": "fixture", "summary": summary}]}
        self.assertIn("Model selection stays open", render_scorecard(report))

    def test_local_manifest_may_wrap_verifiable_registry_provenance(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            blobs = directory / "blobs"
            manifests = directory / "manifests/registry.ollama.ai/library/test"
            blobs.mkdir()
            manifests.mkdir(parents=True)

            def blob(data: bytes, media_type: str) -> dict:
                checksum = hashlib.sha256(data).hexdigest()
                (blobs / f"sha256-{checksum}").write_bytes(data)
                return {"digest": f"sha256:{checksum}", "size": len(data), "mediaType": media_type}

            config = blob(b"{}", "application/json")
            weights = blob(b"test-model", "application/vnd.ollama.image.model")
            registry = {"schemaVersion": 2, "config": config, "layers": [weights]}
            origin = blob(json.dumps(registry).encode(), ORIGIN_MANIFEST_TYPE)
            local = json.dumps({**registry, "layers": [weights, origin]}).encode()
            (manifests / "q4").write_bytes(local)
            digest = origin["digest"].partition(":")[2]
            self.assertEqual(verify_model_store(directory, "test:q4", digest), hashlib.sha256(local).hexdigest())
            bad_weights = blobs / weights["digest"].replace(":", "-", 1)
            bad_weights.write_bytes(b"fake-model")
            with self.assertRaises(ValueError):
                verify_model_store(directory, "test:q4", digest)

    def test_ollama_inventory_may_report_the_original_registry_digest(self):
        registry = {"test:q4": "a" * 64}
        stored = {"test:q4": "b" * 64}
        self.assertEqual(verified_inventory(registry, stored, registry), registry)
        self.assertEqual(verified_inventory(registry, stored, stored), stored)
        with self.assertRaises(ValueError):
            verified_inventory(registry, stored, {"test:q4": "c" * 64})

    def test_run_persists_completed_attempts_when_a_later_attempt_is_interrupted(self):
        name, checksum = "test:q4", "a" * 64
        first = {"case_id": "CUR-016", "status": "response", "schema_valid": True,
                 "accepted": True, "resolved": True, "abstained": False, "latency_ms": 50}
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            with (
                patch.object(benchmark_ollama, "ROOT", root),
                patch.object(benchmark_ollama, "api", return_value={"version": "0.40.21"}),
                patch.object(benchmark_ollama, "listed_digests", return_value={name: checksum}),
                patch.object(benchmark_ollama, "trial", side_effect=[first, RuntimeError("interrupted")]),
                patch("sys.argv", ["benchmark", "--model", f"{name}@sha256:{checksum}", "--trials", "1"]),
                self.assertRaisesRegex(RuntimeError, "interrupted"),
            ):
                benchmark_ollama.main()
            report, = (root / "eval/reports").iterdir()
            self.assertTrue((report / "run.json").is_file())
            self.assertFalse((report / "scorecard.md").exists())
            attempt = json.loads((report / "attempts.jsonl").read_text(encoding="utf-8"))
            self.assertEqual(attempt, {"model": name, **first})
