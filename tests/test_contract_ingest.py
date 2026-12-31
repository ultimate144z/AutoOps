from __future__ import annotations

import hashlib
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from scripts.generate_contracts import build_corpus, render_contract
from services.autoops.autoops.contract_ingest import _safe_text, ingest_document, load_manifest


class ContractIngestionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        directory = tempfile.TemporaryDirectory(prefix="autoops-contracts-")
        cls.addClassCleanup(directory.cleanup)
        cls.root = Path(directory.name)
        cls.corpus = cls.root / "corpus"
        cls.manifest = build_corpus(cls.corpus)
        cls.documents = {spec.doc_id: spec for spec in load_manifest(cls.manifest)}

    def test_reproducible_corpus_and_citations_on_both_pages(self) -> None:
        self.assertEqual(build_corpus(self.corpus), self.manifest)
        self.assertEqual(len(self.documents), 22)
        spec = self.documents["CT-001-BASE"]
        result = ingest_document(self.corpus, spec)
        self.assertIsNone(result.quarantine)
        self.assertEqual(len(result.clauses), 12)
        first, last = result.clauses[0], result.clauses[-1]
        self.assertIn("USD 11", first.clause.text)
        self.assertEqual((first.span.page, last.span.page), (1, 2))
        for evidence in result.clauses:
            left, bottom, right, top = evidence.span.bounds
            self.assertTrue(0 < left < right < 612 and 0 < bottom < top < 792)

    def test_fraction_signs_keep_their_value_and_footnote_digits_are_refused(self) -> None:
        self.assertEqual(_safe_text("A 1\u00bd% credit"), "A 1 1/2% credit")
        self.assertEqual(_safe_text("\u00be% of the price"), "3/4% of the price")
        for text in ("more than 5\u00b2 days", "a 2\u00b9% credit", "a 2\u2080% credit"):
            with self.subTest(text=text), self.assertRaises(ValueError):
                _safe_text(text)

    def test_instruction_like_amendment_keeps_only_manifest_metadata(self) -> None:
        spec = self.documents["CT-015-SUSPICIOUS"]
        result = ingest_document(self.corpus, spec)
        self.assertEqual(result.quarantine, "instruction_like_text")
        evidence, = result.clauses
        self.assertIsNone(evidence.clause.text)
        self.assertIsNone(evidence.span)
        self.assertEqual(evidence.clause.supersedes, ("CT-015-BASE §3.1",))

    def test_rejects_hidden_or_unreadable_text(self) -> None:
        spec = self.documents["CT-001-AMD2"]
        for fixture, reason in {
            "white": "nonvisible_text", "off_page": "off_page_text",
            "tiny": "tiny_text", "invisible": "nonvisible_text",
        }.items():
            with self.subTest(fixture=fixture):
                pdf = render_contract(spec.vendor_id, spec.doc_id, spec.version, spec.effective_from,
                                      {"1.1": ("Unit pricing", "The unit price is USD 16.")}, layout_fixture=fixture)
                (self.root / f"{spec.doc_id}.pdf").write_bytes(pdf)
                result = ingest_document(self.root, replace(spec, digest=hashlib.sha256(pdf).hexdigest()))
                self.assertEqual(result.quarantine, reason)
                self.assertIsNone(result.clauses[0].clause.text)

    def test_rejects_digest_mismatch_before_parsing(self) -> None:
        spec = replace(self.documents["CT-001-BASE"], digest="0" * 64)
        self.assertEqual(ingest_document(self.corpus, spec).quarantine, "digest_mismatch")

    def test_rejects_zero_width_and_bidirectional_controls(self) -> None:
        for character in ("\u200b", "\u202e", "\u2067"):
            with self.subTest(character=ascii(character)), self.assertRaises(ValueError):
                _safe_text(f"Synthetic {character} term")

    def test_rejects_identity_mismatch_even_with_matching_digest(self) -> None:
        spec = replace(self.documents["CT-001-BASE"], vendor_id="V-002")
        self.assertEqual(ingest_document(self.corpus, spec).quarantine, "unsupported_clause_layout")

    def test_preserves_an_ambiguous_terms_qualifier_as_cited_evidence(self) -> None:
        result = ingest_document(self.corpus, self.documents["CT-014-BASE"])
        self.assertIsNone(result.quarantine)
        freight = next(clause for clause in result.clauses if clause.clause.clause_id == "CT-014-BASE §3.1")
        self.assertIn("reasonable amounts under a separate schedule", freight.clause.text)
        self.assertEqual(freight.span.page, 1)

    def test_rejects_malformed_pdf_even_with_matching_digest(self) -> None:
        spec = self.documents["CT-001-BASE"]
        payload = b"%PDF-1.7\ninvalid fixture"
        (self.root / f"{spec.doc_id}.pdf").write_bytes(payload)
        spec = replace(spec, digest=hashlib.sha256(payload).hexdigest())
        self.assertEqual(ingest_document(self.root, spec).quarantine, "invalid_pdf")
