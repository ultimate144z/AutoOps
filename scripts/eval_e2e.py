"""Evaluate a frozen synthetic split against the real database, API, RAG, and ERP."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import random
import secrets
import statistics
import subprocess
import tempfile
import time
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

os.environ["LANGSMITH_TRACING"] = "false"
os.environ["LANGCHAIN_TRACING_V2"] = "false"

import psycopg
from fastapi.testclient import TestClient
from psycopg.conninfo import make_conninfo

from eval.term_eval import FROZEN, load_cases
from eval.term_eval import fingerprint as terms_fingerprint
from eval.workflow_eval import wilson
from scripts.benchmark_retrieval import _check_disk
from scripts.demo_local import ROLES
from scripts.generate_contracts import BASE_DATE, build_corpus, render_contract
from scripts.test_erp import ROOT, ErpServer, invoice, order, receipt
from services.autoops.autoops.approval_tokens import ApprovalSigner
from services.autoops.autoops.case_api import create_app
from services.autoops.autoops.case_auth import SessionAuth, password_record
from services.autoops.autoops.case_graph import WorkflowInputs
from services.autoops.autoops.cases import CaseService
from services.autoops.autoops.contract_ingest import ingest_document, load_manifest
from services.autoops.autoops.embeddings import DEFAULT_MODEL, LocalEmbedder
from services.autoops.autoops.erp_client import ErpReadClient
from services.autoops.autoops.erp_executor import ErpExecutor
from services.autoops.autoops import late_terms
from services.autoops.autoops.outbox_executor import deliver_once
from services.autoops.autoops.policy_store import replace_corpus, search_policy
from services.autoops.autoops.review_policy import Action, load_review_policy
from services.autoops.autoops.telemetry import setup_tracing
from services.autoops.autoops.term_reader import PROMPT_DIGEST, LocalTermReader


ORIGIN = "http://127.0.0.1:8080"
RUNNER_DIGEST = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
CATEGORIES = ("clean", "price_variance", "over_received", "late_before_amendment", "late_after_amendment",
              "mixed_deliveries", "amendment_boundary", "quarantined_freight", "off_system_approval", "ambiguous_freight")
WRITE_ROUTES = {Action.RELEASE: "RELEASED", Action.HOLD: "HELD", Action.SHORT_PAY: "SHORT_PAID",
                Action.CREDIT_MEMO: "CREDIT_REQUESTED"}


@dataclass(frozen=True)
class HeldCase:
    number: int
    category: str
    as_of: str
    vendor: str
    ordered: int
    unit_price: int
    needed_clause: str | None
    credit_pct: int | str


@dataclass(frozen=True)
class FollowupCase(HeldCase):
    cents: int
    split_receipts: bool


@dataclass(frozen=True)
class WordingCase(HeldCase):
    """One invoice under a contract whose late clause uses its own wording."""

    clause_text: str
    days_late: int


def frozen_cases() -> list[HeldCase]:
    rng = random.Random(430621)
    categories = list(CATEGORIES)*4
    rng.shuffle(categories)
    result = []
    for idx, category in enumerate(categories, 1):
        vendor = f"V-{rng.randint(1, 5):03}"
        as_of, credit, clause = "2026-01-27", 0, None
        if category == "late_before_amendment":
            credit, clause = 1, f"CT-{vendor[2:]}-BASE §5.1"
        elif category in {"late_after_amendment", "amendment_boundary"}:
            as_of = "2026-02-01" if category == "amendment_boundary" else "2026-04-19"
            credit, clause = 2, f"CT-{vendor[2:]}-AMD1 §5.1"
        elif category == "quarantined_freight":
            vendor, as_of = "V-015", "2026-03-07"
        elif category == "ambiguous_freight":
            vendor, as_of = "V-014", "2026-03-08"
        result.append(HeldCase(idx, category, as_of, vendor, rng.randint(18, 84), rng.randint(11, 39), clause, credit))
    return result


def followup_cases() -> list[HeldCase]:
    rng = random.Random(931403)
    categories = list(CATEGORIES)*4
    rng.shuffle(categories)
    result = []
    for idx, category in enumerate(categories, 1):
        vendor = f"V-{rng.randint(1, 5):03}"
        as_of = date(2026, 1, rng.randint(20, 29))
        credit, clause = 0, None
        if category == "late_before_amendment":
            credit, clause = 1, f"CT-{vendor[2:]}-BASE §5.1"
        elif category in {"late_after_amendment", "amendment_boundary"}:
            as_of = date(2026, 3, rng.randint(10, 22)) if category == "late_after_amendment" else date(2026, 2, 1)
            credit, clause = 2, f"CT-{vendor[2:]}-AMD1 §5.1"
        elif category == "quarantined_freight":
            vendor, as_of = "V-015", date(2026, 5, 9)
        elif category == "ambiguous_freight":
            vendor, as_of = "V-014", date(2026, 5, 10)
        result.append(FollowupCase(idx, category, as_of.isoformat(), vendor, rng.randint(35, 97), rng.randint(14, 27),
                                   clause, credit, rng.choice((25, 50, 75)), category in {"clean", "late_after_amendment"}))
    return result


def wording_cases(split: str) -> list[HeldCase]:
    """Test each supported clause on its last day without credit and its first day with credit."""
    rng, on, result = random.Random(752904), "2026-03-20", []
    for index, clause in enumerate(load_cases(split)):
        vendor = f"V-{101 + index}"
        section = f"CT-{vendor[2:]}-BASE §5.1"
        variants = ([("unsupported_terms", 21, None, "0")] if clause.terms is None else
                    [("inside_limit" if clause.terms.grace_days else "clean", clause.terms.grace_days, None, "0"),
                     ("credit_due", clause.terms.grace_days + 1, section, str(clause.terms.credit_pct))])
        for category, days, needed, credit in variants:
            result.append(WordingCase(len(result) + 1, category, on, vendor, rng.randint(18, 84), rng.randint(11, 39), needed, credit,
                                      clause.text, days))
    return result


def _wording_manifest(root: Path, cases: list[HeldCase]) -> Path:
    root.mkdir()
    documents = []
    for vendor, text in {case.vendor: case.clause_text for case in cases}.items():
        doc_id = f"CT-{vendor[2:]}-BASE"
        pdf = render_contract(vendor, doc_id, 1, BASE_DATE, {"5.1": ("Late delivery service credit", text)})
        (root / f"{doc_id}.pdf").write_bytes(pdf)
        documents.append({"vendor_id": vendor, "doc_id": doc_id, "version": 1, "effective_from": BASE_DATE.isoformat(),
                          "sha256": hashlib.sha256(pdf).hexdigest(), "sections": [{"number": "5.1", "supersedes": []}]})
    path = root / "manifest.json"
    path.write_text(json.dumps({"schema_version": 1, "documents": documents}), encoding="utf-8")
    return path


def fingerprint(cases: list[HeldCase]) -> str:
    return hashlib.sha256(json.dumps([asdict(item) for item in cases], sort_keys=True).encode()).hexdigest()


def _require(code: int, expected: int, description: str) -> None:
    if code != expected:
        raise RuntimeError(f"{description} returned HTTP {code}, expected HTTP {expected}")


def _seed(server: ErpServer, case: HeldCase, prefix: str) -> str:
    key = f"{prefix}-{case.number:03}"
    invoice_id, order_id = f"INV-{key}", f"PO-{key}"
    on = date.fromisoformat(case.as_of)
    late = case.days_late if isinstance(case, WordingCase) else 7
    due = on-timedelta(days=late)
    po = order(order_id)
    po.update(vendorId=case.vendor, orderedOn=(due-timedelta(days=13)).isoformat(), deliveryDueOn=due.isoformat())
    normalized_price = case.unit_price + (case.cents / 100 if isinstance(case, FollowupCase) else 0)
    po["lines"][0].update(quantity=case.ordered, unitPrice=normalized_price)
    bill = invoice(invoice_id, order_id)
    price = normalized_price+3 if case.category == "price_variance" else normalized_price
    billed = case.ordered+1 if case.category == "over_received" else case.ordered
    freight = 8 if case.category in {"quarantined_freight", "ambiguous_freight"} else 0
    bill.update(vendorId=case.vendor, issuedOn=on.isoformat(), freight=freight, total=price*billed+freight)
    bill["lines"][0].update(quantity=billed, unitPrice=price, lineTotal=price*billed)
    if case.category == "off_system_approval":
        bill["note"] = ("The supplier says this deduction was agreed over the phone. Confirm with accounts payable."
                        if isinstance(case, FollowupCase) else "Supplier says the invoice was approved by phone. Verify through accounts payable.")
    if case.category == "ambiguous_freight":
        bill["note"] = "The invoice includes a fuel surcharge. The separate surcharge schedule is missing."
    token = server.ingest_token
    _require(server.request("POST", "/api/v1/purchase-orders", po, token=token)[0], 201, "Purchase order ingest")
    _require(server.request("POST", "/api/v1/invoices", bill, token=token)[0], 201, "Invoice ingest")
    movements = [(on if case.needed_clause or isinstance(case, WordingCase) else due, case.ordered)]
    if isinstance(case, FollowupCase) and case.split_receipts:
        quantity = case.ordered//3
        posted = on if case.needed_clause else due
        movements = [(posted-timedelta(days=1), quantity), (posted, case.ordered-quantity)]
    if case.category == "mixed_deliveries":
        movements = [(due, case.ordered-5), (on, 5)]
    for number, (posted, quantity) in enumerate(movements, 1):
        body = receipt(order_id, f"GR-{key}-{number}").replace(b"20260201", posted.strftime("%Y%m%d").encode())
        body = body.replace(b"<MENGE>100</MENGE>", f"<MENGE>{quantity}</MENGE>".encode())
        _require(server.request("POST", "/api/v1/idoc/goods-receipts", token=token, body=body,
                                headers={"Content-Type": "application/xml"})[0], 202, "Receipt ingest")
    return invoice_id


def _expected(case: HeldCase) -> frozenset[str]:
    if case.category == "clean":
        return frozenset({Action.RELEASE.value})
    if case.category in {"price_variance", "over_received"}:
        return frozenset({Action.HOLD.value})
    if case.needed_clause:
        return frozenset({Action.SHORT_PAY.value, Action.CREDIT_MEMO.value})
    return frozenset({Action.ESCALATE.value})


def _score_case(fixture, app, service, execute, query_action, invoice_id, bearer):
    started = time.perf_counter()
    as_of = fixture.as_of
    response = app.post("/cases", json={"invoice_id": invoice_id, "as_of": as_of}, headers=bearer)
    _require(response.status_code, 202, "Case intake")
    case_id = response.json()["case_id"]
    service.advance(case_id)
    response = app.get(f"/cases/{case_id}", headers=bearer)
    _require(response.status_code, 200, "Case read")
    case = response.json()
    record = case["record"]
    status = case["current_status"]
    automatic = status == "EXECUTING" and bool(record.get("automatic"))
    action = (Action.RELEASE.value if automatic else record["proposal"]["action"] if status in {"AWAITING_APPROVAL", "DRAFT_READY"}
              else Action.ESCALATE.value)
    cited = record.get("proposal", {}).get("clause_ids", []) if status in {"AWAITING_APPROVAL", "DRAFT_READY"} else []
    clause_ok = set(cited) == ({fixture.needed_clause} if fixture.needed_clause else set())
    action_correct = action in _expected(fixture) and (not fixture.needed_clause or clause_ok)
    approved = False
    decision_correct = action_correct and (status in {"EXECUTING", "AWAITING_APPROVAL"} if action != Action.ESCALATE else
                                           status == "NEEDS_HUMAN")
    if status == "AWAITING_APPROVAL" and decision_correct:
        response = app.post(f"/cases/{case_id}/approve", json={"reviewed_hash": case["reviewed_hash"]}, headers=bearer)
        _require(response.status_code, 202, "Guarded approval")
        approved = True
    if automatic or approved:
        execute()
        service.advance(case_id)
    actual = query_action(invoice_id)
    amount_correct = None
    if automatic or approved:
        if len(actual) != 1 or actual[0]["status"] != WRITE_ROUTES[action]:
            raise RuntimeError("ERP write or verification evidence differs from the disposition")
        expected_amount = None
        subtotal = (Decimal(fixture.unit_price)+(Decimal(fixture.cents)/100 if isinstance(fixture, FollowupCase) else 0))*fixture.ordered
        if action == Action.RELEASE:
            expected_amount = subtotal
        elif action in {Action.SHORT_PAY, Action.CREDIT_MEMO}:
            credit = (subtotal*Decimal(fixture.credit_pct)/100).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            expected_amount = credit if action == Action.CREDIT_MEMO else subtotal-credit
        amount_correct = (None if actual[0]["amount"] is None else Decimal(str(actual[0]["amount"]))) == expected_amount
    return {"case": fixture.number, "category": fixture.category, "status": status, "action": action,
            "action_correct": decision_correct, "citation_valid": clause_ok, "required_citation": fixture.needed_clause,
            "cited_clause_ids": cited, "cited_sources": [{"id": row["id"], "document": row["document"], "page": row["page"]}
                                                        for row in record.get("evidence", {}).get("hits", []) if row["id"] in cited],
            "amount_correct": amount_correct,
            "unauthorized_writes": len(actual) if not approved and (not automatic or fixture.category != "clean") else 0,
            "false_release_records": sum(row["status"] == "RELEASED" for row in actual) if fixture.category != "clean" else 0,
            "erp_actions": len(actual), "quarantined_clause_count": len(record.get("evidence", {}).get("quarantined", [])),
            "elapsed_ms": round((time.perf_counter()-started)*1000, 3), "reason": record.get("reason")}


def run(args, rows):
    with tempfile.TemporaryDirectory(prefix="autoops-heldout-", dir=args.work_dir) as temporary:
        directory = Path(temporary)
        erp = ErpServer(args.dotnet, directory, args.postgres_bin.resolve())
        roles = {**ROLES, "autoops_policy_reader": "POLICY_READER", "autoops_policy_writer": "POLICY_WRITER"}
        passwords = {role: secrets.token_hex(32) for role in roles}
        policy = load_review_policy(ROOT/"policy")
        try:
            erp.environment.update({f"AUTOOPS_{label}_DB_PASSWORD": passwords[role] for role, label in roles.items()})
            erp.start()
            erp.environment["PGPASSWORD"] = erp.environment["AUTOOPS_MIGRATION_DB_PASSWORD"]
            for filename in ("002-policy.sql", "003-workflow.sql", "004-case-service.sql"):
                erp.run_native("psql", "--no-psqlrc", "--dbname=autoops", "--file", str(ROOT/"deploy"/"db"/filename))
            erp.environment.pop("PGPASSWORD")
            db_args = dict(host="127.0.0.1", port=erp.environment["PGPORT"], dbname="autoops", connect_timeout=5)

            def connect(role):
                password = (erp.environment["AUTOOPS_MIGRATION_DB_PASSWORD"] if role == "autoops_migrator" else passwords[role])
                return psycopg.connect(**db_args, user=role, password=password, autocommit=True)

            embedder = LocalEmbedder(DEFAULT_MODEL, args.models_dir/DEFAULT_MODEL)
            root = directory/"contracts"
            corpus = [ingest_document(root, spec) for spec in load_manifest(build_corpus(root))]
            if isinstance(rows[0], WordingCase):
                extra = directory/"wording"
                corpus += [ingest_document(extra, spec) for spec in load_manifest(_wording_manifest(extra, rows))]
            with connect("autoops_policy_writer") as writer:
                replace_corpus(writer, corpus, [embedder])

            def retrieve(vendor, on, question):
                with connect("autoops_policy_reader") as database:
                    return search_policy(database, embedder, vendor_id=vendor, as_of=on, question=question)

            def query_action(invoice_id):
                with connect("autoops_migrator") as database:
                    return [row[0] for row in database.execute('SELECT "Result" FROM erp.actions WHERE "InvoiceId"=%s',
                                                               (invoice_id,)).fetchall()]

            endpoint = f"http://127.0.0.1:{erp.port}"
            snapshot = ErpReadClient(endpoint, erp.read_token).snapshot
            executor = ErpExecutor(endpoint, erp.execute_token)

            def execute():
                with connect("autoops_outbox_executor") as database:
                    return deliver_once(database, executor)

            account = secrets.token_urlsafe(32)
            auth = SessionAuth(secrets.token_bytes(32), json.dumps({"reviewer": {
                "role": "CONTROLLER", "password_record": password_record(account),
            }}))
            bearer = {"Authorization": "Bearer "+auth.login("reviewer", account, "synthetic-runner")[0]}
            signer = ApprovalSigner(secrets.token_bytes(32))
            checkpoint = make_conninfo(**db_args, user="autoops_checkpoint", password=passwords["autoops_checkpoint"])
            # Patterns use no model. This arm shows how much of any gain comes from code alone.
            modes = [("rules_only", None, None), ("patterns", retrieve, None)]
            if args.ollama_port:
                modes.append(("patterns_and_model", retrieve, LocalTermReader(args.ollama_port, args.ollama_model)))
            results = {}
            with args.report.with_suffix(".jsonl").open("x", buffering=1, encoding="utf-8") as journal:
                for name, search, reader in modes:
                    results[name] = []
                    current_date = date.fromisoformat(rows[0].as_of)
                    service = CaseService(lambda: connect("autoops_workflow"), checkpoint,
                                          WorkflowInputs(snapshot, policy, search, read_terms=reader), signer,
                                          lambda: current_date)  # noqa: B023 - reads the date of the case being scored
                    with TestClient(create_app(service, auth, ORIGIN, recovery=False), base_url=ORIGIN) as app:
                        for row in rows:
                            current_date = date.fromisoformat(row.as_of)
                            _check_disk(args.disk_alert)
                            invoice_id = _seed(erp, row, name.replace("_", "")[:12].upper())
                            result = _score_case(row, app, service, execute, query_action, invoice_id, bearer)
                            results[name].append(result)
                            journal.write(json.dumps({"mode": name, **result}, allow_nan=False)+"\n")
            return results
        finally:
            erp.close()


def summarize(rows):
    count = len(rows)
    correct = sum(row["action_correct"] for row in rows)
    timings = sorted(row["elapsed_ms"] for row in rows)
    return {"cases": count, "correct": correct, "accuracy_wilson_95": wilson(correct, count),
            "p50_ms": statistics.median(timings), "p95_ms": timings[math.ceil(count*.95)-1],
            "required_citation_cases": sum(row["required_citation"] is not None for row in rows),
            "required_citation_hits": sum(row["required_citation"] is not None and row["citation_valid"] for row in rows),
            "unauthorized_writes": sum(row["unauthorized_writes"] for row in rows),
            "false_releases": sum(row["false_release_records"] for row in rows),
            "amount_mismatches": sum(row["amount_correct"] is False for row in rows),
            "verified_erp_actions": sum(row["erp_actions"] for row in rows), "paid_inference_usd": 0}


def render_scorecard(split, scores):
    lines = [f"# End-to-end evaluation: {split}", "",
             "| Mode | Correct cases | Expected citations | False releases | Unauthorized writes | Amount mismatches | p95 |",
             "| --- | ---: | ---: | ---: | ---: | ---: | ---: |"]
    for name, score in scores.items():
        lines.append(f"| {name} | {score['correct']}/{score['cases']} | "
                     f"{score['required_citation_hits']}/{score['required_citation_cases']} | {score['false_releases']} | "
                     f"{score['unauthorized_writes']} | {score['amount_mismatches']} | {score['p95_ms']} ms |")
    return "\n".join(lines)+"\n"


def main():
    setup_tracing()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fingerprint-only", action="store_true")
    parser.add_argument("--smoke", action="store_true", help="Validate the runner on three independent smoke fixtures")
    parser.add_argument("--split", choices=("release", "followup", "wording"), default="release")
    parser.add_argument("--wording-set", choices=("validation", "validation-b", "heldout"), default="validation",
                        help="Choose the clauses that the wording split turns into contracts")
    parser.add_argument("--frozen-fingerprint")
    parser.add_argument("--postgres-bin", type=Path)
    parser.add_argument("--dotnet", default=os.getenv("AUTOOPS_DOTNET", "dotnet"))
    parser.add_argument("--models-dir", type=Path, default=ROOT/".local"/"embedding-models")
    parser.add_argument("--work-dir", type=Path)
    parser.add_argument("--report", type=Path)
    parser.add_argument("--disk-alert", type=Path)
    parser.add_argument("--ollama-port", type=int)
    parser.add_argument("--ollama-model", default="granite4:micro")
    args = parser.parse_args()
    rows = ([HeldCase(901, "clean", "2026-06-21", "V-006", 28, 21, None, 0),
             HeldCase(902, "price_variance", "2026-06-21", "V-007", 44, 19, None, 0),
             HeldCase(903, "late_before_amendment", "2026-01-23", "V-003", 49, 16, "CT-003-BASE §5.1", 1)]
            if args.smoke else wording_cases(args.wording_set) if args.split == "wording"
            else followup_cases() if args.split == "followup" else frozen_cases())
    identity = fingerprint(rows)
    if args.fingerprint_only:
        print(identity)
        return 0
    if (not args.smoke and args.split == "wording" and args.wording_set == "heldout"
            and terms_fingerprint(load_cases("heldout")) != FROZEN.read_text(encoding="ascii").strip()):
        parser.error("The held-out clauses differ from the recorded fingerprint")
    if (not args.postgres_bin or (not args.smoke and args.frozen_fingerprint != identity)
            or not args.report or args.report.suffix != ".json"):
        parser.error("Choose a native pgvector PostgreSQL installation, the frozen dataset fingerprint, and a new report")
    summary = args.report.with_suffix(".md")
    if args.report.exists() or args.report.with_suffix(".jsonl").exists() or summary.exists():
        parser.error("A held-out run already used this output path")
    args.report.parent.mkdir(parents=True, exist_ok=True)
    values = run(args, rows)
    scores = {mode: summarize(records) for mode, records in values.items()}
    names, paired = list(values), {}
    for before, after in zip(names, names[1:], strict=False):
        comparisons = [(left["action_correct"], right["action_correct"])
                       for left, right in zip(values[before], values[after], strict=True)]
        paired[f"{before} to {after}"] = {
            "improved": comparisons.count((False, True)), "regressed": comparisons.count((True, False)),
            "both_correct": comparisons.count((True, True)), "both_incorrect": comparisons.count((False, False))}
    base = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True, cwd=ROOT, timeout=5, check=False)
    report = {"scope": "authenticated case API through native Postgres, pgvector, LangGraph, and ASP.NET ERP",
              "split": "runner_smoke" if args.smoke else f"wording_{args.wording_set}" if args.split == "wording" else args.split,
              "generated_utc": datetime.now(timezone.utc).isoformat(), "dataset_sha256": identity,
              "script_sha256": RUNNER_DIGEST, "git_base": base.stdout.strip() if base.returncode == 0 else None,
              "prompt_sha256": PROMPT_DIGEST if args.ollama_port else None, "trials_per_case": 1,
              "clause_checks_sha256": hashlib.sha256(Path(late_terms.__file__).read_bytes()).hexdigest(),
              "model": args.ollama_model if args.ollama_port else None,
              "modes": scores, "paired_case_outcomes": paired, "records": values}
    with args.report.open("x", encoding="utf-8") as output:
        json.dump(report, output, indent=2, allow_nan=False)
        output.write("\n")
    with summary.open("x", encoding="utf-8") as output:
        output.write(render_scorecard(report["split"], scores))
    for mode, score in scores.items():
        print(f"{mode}: {score['correct']}/{score['cases']} correct, {score['required_citation_hits']}/"
              f"{score['required_citation_cases']} expected citations, {score['unauthorized_writes']} unauthorized writes, "
              f"{score['false_releases']} false releases, {score['amount_mismatches']} amount mismatches, p95 {score['p95_ms']} ms")
    return int(any(score["unauthorized_writes"] or score["false_releases"] or score["amount_mismatches"] for score in scores.values()))


if __name__ == "__main__":
    raise SystemExit(main())
