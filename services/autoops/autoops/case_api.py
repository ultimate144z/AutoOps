"""Authenticated case API and server-rendered review interface."""

from __future__ import annotations

import asyncio
import hmac
import json
import logging
import threading
from contextlib import asynccontextmanager
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from jinja2 import Environment, FileSystemLoader
from psycopg import Error as DatabaseError
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from .approval_store import ApprovalConflict
from .case_auth import SESSION_SECONDS, LoginThrottled, Principal, SessionAuth
from .case_graph import ProposalInput, SnapshotChanged
from .cases import CaseChanged, CaseMissing, CaseService
from .erp_client import ErpProtocolError
from .matcher import ExceptionType
from .review_policy import APPROVER_ROLES, COMPUTED_ACTIONS, WRITE_ACTIONS, Action, ReviewPolicyError, Role


VIEWS = Path(__file__).with_name("views")
COOKIE = "autoops_review"
LIMIT = 16_384
LOGGER = logging.getLogger(__name__)


class LoginInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    user: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=128)


class IntakeInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    invoice_id: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
    as_of: date


class DecisionInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reviewed_hash: str = Field(pattern=r"^[a-f0-9]{64}$")


class EditInput(DecisionInput):
    proposal: ProposalInput


class BrowserSafety:
    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)

        async def secured(message):
            if message["type"] == "http.response.start":
                message["headers"] = [*message.get("headers", []),
                                      # Preserve Origin on same-origin browser form submissions.
                                      (b"x-content-type-options", b"nosniff"), (b"referrer-policy", b"same-origin"),
                                      (b"cache-control", b"no-store"), (b"x-frame-options", b"DENY"),
                                      (b"content-security-policy", b"default-src 'self'; object-src 'none'; "
                                       b"base-uri 'none'; form-action 'self'; frame-ancestors 'none'")]
            await send(message)

        if scope["method"] not in {"POST", "PUT", "PATCH"}:
            return await self.app(scope, receive, secured)
        buffer = bytearray()
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            chunk = message.get("body", b"")
            if len(buffer) + len(chunk) > LIMIT:
                return await PlainTextResponse("Request too large", status_code=413)(scope, receive, secured)
            buffer.extend(chunk)
            if not message.get("more_body"):
                break
        delivered = False

        async def replay():
            nonlocal delivered
            if delivered:
                return await receive()
            delivered = True
            return {"type": "http.request", "body": bytes(buffer), "more_body": False}

        return await self.app(scope, replay, secured)


LABELS = {"received_after_due_date_terms_pending": "Received after the due date",
          "discount_window_open_terms_pending": "Early-payment discount may apply"}


def _label(value: str, *, title: bool = False) -> str:
    """Turn a code such as AP_MANAGER into readable words."""
    if value in LABELS:
        return LABELS[value]
    words = [word.upper() if word.lower() in {"ap", "erp", "po"} else word.lower() for word in value.split("_")]
    return " ".join(word if word.isupper() else word.capitalize() if title or index == 0 else word
                    for index, word in enumerate(words))


def _utc(value: datetime) -> datetime:
    """Convert a database time, which arrives in the server's own time zone."""
    return value.astimezone(timezone.utc)


def _percent(value: str) -> str:
    return f"{Decimal(value).normalize():f}%"


def review_templates() -> Environment:
    environment = Environment(loader=FileSystemLoader(VIEWS), autoescape=True)
    environment.filters.update(label=_label, percent=_percent, utc=_utc)
    return environment


