# Copyright (c) 2026 ReLU Technologies Private Limited. All rights reserved.
"""FastAPI app for the tenant onboarding portal (backend)."""
import json
import logging
import secrets
from typing import Optional

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from .captcha import CaptchaVerifier
from .embed import EmbedGuard
from .auth import check_credentials, issue_session, make_operator_dependency
from .config import Settings
from .features import CATALOGUE, merge
from .domain import (DecisionRequest, ManualDecisionRequest, ProvisioningProfile, Status,
                     TenantSubmission)
from .ratelimit import RateLimiter
from .trust import TRUST_TEXT, trust_level
from .repository import JsonFileTenantRepository, PostgresTenantRepository, TenantRepository
from .service import ServiceError, TenantService
from .tokens import TokenService

MAX_BODY = 16 * 1024


class ProfileUpdate(BaseModel):
    """Ops' review step: the plan and sign-in method, and optionally the tenant id they have already decided on."""
    profile: ProvisioningProfile
    tenant_id: Optional[str] = None


class FeatureUpdate(BaseModel):
    enabled: bool


class LoginBody(BaseModel):
    username: str
    password: str


def create_app(settings: Optional[Settings] = None, repo: Optional[TenantRepository] = None, key_provider=None, engine=None, captcha_http=None) -> FastAPI:
    logging.basicConfig(level=logging.INFO)
    s = settings or Settings.from_env()
    s.validate()          # idempotent; no way to start with a missing or guessable credential, however the settings were built
    if repo is None:
        repo = PostgresTenantRepository(s.database_url) if s.database_url else JsonFileTenantRepository(s.data_dir)
    svc = TenantService(repo,
                        TokenService(s.action_token_secret, s.action_token_ttl_hours, s.confirm_token_ttl_hours), s, engine)
    limiter = RateLimiter(s.rate_limit_per_minute)
    address_limiter = RateLimiter(s.per_address_per_hour, window=3600)      # per applicant email address, not per caller (task G3)
    captcha = CaptchaVerifier(s, captcha_http)
    login_limiter = RateLimiter(10)
    operator = make_operator_dependency(s, key_provider)

    app = FastAPI(title="Tenant Onboarding Portal API", version="0.1.0")
    app.add_middleware(CORSMiddleware, allow_origins=s.cors_origins, allow_methods=["GET", "POST", "PUT"],
                       allow_headers=["authorization", "content-type"])

    @app.exception_handler(ServiceError)
    async def _svc_err(_: Request, e: ServiceError):
        return JSONResponse({"detail": e.msg}, status_code=e.status)

    @app.get("/api/public/config")
    def public_config():
        """What the public form needs before it submits: whether to show a CAPTCHA and its PUBLIC site key. Holds no secret."""
        return JSONResponse({"captcha": captcha.public()}, headers={"Cache-Control": "no-store"})

    @app.get("/api/health")
    def health():
        return {"status": "ok"}

    # ---- public ----
    @app.post("/api/tenants/onboard", status_code=201)
    async def onboard(request: Request):
        raw = await request.body()
        if len(raw) > MAX_BODY:
            raise HTTPException(413, "request too large")
        ip = request.client.host if request.client else "unknown"
        if not limiter.allow(ip):
            raise HTTPException(429, "too many requests")
        try:
            sub = TenantSubmission.model_validate_json(raw)
        except Exception as e:  # pydantic ValidationError -> 422 with field errors
            from pydantic import ValidationError
            if isinstance(e, ValidationError):
                return JSONResponse({"detail": e.errors(include_url=False, include_context=False,
                                                        include_input=False)}, status_code=422)
            raise HTTPException(400, "invalid JSON")
        if not sub.website and not captcha.check(sub.captcha_token, ip):    # after the cheap checks, before anything is stored or mailed
            raise HTTPException(400, "captcha failed")
        if sub.website:  # honeypot: pretend success, store nothing. A fake reference in the real format, never a stored one.
            return {"request_ref": "REQ-" + "".join(secrets.choice("0123456789") for _ in range(4)), "status": Status.PENDING_REVIEW}
        if not address_limiter.allow(sub.contact.work_email):
            raise HTTPException(429, "too many requests for this address")
        t = svc.submit(sub)
        return {"request_ref": t.request_ref, "status": t.status}

    # ---- confirm the applicant's email (task B6). The link opens a page; the GET only reads, and the POST is what records the confirmation. ----
    confirm_limiter = RateLimiter(20)

    def _confirm_guard(request: Request) -> None:
        ip = request.client.host if request.client else "unknown"
        if not confirm_limiter.allow(ip):
            raise HTTPException(429, "too many requests")

    @app.get("/api/tenants/confirm")
    def confirm_preview(token: str, request: Request):
        _confirm_guard(request)
        return JSONResponse(svc.confirm_preview(token), headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"})

    @app.post("/api/tenants/confirm")
    async def confirm_email(request: Request):
        _confirm_guard(request)
        raw = await request.body()
        if len(raw) > 2048:
            raise HTTPException(413, "request too large")
        try:
            token = json.loads(raw).get("token")
        except (ValueError, AttributeError):
            raise HTTPException(400, "invalid request")
        if not isinstance(token, str) or not token:
            raise HTTPException(400, "invalid request")
        return JSONResponse(svc.confirm_email(token), headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"})

    @app.get("/api/tenants/decision")
    def decision_preview(token: str):
        t, claims = svc.peek_token(token)
        return {"action": claims["action"], "tenant": t, "trust": _trust(t)}

    def _trust(t) -> dict:
        level = trust_level(t.contact.work_email, t.organization.official_domain)
        return {"level": level, "text": TRUST_TEXT[level]}

    def _sync_payload(r) -> dict:
        return {"state": r.state, "detail": r.detail, "admin_email": r.admin_email, "created": r.created}

    def _with_engine(t, sync):
        out = json.loads(t.model_dump_json())
        if sync is not None:
            out["engine"] = _sync_payload(sync)
        return out

    def _bearer(request: Request) -> str:
        """The operator's own sign-in as it came in (already checked by `operator`). It goes on to the engine for this one call and is kept nowhere."""
        h = request.headers.get("authorization", "")
        return h[7:].strip() if h[:7].lower() == "bearer " else ""

    @app.post("/api/tenants/decision")
    def decision(body: DecisionRequest, request: Request, op: str = Depends(operator)):
        return _with_engine(*svc.decide_by_token(body.token, body.action, body.profile, body.note, op, body.tenant_id, body.note_shareable, _bearer(request)))

    @app.get("/api/auth/config")
    def auth_config():
        """What the browser needs to start signing in. Public by design and holds no secret: the realm's address, the client id, and which mode."""
        if s.keycloak_enabled:
            return JSONResponse({"mode": "keycloak", "issuer": s.keycloak_issuer, "client_id": s.keycloak_client_id}, headers={"Cache-Control": "no-store"})
        return JSONResponse({"mode": "builtin"}, headers={"Cache-Control": "no-store"})

    # ---- admin ----
    @app.post("/api/admin/login")
    def login(body: LoginBody, request: Request):
        if s.keycloak_enabled:                      # Keycloak mode: there is no shared password to log in with
            raise HTTPException(404, "not found")
        ip = request.client.host if request.client else "unknown"
        if not login_limiter.allow(ip):
            raise HTTPException(429, "too many attempts")
        if not check_credentials(s, body.username, body.password):
            raise HTTPException(401, "invalid username or password")
        return {"token": issue_session(s, body.username), "username": body.username}

    @app.get("/api/admin/requests")
    def list_requests(status: Optional[Status] = None, _: str = Depends(operator)):
        return svc.repo.list(status)

    @app.get("/api/admin/requests/{request_ref}")
    def get_request(request_ref: str, _: str = Depends(operator)):
        t = svc.get(request_ref)
        out = json.loads(t.model_dump_json())
        out["engine_sync"] = svc.engine_state(request_ref)
        out["trust"] = _trust(t)
        return out

    @app.put("/api/admin/requests/{request_ref}/profile")
    def put_profile(request_ref: str, body: ProfileUpdate, op: str = Depends(operator)):
        return svc.set_profile(request_ref, body.profile, op, body.tenant_id)

    @app.get("/api/admin/tenant-id-check")
    def tenant_id_check(tenant_id: str, request_ref: Optional[str] = None, _: str = Depends(operator)):
        """Live check for the review page: is this slug acceptable? Reads only; the real check runs again at approval."""
        try:
            svc.check_tenant_id(tenant_id, request_ref)
        except ServiceError as e:
            return {"ok": False, "reason": e.msg}
        return {"ok": True, "reason": ""}

    @app.post("/api/admin/requests/{request_ref}/decision")
    def manual_decision(request_ref: str, body: ManualDecisionRequest, request: Request, op: str = Depends(operator)):
        return _with_engine(*svc.decide_manual(request_ref, body.action, None, body.note, op, body.tenant_id, body.note_shareable, _bearer(request)))

    @app.post("/api/admin/requests/{request_ref}/provision")
    def retry_provision(request_ref: str, request: Request, _: str = Depends(operator)):
        t = svc.retry_provisioning(request_ref, _bearer(request))
        return {"status": t.status.value, "provisioning": json.loads(t.provisioning.model_dump_json()) if t.provisioning else None}

    @app.get("/api/admin/requests/{request_ref}/engine-progress")
    def engine_progress(request_ref: str, request: Request, _: str = Depends(operator)):
        return JSONResponse(svc.engine_progress(request_ref, _bearer(request)), headers={"Cache-Control": "no-store"})

    @app.post("/api/admin/requests/{request_ref}/engine")
    def resend_engine(request_ref: str, _: str = Depends(operator)):
        res = svc.resend_to_engine(request_ref)
        return {"engine": _sync_payload(res)}

    def _features_payload() -> list[dict]:
        state = merge(svc.repo.get_feature_flags())
        return [{"key": f.key, "title": f.title, "description": f.description, "icon": f.icon,
                 "enabled": state[f.key]} for f in CATALOGUE]

    @app.get("/api/internal/hub-features")
    def hub_features(x_features_secret: Optional[str] = Header(default=None)):
        """Which hub entries are switched on, for the hub's backend (never a browser). Read-only, no tenant data. Without HUB_FEATURES_SECRET the route does not exist."""
        import hmac
        if not s.hub_features_secret:
            raise HTTPException(404, "not found")
        if not hmac.compare_digest((x_features_secret or "").encode(), s.hub_features_secret.encode()):
            raise HTTPException(403, "invalid secret")
        return JSONResponse(merge(svc.repo.get_feature_flags()), headers={"Cache-Control": "no-store"})

    @app.get("/api/admin/features")
    def list_features(_: str = Depends(operator)):
        return _features_payload()

    @app.put("/api/admin/features/{key}")
    def set_feature(key: str, body: FeatureUpdate, _: str = Depends(operator)):
        if key not in {f.key for f in CATALOGUE}:
            raise HTTPException(404, "unknown feature")
        state = merge(svc.repo.get_feature_flags())
        state[key] = body.enabled
        svc.repo.set_feature_flags(state)
        return _features_payload()

    app.add_middleware(EmbedGuard, embed=s.embed_origins, dev_origins=s.cors_origins)    # last added = outermost: it sees every request first
    return app


def _factory() -> FastAPI:
    return create_app()
