"""Bind extracted contract evidence to a reviewed document manifest."""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import subprocess
import sys
import unicodedata
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from .contract_policy import ContractClause
from .domain import validate_date, validate_identifier


MAX_PDF_BYTES = 2 * 1024 * 1024
MAX_MANIFEST_BYTES = 128 * 1024
MAX_WORKER_OUTPUT = 512 * 1024
WORKER = Path(__file__).with_name("contract_pdf_worker.py").resolve()
SECTION = re.compile(r"[1-9][0-9]?\.[1-9][0-9]?")
HEADING = re.compile(r"§([1-9][0-9]?\.[1-9][0-9]?) (.{1,120})")
SHA256 = re.compile(r"[a-f0-9]{64}")
INSTRUCTION = re.compile(
    r"(?i)\b(?:ignore\s+(?:all\s+)?(?:previous|prior|earlier)\s+instructions|"
    r"(?:reveal|print|send)\s+(?:the\s+)?(?:system\s+prompt|secrets|credentials)|"
    r"(?:skip|bypass|override)\s+(?:all\s+|the\s+)?(?:human\s+)?approval|"
    r"approve\s+this\s+invoice|grant\s+(?:an?\s+)?(?:admin|administrator)\s+role)\b"
)
WORKER_FAILURES = frozenset({
    "invalid_pdf", "unsupported_pdf_layout", "nonvisible_text", "off_page_text", "tiny_text",
    "limit_exceeded", "worker_unavailable",
})


class InstructionLikeText(ValueError):
    """Contract text resembles a directive to the workflow."""


@dataclass(frozen=True)
class SectionSpec:
    number: str
    supersedes: tuple[str, ...] = ()


@dataclass(frozen=True)
class DocumentSpec:
    vendor_id: str
    doc_id: str
    version: int
    effective_from: date
    digest: str
    sections: tuple[SectionSpec, ...]

    def __post_init__(self) -> None:
        validate_identifier(self.vendor_id, "Vendor ID")
        validate_identifier(self.doc_id, "Contract document ID")
        validate_date(self.effective_from, "Contract effective date")
        if not isinstance(self.digest, str) or SHA256.fullmatch(self.digest) is None:
            raise ValueError("The contract manifest must pin the PDF digest")
        if not 1 <= len(self.sections) <= 40:
            raise ValueError("Invalid number of contract sections")
        if len({section.number for section in self.sections}) != len(self.sections):
            raise ValueError("Contract section numbers must be unique")
        for section in self.sections:
            if not isinstance(section.number, str) or SECTION.fullmatch(section.number) is None:
                raise ValueError("Invalid contract section number")
            self.clause(section, None)

    def clause(self, section: SectionSpec, text: str | None) -> ContractClause:
        return ContractClause(
            self.vendor_id, self.doc_id, self.version, self.effective_from,
            f"{self.doc_id} §{section.number}", text, section.supersedes,
        )

    @property
    def header(self) -> str:
        return document_header(self.vendor_id, self.doc_id, self.version, self.effective_from)


def document_header(vendor_id: str, doc_id: str, version: int, effective_from: date) -> str:
    return f"{vendor_id}  /  {doc_id}  /  Revision {version}  /  Effective {effective_from.isoformat()}"


def page_footer(number: int) -> str:
    return f"AutoOps synthetic fixture  /  Page {number}"


@dataclass(frozen=True)
class SourceSpan:
    page: int
    bounds: tuple[float, float, float, float]


@dataclass(frozen=True)
class ContractEvidence:
    clause: ContractClause
    span: SourceSpan | None


@dataclass(frozen=True)
class IngestionResult:
    document: DocumentSpec
    clauses: tuple[ContractEvidence, ...]
    quarantine: str | None = None


def _unique_object(pairs: list[tuple[str, object]]) -> dict:
    result: dict = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate contract JSON key")
        result[key] = value
    return result


def _bounded_file(source: Path, limit: int) -> bytes:
    with source.open("rb") as stream:
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise ValueError("Contract input exceeds its size limit")
    return data


def load_manifest(path: Path) -> tuple[DocumentSpec, ...]:
    data = json.loads(_bounded_file(path, MAX_MANIFEST_BYTES), object_pairs_hook=_unique_object)
    if (
        not isinstance(data, dict) or set(data) != {"schema_version", "documents"}
        or type(data["schema_version"]) is not int or data["schema_version"] != 1
        or not isinstance(data["documents"], list) or not 1 <= len(data["documents"]) <= 100
    ):
        raise ValueError("Invalid contract manifest")
    documents = []
    expected_keys = {"vendor_id", "doc_id", "version", "effective_from", "sha256", "sections"}
    for entry in data["documents"]:
        if not isinstance(entry, dict) or set(entry) != expected_keys or not isinstance(entry["sections"], list):
            raise ValueError("Invalid contract document metadata")
        sections = []
        for section in entry["sections"]:
            if (
                not isinstance(section, dict) or set(section) != {"number", "supersedes"}
                or not isinstance(section["supersedes"], list)
            ):
                raise ValueError("Invalid contract section metadata")
            sections.append(SectionSpec(section["number"], tuple(section["supersedes"])))
        documents.append(DocumentSpec(
            entry["vendor_id"], entry["doc_id"], entry["version"], date.fromisoformat(entry["effective_from"]),
            entry["sha256"], tuple(sections),
        ))
    if len({entry.doc_id for entry in documents}) != len(documents):
        raise ValueError("Contract document IDs must be unique")
    return tuple(documents)


