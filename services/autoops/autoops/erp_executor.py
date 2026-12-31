"""Apply and read back one previously approved action using the executor credential."""

from __future__ import annotations

import http.client
import json
import re
from contextlib import closing
from dataclasses import dataclass
from decimal import Decimal

from .domain import validate_decimal, validate_identifier
from .erp_client import SERVICE_TOKEN, _erp_origin, _unique_object, _version
from .review_policy import APPROVER_ROLES, Action, Role


ACTION_ROUTES = {
    Action.RELEASE: ("release", "RELEASED"), Action.HOLD: ("hold", "HELD"),
    Action.SHORT_PAY: ("short-pay", "SHORT_PAID"), Action.CREDIT_MEMO: ("credit-memo-request", "CREDIT_REQUESTED"),
    Action.REJECT: ("reject", "REJECTED"),
}
REASON_CODE = "HUMAN_REVIEWED"
MAX_RESPONSE = 16 * 1024
ACTION_ID = re.compile(r"[a-f0-9]{32}")


class ExecutionError(RuntimeError):
    def __init__(self, code: str, *, retryable: bool) -> None:
        super().__init__(code)
        self.code = code
        self.retryable = retryable


@dataclass(frozen=True)
class ApprovedErpAction:
    idempotency_key: str
    invoice_id: str
    action: Action
    amount: Decimal | None
    approver_id: str | None
    approver_role: Role | str
    ledger_version: int
    invoice_version: int

    def __post_init__(self) -> None:
        validate_identifier(self.invoice_id, "Invoice ID")
        _version(self.ledger_version)
        _version(self.invoice_version)
        if not isinstance(self.idempotency_key, str) or SERVICE_TOKEN.fullmatch(self.idempotency_key) is None:
            raise ValueError("Invalid ERP idempotency key")
        if not isinstance(self.action, Action) or self.action not in ACTION_ROUTES:
            raise ValueError("An ERP action requires a supported write")
        if self.approver_role == "SYSTEM":
            if self.approver_id is not None or self.action != Action.RELEASE:
                raise ValueError("The system principal can only release a clean invoice")
        else:
            validate_identifier(self.approver_id or "", "Approver ID")
            if not isinstance(self.approver_role, Role) or self.approver_role not in APPROVER_ROLES:
                raise ValueError("An ERP action requires an approver role")
        if self.action in {Action.RELEASE, Action.SHORT_PAY, Action.CREDIT_MEMO}:
            if self.amount is None:
                raise ValueError("This ERP action requires an amount")
            validate_decimal(self.amount, "ERP action amount", scale=2, positive=self.action != Action.RELEASE)
        elif self.amount is not None:
            raise ValueError("This ERP action cannot have an amount")


def _request_body(action: ApprovedErpAction) -> bytes:
    fields = {
        "expectedLedgerVersion": action.ledger_version, "expectedInvoiceVersion": action.invoice_version,
        "approverId": action.approver_id, "approverRole": action.approver_role,
        "reasonCode": "CLEAN_MATCH" if action.approver_role == "SYSTEM" else REASON_CODE,
    }
    number = "null" if action.amount is None else format(action.amount, ".2f")
    # Emit an exact JSON number for decimal amounts while escaping all string fields with the JSON encoder.
    return (json.dumps(fields, separators=(",", ":"))[:-1] + f',"amount":{number}}}').encode("ascii")


class ErpExecutor:
    def __init__(self, base_url: str, execute_token: str, timeout: float = 5.0) -> None:
        self._connection, self._host, self._port = _erp_origin(base_url)
        if not isinstance(execute_token, str) or SERVICE_TOKEN.fullmatch(execute_token) is None:
            raise ValueError("ERP execute credentials must be 32-byte lowercase hex tokens")
        if not 0 < timeout <= 15:
            raise ValueError("ERP execution timeout must be between zero and 15 seconds")
        self._execute_token = execute_token
        self._timeout = timeout

    def deliver(self, action: ApprovedErpAction) -> str:
        route, status = ACTION_ROUTES[action.action]
        posted = self._request("POST", f"/api/v1/invoices/{action.invoice_id}/actions/{route}",
                               body=_request_body(action), key=action.idempotency_key)
        try:
            action_id = posted["id"]
            if not isinstance(action_id, str) or ACTION_ID.fullmatch(action_id) is None:
                raise ValueError("Invalid ERP action ID")
            for name, expected in {
                "invoiceId": action.invoice_id, "action": route, "status": status,
                "approverId": action.approver_id, "approverRole": action.approver_role,
                "reasonCode": "CLEAN_MATCH" if action.approver_role == "SYSTEM" else REASON_CODE,
            }.items():
                if posted[name] != expected:
                    raise ValueError("ERP action response differs from the approved action")
            if (_version(posted["invoiceVersion"]), _version(posted["ledgerVersion"])) != (
                action.invoice_version + 1, action.ledger_version + 1,
            ):
                raise ValueError("ERP action response has inconsistent versions")
            amount = posted["amount"]
            if amount != action.amount or (amount is not None and type(amount) not in (int, Decimal)):
                raise ValueError("ERP action response differs from the approved amount")
        except (KeyError, ValueError):
            raise ExecutionError("erp_response_mismatch", retryable=False) from None
        readback = self._request("GET", f"/api/v1/actions/{action_id}")
        if readback != posted:
            raise ExecutionError("erp_readback_mismatch", retryable=False)
        return action_id

    def _request(self, method: str, path: str, *, body: bytes | None = None, key: str = "") -> dict:
        headers = {"Authorization": f"Bearer {self._execute_token}", "Accept": "application/json"}
        if body is not None:
            headers.update({"Content-Type": "application/json", "Idempotency-Key": key})
        try:
            with closing(self._connection(self._host, self._port, timeout=self._timeout)) as connection:
                connection.request(method, path, body=body, headers=headers)
                response = connection.getresponse()
                if response.status != 200:
                    retryable = response.status in (408, 429) or response.status >= 500
                    raise ExecutionError(f"erp_http_{response.status}", retryable=retryable)
                content_type = response.getheader("Content-Type", "").split(";", 1)[0].strip().lower()
                payload = response.read(MAX_RESPONSE + 1)
        except (OSError, http.client.HTTPException):
            raise ExecutionError("erp_unavailable", retryable=True) from None
        if content_type != "application/json" or len(payload) > MAX_RESPONSE:
            raise ExecutionError("erp_response_invalid", retryable=False)
        try:
            value = json.loads(payload, object_pairs_hook=_unique_object, parse_float=Decimal)
        except ValueError:
            raise ExecutionError("erp_response_invalid", retryable=False) from None
        if not isinstance(value, dict):
            raise ExecutionError("erp_response_invalid", retryable=False)
        return value
