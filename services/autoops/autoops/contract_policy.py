"""Select contract evidence by vendor, effective date, and explicit amendment links."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date

from .domain import validate_date, validate_identifier


class ContractPolicyError(ValueError):
    """The available contract metadata cannot establish a single effective revision."""


def _validate_clause_id(value: str) -> None:
    if (
        not isinstance(value, str)
        or not 1 <= len(value) <= 100
        or value != value.strip()
        or not value.isprintable()
    ):
        raise ValueError("Clause IDs must contain at most 100 printable characters")


@dataclass(frozen=True)
class ContractClause:
    vendor_id: str
    doc_id: str
    version: int
    effective_from: date
    clause_id: str
    text: str | None
    supersedes: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        validate_identifier(self.vendor_id, "Vendor ID")
        validate_identifier(self.doc_id, "Contract document ID")
        validate_date(self.effective_from, "Clause effective date")
        _validate_clause_id(self.clause_id)
        if type(self.version) is not int or self.version < 1:
            raise ValueError("Contract versions must be positive integers")
        if self.text is not None and (
            not isinstance(self.text, str) or len(self.text) > 12_000 or not self.text.strip()
        ):
            raise ValueError("Available clause text must contain 1 to 12000 characters")
        if not isinstance(self.supersedes, tuple):
            raise ValueError("Supersession links must be a tuple of clause IDs")
        for target in self.supersedes:
            _validate_clause_id(target)
        if self.clause_id in self.supersedes or len(set(self.supersedes)) != len(self.supersedes):
            raise ValueError("Supersession links must be distinct and cannot point to the same clause")


@dataclass(frozen=True)
class EffectiveContract:
    available: tuple[ContractClause, ...]
    quarantined_clause_ids: tuple[str, ...]


def select_effective_clauses(
    clauses: Iterable[ContractClause],
    *,
    vendor_id: str,
    as_of: date,
) -> EffectiveContract:
    """Resolve verified metadata before ranking or exposing any clause text."""
    validate_identifier(vendor_id, "Vendor ID")
    validate_date(as_of, "Contract assessment date")

    eligible: dict[str, ContractClause] = {}
    for clause in clauses:
        if clause.vendor_id != vendor_id or clause.effective_from > as_of:
            continue
        if clause.clause_id in eligible:
            raise ContractPolicyError("Multiple records have the same effective clause ID")
        eligible[clause.clause_id] = clause

    superseded: set[str] = set()
    for clause in eligible.values():
        for target in clause.supersedes:
            previous = eligible.get(target)
            if previous is None:
                raise ContractPolicyError("An amendment refers to a clause outside the effective vendor scope")
            if (previous.effective_from, previous.version) >= (clause.effective_from, clause.version):
                raise ContractPolicyError("An amendment must follow the clause it replaces")
            superseded.add(target)

    remaining = sorted(eligible.keys() - superseded)
    _validate_effective_lineages(eligible, remaining)
    available: list[ContractClause] = []
    quarantined: list[str] = []
    for clause_id in remaining:
        clause = eligible[clause_id]
        # A quarantined amendment still prevents a superseded clause from being used.
        if clause.text is None:
            quarantined.append(clause_id)
        else:
            available.append(clause)
    return EffectiveContract(tuple(available), tuple(quarantined))


def _validate_effective_lineages(eligible: dict[str, ContractClause], remaining: list[str]) -> None:
    replacements: dict[str, str] = {}
    for clause_id in remaining:
        pending = list(eligible[clause_id].supersedes)
        while pending:
            ancestor_id = pending.pop()
            replacement = replacements.get(ancestor_id)
            if replacement == clause_id:
                continue
            if replacement is not None:
                raise ContractPolicyError("Competing amendments make the effective clause ambiguous")
            replacements[ancestor_id] = clause_id
            pending.extend(eligible[ancestor_id].supersedes)