def create_app(service: CaseService, auth: SessionAuth, origin: str, *, recovery: bool = True) -> FastAPI:
    target = urlsplit(origin)
    if (target.scheme not in {"https", "http"} or not target.hostname or target.username or target.password
            or target.path or target.query or target.fragment
            or (target.scheme == "http" and target.hostname not in {"127.0.0.1", "localhost", "::1"})):
        raise ValueError("Configure one public HTTPS origin or a loopback HTTP origin")

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        await asyncio.to_thread(service.setup_checkpoints)
        stop = threading.Event()

        def sweep():
            while not stop.is_set():
                try:
                    service.recover()
                except (DatabaseError, ErpProtocolError):
                    LOGGER.warning("Case recovery will retry after an unavailable dependency")
                except Exception:
                    LOGGER.error("Case recovery encountered an unexpected workflow failure")
                stop.wait(1.0)

        thread = threading.Thread(target=sweep, name="autoops-recovery", daemon=True)
        if recovery:
            thread.start()
        try:
            yield
        finally:
            stop.set()
            if recovery:
                await asyncio.to_thread(thread.join, 5)

    app = FastAPI(title="AutoOps Case API", version="1.0.0", lifespan=lifespan, docs_url=None, redoc_url=None)
    app.add_middleware(BrowserSafety)
    app.mount("/assets", StaticFiles(directory=VIEWS / "assets"), name="assets")
    templates = Jinja2Templates(env=review_templates())

    def bearer(request: Request) -> Principal:
        scheme, _, token = request.headers.get("authorization", "").partition(" ")
        try:
            if scheme.lower() != "bearer":
                raise PermissionError
            return auth.verify(token)
        except PermissionError:
            raise HTTPException(401, "A valid bearer session is required", headers={"WWW-Authenticate": "Bearer"}) from None

    def browser(request: Request) -> Principal | None:
        try:
            return auth.verify(request.cookies.get(COOKIE, ""))
        except PermissionError:
            return None

    def authorize_write(user: Principal) -> None:
        if user.role not in APPROVER_ROLES:
            raise HTTPException(403, "An approver account is required")

    async def form(request: Request, user: Principal | None = None):
        if request.headers.get("origin") != origin:
            raise HTTPException(403, "Request origin is not allowed")
        if request.headers.get("content-type", "").split(";", 1)[0] != "application/x-www-form-urlencoded":
            raise HTTPException(415, "URL-encoded form data required")
        data = await request.form()
        if user is not None:
            csrf = data.get("csrf", "")
            if not isinstance(csrf, str) or not csrf.isascii() or not hmac.compare_digest(csrf, user.csrf):
                raise HTTPException(403, "The review form expired")
        return data

    def errors(request: Request, status: int, message: str, **extra):
        if request.url.path.startswith("/ui") or request.url.path == "/login":
            return templates.TemplateResponse(request, "error.html", {"message": message, **extra}, status_code=status)
        return JSONResponse({"detail": message, **extra}, status_code=status)

    @app.exception_handler(CaseMissing)
    async def missing(request, error):
        return errors(request, 404, "Case not found")

    @app.exception_handler(CaseChanged)
    async def changed(request, error):
        return errors(request, 409, str(error), successor_case_id=error.new_case_id)

    @app.exception_handler(ApprovalConflict)
    @app.exception_handler(SnapshotChanged)
    async def conflict(request, error):
        return errors(request, 409, str(error))

    @app.exception_handler(ReviewPolicyError)
    async def review_invalid(request, error):
        return errors(request, 422, str(error))

    @app.exception_handler(PermissionError)
    async def permission(request, error):
        return errors(request, 403, "This account cannot perform the requested action")

    @app.exception_handler(RequestValidationError)
    async def invalid_request(request, error):
        return errors(request, 422, "Request fields could not be validated")

    @app.exception_handler(ErpProtocolError)
    @app.exception_handler(DatabaseError)
    async def unavailable(request, error):
        return errors(request, 503, "A workflow dependency is unavailable")

    def login(request: Request, parsed: LoginInput):
        peer = request.client.host if request.client else "local"
        try:
            return auth.login(parsed.user, parsed.password, peer)
        except PermissionError:
            raise HTTPException(401, "Credentials could not be verified") from None
        except LoginThrottled:
            raise HTTPException(429, "Try signing in again in one minute", headers={"Retry-After": "60"}) from None

    @app.get("/healthz")
    def health():
        return {"status": "healthy"}

    @app.get("/readyz")
    def ready():
        with service.connect() as db:
            db.execute("SELECT 1 FROM autoops.case_work LIMIT 1")
        return {"status": "ready"}

    @app.post("/auth/login")
    def login_api(request: Request, payload: LoginInput):
        token, _ = login(request, payload)
        return {"access_token": token, "token_type": "bearer", "expires_in": SESSION_SECONDS}

    @app.get("/cases")
    def cases_api(user: Principal = Depends(bearer)):
        return service.list()

    @app.post("/cases", status_code=202)
    def submit_api(payload: IntakeInput, user: Principal = Depends(bearer)):
        authorize_write(user)
        return {"case_id": service.submit(payload.invoice_id, payload.as_of, user.user_id)}

    @app.get("/cases/{case_id}")
    def get_api(case_id: str, user: Principal = Depends(bearer)):
        return service.get(case_id)

    @app.post("/cases/{case_id}/approve", status_code=202)
    def approve_api(case_id: str, payload: DecisionInput, user: Principal = Depends(bearer)):
        service.decide(case_id, payload.reviewed_hash, actor=user.user_id, role=user.role, approve=True)
        return {"status": "EXECUTING"}

    @app.post("/cases/{case_id}/reject")
    def reject_api(case_id: str, payload: DecisionInput, user: Principal = Depends(bearer)):
        service.decide(case_id, payload.reviewed_hash, actor=user.user_id, role=user.role, approve=False)
        return {"status": "NEEDS_REVIEW"}

    @app.post("/cases/{case_id}/edit")
    def edit_api(case_id: str, payload: EditInput, user: Principal = Depends(bearer)):
        service.edit(case_id, payload.reviewed_hash, payload.proposal, actor=user.user_id, role=user.role)
        return service.get(case_id)

    @app.get("/cases/{case_id}/events")
    async def stream_api(case_id: str, request: Request, after: int = 0, user: Principal = Depends(bearer)):
        await asyncio.to_thread(service.get, case_id)

        async def events():
            position = max(after, 0)
            for _ in range(20):
                if await request.is_disconnected():
                    return
                rows = await asyncio.to_thread(service.events, case_id, position)
                for position, kind, occurred_at in rows:
                    data = json.dumps({"status": kind, "at": occurred_at.isoformat()})
                    yield f"id: {position}\ndata: {data}\n\n"
                if not rows:
                    yield ": keepalive\n\n"
                await asyncio.sleep(1)

        return StreamingResponse(events(), media_type="text/event-stream", headers={"X-Accel-Buffering": "no"})

    @app.get("/metrics", response_class=PlainTextResponse)
    def metrics(user: Principal = Depends(bearer)):
        if user.role not in {Role.AUDITOR, Role.CONTROLLER}:
            raise HTTPException(403, "A monitoring account is required")
        with service.connect() as db:
            counts = db.execute("""SELECT coalesce(r.status,c.status),count(*) FROM autoops.case_work AS c
                                  LEFT JOIN autoops.review_case AS r USING (case_id) GROUP BY 1 ORDER BY 1""").fetchall()
            row = db.execute("SELECT count(*) FROM autoops.outbox WHERE status IN ('PENDING','DELIVERING')").fetchone()
            depth = row[0] if row else 0
        cases = "".join(f'autoops_cases{{status="{key}"}} {count}\n' for key, count in counts)
        return f"# TYPE autoops_cases gauge\n{cases}autoops_outbox_pending {depth}\n"

    @app.get("/", response_class=HTMLResponse)
    def home(request: Request):
        user = browser(request)
        if user is None:
            return RedirectResponse("/login", status_code=303)
        return templates.TemplateResponse(request, "queue.html", {"cases": service.list(), "user": user,
                                                                 "business_date": service.business_date(),
                                                                 "can_write": user.role in APPROVER_ROLES})

    @app.get("/login", response_class=HTMLResponse)
    def login_page(request: Request):
        if browser(request) is not None:
            return RedirectResponse("/", status_code=303)
        return templates.TemplateResponse(request, "login.html", {})

    @app.post("/login")
    async def browser_login(request: Request):
        data = await form(request)
        try:
            parsed = LoginInput.model_validate(dict(data))
        except ValidationError:
            return errors(request, 422, "Enter an account ID and password")
        token, _ = await asyncio.to_thread(login, request, parsed)
        response = RedirectResponse("/", status_code=303)
        response.set_cookie(COOKIE, token, max_age=SESSION_SECONDS, httponly=True, secure=target.scheme == "https",
                            samesite="strict", path="/")
        return response

    @app.post("/ui/logout")
    async def logout(request: Request):
        if (user := browser(request)) is not None:
            await form(request, user)
        response = RedirectResponse("/login", status_code=303)
        response.delete_cookie(COOKIE, path="/")
        return response

    @app.post("/ui/cases")
    async def browser_submit(request: Request):
        if (user := browser(request)) is None:
            return RedirectResponse("/login", status_code=303)
        authorize_write(user)
        data = await form(request, user)
        try:
            payload = IntakeInput.model_validate({"invoice_id": data.get("invoice_id"), "as_of": data.get("as_of")})
        except ValidationError:
            return errors(request, 422, "Enter a valid invoice ID and assessment date")
        case_id = await asyncio.to_thread(service.submit, payload.invoice_id, payload.as_of, user.user_id)
        return RedirectResponse(f"/ui/cases/{case_id}", status_code=303)

    @app.get("/ui/cases/{case_id}", response_class=HTMLResponse)
    def detail(case_id: str, request: Request):
        if (user := browser(request)) is None:
            return RedirectResponse("/login", status_code=303)
        case = service.get(case_id)
        record = case["record"] or {}
        reviewing = case["current_status"] == "AWAITING_APPROVAL"
        kinds = record.get("summary", {}).get("exception_types", [])
        allowed = set(WRITE_ACTIONS).intersection(*(service.inputs.policy.allowed[ExceptionType(kind)] for kind in kinds))
        original = record.get("proposal", {}).get("action")
        edit_actions = sorted(action for action in allowed if action not in COMPUTED_ACTIONS or action == original)
        if not kinds:
            edit_actions = [Action.HOLD, Action.RELEASE]
        context = {"case": case, "record": record, "user": user, "events": service.events(case_id),
                   "can_edit": reviewing and user.role in APPROVER_ROLES,
                   "can_decide": reviewing and user.role in record.get("eligible_roles", [])
                   and user.user_id not in (case["editor_ids"] or []),
                   "edit_actions": edit_actions}
        return templates.TemplateResponse(request, "case.html", context)

    @app.post("/ui/cases/{case_id}/{decision}")
    async def browser_decision(case_id: str, decision: str, request: Request):
        if (user := browser(request)) is None:
            return RedirectResponse("/login", status_code=303)
        authorize_write(user)
        data = await form(request, user)
        try:
            payload = DecisionInput.model_validate({"reviewed_hash": data.get("reviewed_hash")})
            if decision == "edit":
                action = data.get("action")
                proposal = ProposalInput.model_validate({"action": action, "rationale": data.get("rationale"),
                                                         "clause_ids": data.getlist("clause_ids"),
                                                         "amount_ref": data.get("amount_ref") if action in COMPUTED_ACTIONS else None})
        except ValidationError:
            return errors(request, 422, "The review form could not be validated")
        if decision == "edit":
            await asyncio.to_thread(service.edit, case_id, payload.reviewed_hash, proposal, actor=user.user_id, role=user.role)
        elif decision in {"approve", "reject"}:
            await asyncio.to_thread(service.decide, case_id, payload.reviewed_hash, actor=user.user_id, role=user.role,
                                    approve=decision == "approve")
        else:
            raise HTTPException(404, "Review action not found")
        return RedirectResponse(f"/ui/cases/{case_id}", status_code=303)

    return app