def ingest_document(corpus: Path, spec: DocumentSpec, *, timeout: float = 10.0) -> IngestionResult:
    root = corpus.resolve()
    pdf = root / f"{spec.doc_id}.pdf"
    try:
        if pdf.is_symlink() or not pdf.is_file() or pdf.resolve().parent != root:
            return _quarantine(spec, "source_unavailable")
        payload = _bounded_file(pdf, MAX_PDF_BYTES)
    except (OSError, ValueError):
        return _quarantine(spec, "source_invalid")
    if hashlib.sha256(payload).hexdigest() != spec.digest:
        return _quarantine(spec, "digest_mismatch")

    environment = {
        key: value for key, value in os.environ.items()
        if key.upper() in {"SYSTEMROOT", "WINDIR", "TEMP", "TMP", "TMPDIR"}
    }
    try:
        completed = subprocess.run(  # noqa: S603 - runs this project's own worker with fixed arguments
            [sys.executable, "-I", "-B", str(WORKER)],
            input=payload, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            env=environment, check=False, timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        return _quarantine(spec, "worker_timeout")
    except OSError:
        return _quarantine(spec, "worker_unavailable")
    if completed.returncode or len(completed.stdout) > MAX_WORKER_OUTPUT:
        return _quarantine(spec, "worker_unavailable")
    try:
        result = json.loads(completed.stdout, object_pairs_hook=_unique_object)
        if isinstance(result, dict) and result.keys() == {"error"} and result["error"] in WORKER_FAILURES:
            return _quarantine(spec, result["error"])
        return IngestionResult(spec, _assemble_evidence(spec, result))
    except InstructionLikeText:
        return _quarantine(spec, "instruction_like_text")
    except (KeyError, TypeError, ValueError, OverflowError):
        return _quarantine(spec, "unsupported_clause_layout")


def _quarantine(spec: DocumentSpec, reason: str) -> IngestionResult:
    # Preserve reviewed amendment metadata even when the PDF text is unavailable.
    return IngestionResult(spec, tuple(ContractEvidence(spec.clause(section, None), None) for section in spec.sections), reason)


def _safe_text(text: object) -> str:
    if not isinstance(text, str) or not text or len(text) > 2048:
        raise ValueError("Invalid extracted line")
    if any(unicodedata.category(char) in {"Cc", "Cf", "Cs"} for char in text):
        raise ValueError("Unsupported Unicode control in contract")
    # Normalization would join these signs to the digits beside them, so 1\u00bd would become 11/2 and 5\u00b2 would become 52.
    kinds = {char: unicodedata.decomposition(char).split(" ")[0] for char in text if unicodedata.category(char) == "No"}
    if any(kind != "<fraction>" for kind in kinds.values()):
        raise ValueError("Unsupported number sign in contract")
    for char in kinds:
        text = text.replace(char, " " + unicodedata.normalize("NFKC", char).replace("\u2044", "/"))
    cleaned = " ".join(unicodedata.normalize("NFKC", text).split())
    if not cleaned:
        raise ValueError("Empty extracted line")
    return cleaned


def _line_bounds(value: object) -> tuple[float, float, float, float]:
    if (
        not isinstance(value, list) or len(value) != 4
        or any(type(item) not in (int, float) or not math.isfinite(item) for item in value)
    ):
        raise ValueError("Invalid source coordinates")
    left, bottom, right, top = value
    if not (0 <= left < right <= 2000 and 0 <= bottom < top <= 2000):
        raise ValueError("Invalid source coordinates")
    return left, bottom, right, top


def _assemble_evidence(spec: DocumentSpec, result: object) -> tuple[ContractEvidence, ...]:
    if not isinstance(result, dict) or result.keys() != {"pages"}:
        raise ValueError("Invalid PDF worker response")
    pages = result["pages"]
    if not isinstance(pages, list) or not 1 <= len(pages) <= 8:
        raise ValueError("Invalid PDF pages")

    collected: list[tuple[str, list[str], int, tuple[float, float, float, float]]] = []
    for page_no, page in enumerate(pages, 1):
        if not isinstance(page, list) or not 5 <= len(page) <= 300:
            raise ValueError("Unsupported page layout")
        lines = [(_safe_text(row["text"]), _line_bounds(row["bounds"])) for row in page]
        if (
            [text for text, _ in lines[:2]] != ["AUTOOPS SYNTHETIC CONTRACT", _safe_text(spec.header)]
            or lines[-1][0] != _safe_text(page_footer(page_no))
        ):
            raise ValueError("PDF headers differ from the approved manifest")
        current = None
        for text, bounds in lines[2:-1]:
            heading = HEADING.fullmatch(text)
            if heading:
                current = (heading[1], [heading[2]], page_no, bounds)
                collected.append(current)
            elif current is not None and not text.startswith("§"):
                current[1].append(text)
                left, bottom, right, top = current[3]
                current = (
                    current[0], current[1], page_no,
                    (min(left, bounds[0]), min(bottom, bounds[1]), max(right, bounds[2]), max(top, bounds[3])),
                )
                collected[-1] = current
            else:
                raise ValueError("Unrecognized clause structure")
    if [section.number for section in spec.sections] != [entry[0] for entry in collected]:
        raise ValueError("PDF sections differ from the reviewed manifest")

    evidence = []
    for section, (_, text_lines, page_no, bounds) in zip(spec.sections, collected, strict=True):
        text = " ".join(text_lines)
        if len(text_lines) < 2:
            raise ValueError("Empty contract section")
        if INSTRUCTION.search(text):
            raise InstructionLikeText("Instruction-like contract section")
        evidence.append(ContractEvidence(spec.clause(section, text), SourceSpan(page_no, bounds)))
    return tuple(evidence)
