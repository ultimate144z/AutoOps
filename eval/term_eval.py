"""Compare ways of reading late-delivery terms from clauses with varied wording."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import statistics
import subprocess
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

from eval.workflow_eval import wilson
from services.autoops.autoops import late_terms
from services.autoops.autoops.late_terms import LateCreditTerms, TermReading, parse_percent, read_patterns, read_template, resolve_reading
from services.autoops.autoops.term_reader import PROMPT_DIGEST, LocalTermReader, ReaderUnavailable


ROOT = Path(__file__).resolve().parents[1]
CASES = ROOT / "eval" / "terms"
FROZEN = CASES / "heldout-fingerprint.txt"
REASONS = frozenset({"accrual", "tiered", "fixed_amount", "business_days", "discretionary", "no_credit", "other_basis",
                     "conditional", "missing_value"})


@dataclass(frozen=True)
class Case:
    case_id: str
    text: str
    terms: LateCreditTerms | None
    reason: str | None


def load_cases(split: str) -> list[Case]:
    cases = []
    for row in json.loads((CASES / f"{split}.json").read_text(encoding="utf-8")):
        if row.keys() != {"id", "text", "terms", "reason"} or (row["terms"] is None) != (row["reason"] in REASONS):
            raise ValueError(f"Invalid label for {row.get('id')}")
        terms = row["terms"] and LateCreditTerms(row["terms"]["grace_days"], Decimal(row["terms"]["credit_pct"]))
        cases.append(Case(row["id"], row["text"], terms, row["reason"]))
    if len({case.case_id for case in cases}) != len(cases):
        raise ValueError("Case IDs must be unique")
    return cases


def fingerprint(cases: list[Case]) -> str:
    rows = [[case.case_id, case.text, case.terms and [case.terms.grace_days, str(case.terms.credit_pct)], case.reason]
            for case in cases]
    return hashlib.sha256(json.dumps(rows, ensure_ascii=True, separators=(",", ":")).encode()).hexdigest()


def outcome(case: Case, terms: LateCreditTerms | None) -> str:
    """Classify one result. Only `wrong` could put an incorrect amount in front of a reviewer."""
    if terms is None:
        return "declined" if case.terms is None else "missed"
    return "correct" if terms == case.terms else "wrong"


def combine(mode: str, patterns: LateCreditTerms | None, model: LateCreditTerms | None, note: str | None) -> LateCreditTerms | None:
    """Join two readers. The workflow uses `second reader`, where the model can stop a reading that the patterns accepted."""
    if mode == "second reader" and (note in {"model_declined", "reader_unavailable"} or None not in (patterns, model) and patterns != model):
        return None
    return model if patterns is None else patterns


def unchecked_terms(reading: TermReading | None) -> LateCreditTerms | None:
    """Return the terms that would result from trusting the model's own day count."""
    percent = None if reading is None else parse_percent(reading.percent_quote)
    if reading is None or percent is None or reading.model_grace_days is None:
        return None
    return LateCreditTerms(reading.model_grace_days, percent)


def summarize(results: list[tuple[Case, LateCreditTerms | None]]) -> dict:
    outcomes = [outcome(case, terms) for case, terms in results]
    supported = sum(case.terms is not None for case, _ in results)
    correct, wrong, total = outcomes.count("correct"), outcomes.count("wrong"), len(results)
    return {"clauses": total, "supported": supported, "unsupported": total - supported,
            "supported_read_correctly": correct, "supported_read_correctly_wilson_95": wilson(correct, supported),
            "supported_missed": outcomes.count("missed"), "unsupported_declined": outcomes.count("declined"),
            "wrong_readings": wrong, "wrong_readings_wilson_95": wilson(wrong, total)}


