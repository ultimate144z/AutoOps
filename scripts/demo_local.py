"""Start a disposable review demo on loopback or smoke-test it headlessly."""

from __future__ import annotations

import argparse
import getpass
import http.client
import json
import os
import secrets
import socket
import subprocess
import sys
import tempfile
import time
from contextlib import ExitStack, closing
from pathlib import Path

from psycopg.conninfo import make_conninfo

from scripts.generate_contracts import build_corpus, build_wording_contracts
from scripts.test_erp import ROOT, ErpServer, invoice, order, receipt
from services.autoops.autoops.case_auth import password_record


BUSINESS_DATE = "2026-02-02"
# The fixed patterns cannot read this clause, so the local model has to select the wording.
WORDING_VENDOR = "V-101"
WORDING = "A 2% credit on late goods is payable when more than 3 days have gone by."
ROLES = {"autoops_workflow": "WORKFLOW", "autoops_workflow_audit": "WORKFLOW_AUDIT",
         "autoops_outbox_executor": "OUTBOX", "autoops_checkpoint": "CHECKPOINT"}


def _available_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind(("127.0.0.1", 0))
        return listener.getsockname()[1]


def _request(port: int, method: str, path: str, value=None, token=None):
    headers = {"Accept": "application/json"}
    if value is not None:
        headers["Content-Type"] = "application/json"
    if token is not None:
        headers["Authorization"] = f"Bearer {token}"
    with closing(http.client.HTTPConnection("127.0.0.1", port, timeout=5)) as connection:
        connection.request(method, path, json.dumps(value) if value is not None else None, headers)
        response = connection.getresponse()
        payload = response.read(256_000)
        return response.status, payload


def _expect(response, status):
    actual, body = response
    if actual != status:
        raise RuntimeError(f"Local smoke request returned HTTP {actual}, expected HTTP {status}")
    return json.loads(body) if isinstance(body, (bytes, str)) else body


def _seed(server: ErpServer, name: str, price: int, note: str = "", *, late_vendor: str | None = None) -> str:
    po_id, invoice_id = f"PO-{name}", f"INV-{name}"
    token = server.ingest_token
    bill = invoice(invoice_id, po_id)
    purchase = order(po_id)
    if late_vendor:
        purchase.update(vendorId=late_vendor, deliveryDueOn="2026-01-25")
        purchase["lines"][0]["unitPrice"] = price
        bill["vendorId"] = late_vendor
    bill["lines"][0].update(unitPrice=price, lineTotal=100*price)
    bill.update(total=100*price, note=note)
    for path, body in (("purchase-orders", purchase), ("invoices", bill)):
        _expect(server.request("POST", f"/api/v1/{path}", body, token=token), 201)
    _expect(server.request("POST", "/api/v1/idoc/goods-receipts", body=receipt(po_id, f"GR-{name}"),
                           headers={"Content-Type": "application/xml"}, token=token), 202)
    return invoice_id


def _wait_ready(port, process):
    deadline = time.monotonic()+25
    while time.monotonic() < deadline and process.poll() is None:
        try:
            status, _ = _request(port, "GET", "/readyz")
            if status == 200:
                return
        except OSError:
            pass
        time.sleep(.25)
    raise RuntimeError("The case API did not become ready")


