"""Authenticate short-lived approval grants before transactional consumption."""

from __future__ import annotations

import base64
import binascii
import hmac
import json
import re
import secrets
from dataclasses import asdict, dataclass

from .domain import validate_identifier
from .erp_client import ErpMatchSnapshot
from .review_policy import APPROVER_ROLES, GuardedResolution, Role, verify_human_review


TTL_SECONDS = 300
TOKEN_PART = re.compile(r"[A-Za-z0-9_-]+")
SHA256_HEX = re.compile(r"[a-f0-9]{64}")
NONCE = re.compile(r"[a-f0-9]{32}")
DOMAIN = b"autoops:approval:v1."


class ApprovalTokenError(ValueError):
    """The approval grant failed authentication or validation."""


@dataclass(frozen=True)
class ApprovalClaims:
    case_id: str
    payload_hash: str
    approver_id: str
    role: Role
    exp: int
    jti: str

    def __post_init__(self) -> None:
        validate_identifier(self.case_id, "Approval case ID")
        validate_identifier(self.approver_id, "Approver ID")
        if (
            not isinstance(self.payload_hash, str) or SHA256_HEX.fullmatch(self.payload_hash) is None
            or not isinstance(self.role, Role) or self.role not in APPROVER_ROLES
            or type(self.exp) is not int or self.exp <= 0
            or not isinstance(self.jti, str) or NONCE.fullmatch(self.jti) is None
        ):
            raise ApprovalTokenError("Invalid approval claims")


def _encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _decode(part: str) -> bytes:
    if TOKEN_PART.fullmatch(part) is None:
        raise ApprovalTokenError("Invalid approval token encoding")
    try:
        raw = base64.b64decode(part + "=" * (-len(part) % 4), altchars=b"-_", validate=True)
    except binascii.Error as error:
        raise ApprovalTokenError("Invalid approval token encoding") from error
    if not hmac.compare_digest(_encode(raw), part):
        raise ApprovalTokenError("Invalid approval token encoding")
    return raw


def _json(claims: ApprovalClaims) -> bytes:
    return json.dumps(asdict(claims), sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("ascii")


def _validate_clock(now: int) -> None:
    if type(now) is not int or now <= 0:
        raise ValueError("Approval clock must supply epoch seconds")


class ApprovalSigner:
    def __init__(self, signing_key: bytes) -> None:
        if not isinstance(signing_key, bytes) or len(signing_key) < 32:
            raise ValueError("An independently generated approval signing key must be at least 32 bytes")
        self._key = signing_key

    def issue(
        self, resolution: GuardedResolution, *, actor_id: str, role: Role, reviewed_hash: str,
        latest: ErpMatchSnapshot, now: int,
    ) -> str:
        """Issue a grant after the authenticated actor passes review checks."""
        _validate_clock(now)
        verify_human_review(resolution, actor_id=actor_id, role=role, reviewed_hash=reviewed_hash, latest=latest)
        claims = ApprovalClaims(resolution.case_id, resolution.payload_hash, actor_id, role,
                                now + TTL_SECONDS, secrets.token_hex(16))
        encoded = _encode(_json(claims))
        signature = hmac.digest(self._key, DOMAIN + encoded.encode("ascii"), "sha256")
        return f"v1.{encoded}.{_encode(signature)}"

    def check(self, token: str, resolution: GuardedResolution, *, latest: ErpMatchSnapshot, now: int) -> ApprovalClaims:
        """Check the grant before consuming its nonce in the same transaction as execution intent."""
        _validate_clock(now)
        if not isinstance(token, str) or not 1 <= len(token) <= 1024 or not token.isascii():
            raise ApprovalTokenError("Invalid approval token")
        version, separator, parts = token.partition(".")
        encoded, second_separator, signature_part = parts.partition(".")
        if version != "v1" or not separator or not second_separator:
            raise ApprovalTokenError("Invalid approval token")
        signature = _decode(signature_part)
        expected = hmac.digest(self._key, DOMAIN + encoded.encode("ascii"), "sha256")
        if not hmac.compare_digest(signature, expected):
            raise ApprovalTokenError("Approval signature is invalid")
        try:
            raw = _decode(encoded)
            values = json.loads(raw)
            values["role"] = Role(values["role"])
            claims = ApprovalClaims(**values)
        except (KeyError, TypeError, ValueError) as error:
            raise ApprovalTokenError("Invalid approval claims") from error
        if not hmac.compare_digest(raw, _json(claims)):
            raise ApprovalTokenError("Approval claims are not canonical")
        if not now < claims.exp <= now + TTL_SECONDS:
            raise ApprovalTokenError("Approval expired or falls outside the validity window")
        if claims.case_id != resolution.case_id:
            raise ApprovalTokenError("Approval belongs to a different case")
        verify_human_review(resolution, actor_id=claims.approver_id, role=claims.role,
                            reviewed_hash=claims.payload_hash, latest=latest)
        return claims