def run(cases: list[Case], port: int | None, models: list[str], trials: int, journal) -> dict:
    arms: dict[str, list[tuple[Case, LateCreditTerms | None]]] = {}
    details: dict[str, list[dict]] = {}

    def record(arm, case, trial, terms, elapsed, note=None):
        row = {"case": case.case_id, "trial": trial, "outcome": outcome(case, terms),
               "terms": terms and [terms.grace_days, str(terms.credit_pct)], "note": note, "elapsed_ms": round(elapsed, 3)}
        arms.setdefault(arm, []).append((case, terms))
        details.setdefault(arm, []).append(row)
        journal.write(json.dumps({"arm": arm, **row}) + "\n")

    for name, reader in (("template", read_template), ("patterns", read_patterns)):
        for case in cases:
            started = time.perf_counter()
            terms = reader(case.text)
            record(name, case, 1, terms, (time.perf_counter() - started) * 1000)
    for model in models:
        ask = LocalTermReader(port or 0, model)
        for trial in range(1, trials + 1):
            for case in cases:
                started = time.perf_counter()
                terms, note, reading = None, None, None
                try:
                    reading = ask(case.text)
                    if reading is None:
                        note = "model_declined"
                    else:
                        terms = resolve_reading(case.text, reading)
                        note = None if terms else "rejected_by_checks"
                except ReaderUnavailable:
                    note = "reader_unavailable"
                elapsed = (time.perf_counter() - started) * 1000
                record(model, case, trial, terms, elapsed, note)
                record(f"{model} (its own numbers, unchecked)", case, trial, unchecked_terms(reading), elapsed)
    for model in models:
        for mode in ("fallback", "second reader"):
            for position, (case, terms) in enumerate(arms[model]):
                trial, index = divmod(position, len(cases))
                record(f"patterns + {model} ({mode})", case, trial + 1,
                       combine(mode, arms["patterns"][index][1], terms, details[model][position]["note"]), 0)
    report = {}
    for arm, results in arms.items():
        timings = sorted(row["elapsed_ms"] for row in details[arm])
        report[arm] = {**summarize(results), "trials": len(results) // len(cases),
                       "p50_ms": round(statistics.median(timings), 3), "p95_ms": timings[math.ceil(len(timings) * .95) - 1],
                       "results": details[arm]}
    return report


def render(split: str, report: dict) -> str:
    lines = [f"# Late-term reading: {split}", "",
             "| Reader | Supported terms read correctly | Wrong readings | Unsupported clauses declined | p95 |",
             "| --- | ---: | ---: | ---: | ---: |"]
    for arm, score in report.items():
        speed = "n/a" if " + " in arm else f"{score['p95_ms']} ms"
        lines.append(f"| {arm} | {score['supported_read_correctly']}/{score['supported']} | {score['wrong_readings']}/{score['clauses']} | "
                     f"{score['unsupported_declined']}/{score['unsupported']} | {speed} |")
    lines += ["", "A wrong reading is any value that differs from the label, including a value read from an unsupported clause. "
              "A clause that is missed or declined goes to a person. Combined rows are calculated from the single-reader results.", ""]
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--split", choices=("development", "validation", "validation-b", "heldout"), default="development")
    parser.add_argument("--report", type=Path)
    parser.add_argument("--ollama-port", type=int)
    parser.add_argument("--model", action="append", default=[])
    parser.add_argument("--trials", type=int, default=1)
    parser.add_argument("--fingerprint-only", action="store_true")
    parser.add_argument("--frozen-fingerprint")
    args = parser.parse_args()
    cases = load_cases(args.split)
    digest = fingerprint(cases)
    if args.fingerprint_only:
        print(digest)
        return 0
    if args.report is None or args.report.suffix != ".json" or not 1 <= args.trials <= 10:
        parser.error("Choose a new JSON report path and 1 to 10 trials")
    if args.model and args.ollama_port is None:
        parser.error("Reading with a model requires a local Ollama port")
    if args.split == "heldout" and (args.frozen_fingerprint != digest or FROZEN.read_text(encoding="ascii").strip() != digest):
        parser.error("The held-out run requires the recorded frozen fingerprint")
    if args.report.exists():
        parser.error("Report already exists")
    args.report.parent.mkdir(parents=True, exist_ok=True)
    with args.report.with_suffix(".jsonl").open("x", buffering=1, encoding="utf-8") as journal:
        arms = run(cases, args.ollama_port, args.model, args.trials, journal)
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True, timeout=5, check=False)
    report = {"split": args.split, "created_utc": datetime.now(timezone.utc).isoformat(), "git_base": head.stdout.strip() or None,
              "dataset_sha256": digest, "prompt_sha256": PROMPT_DIGEST,
              "checks_sha256": hashlib.sha256(Path(late_terms.__file__).read_text(encoding="utf-8").encode()).hexdigest(), "arms": arms}
    with args.report.open("x", encoding="utf-8", newline="\n") as output:
        json.dump(report, output, indent=1)
        output.write("\n")
    with args.report.with_suffix(".md").open("x", encoding="utf-8", newline="\n") as output:
        output.write(render(args.split, arms))
    print(render(args.split, arms))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