def _demo(args, directory, passwords, on_ready=None):
    """Start the services and seed the cases. `on_ready` receives the console address, and the demo stops when it returns."""
    server = ErpServer(args.dotnet, directory, args.postgres_bin.resolve())
    processes = []
    use_model = args.ollama_port is not None
    roles = {**ROLES, **({"autoops_policy_writer": "POLICY_WRITER", "autoops_policy_reader": "POLICY_READER"} if use_model else {})}
    credentials = {role: secrets.token_hex(32) for role in roles}
    try:
        server.environment.update(TEMP=str(directory), TMP=str(directory), TMPDIR=str(directory))
        server.environment.update({f"AUTOOPS_{label}_DB_PASSWORD": credentials[role] for role, label in roles.items()})
        server.start()
        server.environment["PGPASSWORD"] = server.environment["AUTOOPS_MIGRATION_DB_PASSWORD"]
        migrations = (["002-policy.sql"] if use_model else [])+["003-workflow.sql", "004-case-service.sql"]
        for name in migrations:
            server.run_native("psql", "--no-psqlrc", "--dbname=autoops", "--file", str(ROOT/"deploy"/"db"/name))
        server.environment.pop("PGPASSWORD")
        cases = [(name, _seed(server, name, price, note)) for name, price, note in (
            ("CLEAN", 10, ""), ("VARIANCE", 11, ""), ("REVIEW", 10, "Vendor claims this was approved by phone."),
        )]
        if use_model:
            cases += [("LATE", _seed(server, "LATE", 12, late_vendor="V-006")),
                      ("WORDING", _seed(server, "WORDING", 12, late_vendor=WORDING_VENDOR))]

        def dsn(role):
            return make_conninfo(host="127.0.0.1", port=server.environment["PGPORT"], dbname="autoops",
                                 user=role, password=credentials[role])

        port = args.port or _available_port()
        origin = f"http://127.0.0.1:{port}"
        erp = f"http://127.0.0.1:{server.port}"
        roles = {"manager": "AP_MANAGER", "controller": "CONTROLLER", "viewer": "DEMO_VIEWER"}
        accounts = {line: {"role": roles[line], "password_record": password_record(secret)}
                    for line, secret in passwords.items()}
        inherited = {key: value for key, value in os.environ.items() if not key.startswith("AUTOOPS_")}
        common = dict(inherited, AUTOOPS_ERP_URL=erp, TEMP=str(directory), TMP=str(directory))
        app_env = dict(common, AUTOOPS_ERP_READ_TOKEN=server.read_token, AUTOOPS_PORT=str(port), AUTOOPS_ORIGIN=origin,
                       AUTOOPS_WORKFLOW_DB_DSN=dsn("autoops_workflow"), AUTOOPS_CHECKPOINT_DSN=dsn("autoops_checkpoint"),
                       AUTOOPS_APPROVAL_SIGNING_KEY=secrets.token_hex(32), AUTOOPS_SESSION_SIGNING_KEY=secrets.token_hex(32),
                       AUTOOPS_ACCOUNTS_JSON=json.dumps(accounts), AUTOOPS_BUSINESS_DATE=BUSINESS_DATE)
        worker_env = dict(common, AUTOOPS_ERP_EXECUTE_TOKEN=server.execute_token,
                          AUTOOPS_OUTBOX_DB_DSN=dsn("autoops_outbox_executor"))
        services = [("scripts.run_cases", app_env, "case-api.log"), ("scripts.run_outbox", worker_env, "executor.log")]
        if use_model:
            root = directory/"contracts"
            manifest = json.loads(build_corpus(root).read_text(encoding="utf-8"))
            extra = json.loads(build_wording_contracts(directory/"wording", {WORDING_VENDOR: WORDING}).read_text(encoding="utf-8"))
            for document in extra["documents"]:
                (root/f"{document['doc_id']}.pdf").write_bytes((directory/"wording"/f"{document['doc_id']}.pdf").read_bytes())
            manifest["documents"] += extra["documents"]
            (root/"manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
            subprocess.run([sys.executable, "-m", "scripts.load_contracts", "--contracts-dir", str(root),
                            "--models-dir", str(args.models_dir.resolve())], cwd=ROOT,
                           env=dict(common, AUTOOPS_POLICY_WRITER_DSN=dsn("autoops_policy_writer")), check=True, timeout=100)
            mcp = dict(common, AUTOOPS_ERP_READ_TOKEN=server.read_token, AUTOOPS_POLICY_READER_DSN=dsn("autoops_policy_reader"),
                       AUTOOPS_MCP_ORIGIN=f"http://127.0.0.1:{_available_port()}", AUTOOPS_MCP_SIGNING_KEY=secrets.token_hex(32),
                       AUTOOPS_EMBEDDING_MODELS=str(args.models_dir.resolve()))
            for attribute in ("AUTOOPS_POLICY_READER_DSN", "AUTOOPS_MCP_ORIGIN", "AUTOOPS_MCP_SIGNING_KEY", "AUTOOPS_EMBEDDING_MODELS"):
                app_env[attribute] = mcp[attribute]
            app_env["AUTOOPS_OLLAMA_PORT"] = str(args.ollama_port)
            if args.ollama_model:
                app_env["AUTOOPS_OLLAMA_MODEL"] = args.ollama_model
            services.append(("scripts.run_mcp", mcp, "mcp.log"))
        with ExitStack() as logs:
            for module, env, name in services:
                log = logs.enter_context((directory/name).open("wb"))
                processes.append(subprocess.Popen([sys.executable, "-m", module], cwd=ROOT, env=env, stdout=log,
                                                   stderr=subprocess.STDOUT))
            _wait_ready(port, processes[0])
            token = _expect(_request(port, "POST", "/auth/login", {"user": "manager", "password": passwords["manager"]}),
                            200)["access_token"]
            case_ids = {}

            def submit(name, invoice_id):
                case_ids[name] = _expect(_request(port, "POST", "/cases", {"invoice_id": invoice_id, "as_of": BUSINESS_DATE},
                                                  token), 202)["case_id"]

            def wait_status(name, expected):
                deadline = time.monotonic()+25
                while time.monotonic() < deadline:
                    if any(process.poll() is not None for process in processes):
                        raise RuntimeError("A demo service stopped unexpectedly")
                    case = _expect(_request(port, "GET", "/cases/"+case_ids[name], token=token), 200)
                    if case["current_status"] == expected:
                        return case
                    if case["current_status"] in {"NEEDS_HUMAN", "NEEDS_REVIEW", "CLOSED"}:
                        reason = (case["record"] or {}).get("reason") or case["last_error"] or "unexpected final state"
                        raise RuntimeError(f"{name} reached {case['current_status']} with {reason}")
                    time.sleep(.35)
                raise RuntimeError(f"{name} did not reach {expected} in the demo")

            submit(*cases[0])
            clean = wait_status("CLEAN", "CLOSED")
            for case in cases[1:3] if args.smoke else cases[1:]:
                submit(*case)
            pending = wait_status("VARIANCE", "AWAITING_APPROVAL")
            wait_status("REVIEW", "NEEDS_HUMAN")
            if not clean["erp_action_id"]:
                raise RuntimeError("The clean release did not have a verified ERP action")
            if args.smoke:
                _expect(_request(port, "POST", f"/cases/{case_ids['VARIANCE']}/approve",
                                 {"reviewed_hash": pending["reviewed_hash"]}, token), 202)
                if not wait_status("VARIANCE", "CLOSED")["erp_action_id"]:
                    raise RuntimeError("The approved action did not have an ERP read-back")
                print("Local smoke passed: clean release, human approval, ERP read-back, and off-system claim escalation.")
                if use_model:
                    for item, clause, amount, source in ((cases[3], "CT-006-BASE §5.1", "1188.00", "patterns"),
                                                         (cases[4], f"CT-{WORDING_VENDOR[2:]}-BASE §5.1", "1176.00", "model")):
                        name = item[0]
                        submit(*item)
                        proposed = wait_status(name, "AWAITING_APPROVAL")
                        proof = proposed["record"]
                        pages = {row["id"]: row["page"] for row in proof["evidence"]["hits"]}
                        if (proof["proposal"]["clause_ids"] != [clause] or pages.get(clause) != 1 or proof["amount"] != amount
                                or proof["contract_terms"]["source"] != source):
                            raise RuntimeError(f"{name} did not keep the expected amount, source page, and reader")
                        _expect(_request(port, "POST", f"/cases/{case_ids[name]}/approve",
                                         {"reviewed_hash": proposed["reviewed_hash"]}, token), 202)
                        if not wait_status(name, "CLOSED")["erp_action_id"]:
                            raise RuntimeError(f"{name} did not have an ERP read-back")
                    print("Contract smoke passed: live pgvector clauses, scoped MCP read, cited deductions, and reviewed ERP actions. "
                          "The local model read the unusual wording.")
            elif on_ready is not None:
                on_ready(origin)
            else:
                print(f"Review console is available at {origin}. Sign in as manager, controller, or viewer.", flush=True)
                try:
                    while all(process.poll() is None for process in processes):
                        time.sleep(1)
                except KeyboardInterrupt:
                    pass
    finally:
        for process in reversed(processes):
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)
        server.close()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--postgres-bin", required=True, type=Path)
    parser.add_argument("--dotnet", default=os.getenv("AUTOOPS_DOTNET", "dotnet"))
    parser.add_argument("--work-dir", type=Path)
    parser.add_argument("--port", type=int)
    parser.add_argument("--ollama-port", type=int, help="Add contract retrieval, a local model reader, and two late-delivery cases")
    parser.add_argument("--ollama-model", help="Select the local model tag for this demo")
    parser.add_argument("--models-dir", type=Path, default=ROOT/".local"/"embedding-models")
    parser.add_argument("--smoke", action="store_true")
    args = parser.parse_args()
    if args.port is not None and not 1 <= args.port <= 65535:
        parser.error("The application port must be 1 to 65535")
    if args.ollama_port is not None and not 1 <= args.ollama_port <= 65535:
        parser.error("The local Ollama port must be 1 to 65535")
    if args.ollama_model and args.ollama_port is None:
        parser.error("Selecting a model tag requires a local Ollama port")
    passwords = {user: secrets.token_urlsafe(24) if args.smoke else getpass.getpass(f"Password for {user} (16+ characters): ")
                 for user in ("manager", "controller", "viewer")}
    if len(set(passwords.values())) != len(passwords) or any(not 16 <= len(value) <= 128 for value in passwords.values()):
        parser.error("Choose three different passwords of 16 to 128 characters")
    with tempfile.TemporaryDirectory(prefix="autoops-demo-", dir=args.work_dir) as temporary:
        _demo(args, Path(temporary), passwords)


if __name__ == "__main__":
    main()
