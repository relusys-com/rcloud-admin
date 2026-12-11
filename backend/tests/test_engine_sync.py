# Copyright (c) 2026 ReLU Technologies Private Limited. All rights reserved.
"""Hand-off of an approved tenant to the local rcloud-engine. The engine is replaced by httpx.MockTransport."""
import json

import httpx
import pytest
from fastapi.testclient import TestClient

from app import engine_sync
from app.config import Settings
from app.main import create_app
from app.repository import JsonFileTenantRepository
from tests.creds import ACTION_SECRET, ADMIN_PASSWORD, SESSION_SECRET

SLUG = "acme"
SUB = {"organization": {"company_name": "Acme", "official_domain": "acme.com", "data_residency": "IN_AP_SOUTH_1"},
       "contact": {"name": "Jo Doe", "work_email": "jo@acme.com", "role": "CTO", "phone": "9999911111"}}
PROFILE = {"plan": "growth", "sso_provider": "OIDC"}


class FakeEngine:
    def __init__(self, status=201, created=True):
        self.calls, self.status, self.created = [], status, created

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.calls.append((request.url.path, dict(request.headers), json.loads(request.content)))
        if self.status != 201:
            return httpx.Response(self.status, json={"detail": "x"})
        return httpx.Response(201, json={"created": self.created})


@pytest.fixture
def make(tmp_path, monkeypatch):
    def _make(engine: FakeEngine, **over):
        real = httpx.Client
        monkeypatch.setattr(engine_sync.httpx, "Client", lambda **kw: real(transport=httpx.MockTransport(engine.handler), **kw))
        s = Settings(data_dir=str(tmp_path), action_token_secret=ACTION_SECRET, admin_password=ADMIN_PASSWORD, session_secret=SESSION_SECRET, engine_url="http://engine.test",
                     engine_service_secret="svc-secret", **over)
        s.validate()
        repo = JsonFileTenantRepository(str(tmp_path))
        c = TestClient(create_app(s, repo))
        tok = c.post("/api/admin/login", json={"username": "admin", "password": ADMIN_PASSWORD}).json()["token"]
        c.headers["authorization"] = f"Bearer {tok}"
        return c, repo
    return _make


def approve(c):
    ref = c.post("/api/tenants/onboard", json=SUB).json()["request_ref"]
    assert c.put(f"/api/admin/requests/{ref}/profile", json={"profile": PROFILE}).status_code == 200
    return ref, c.post(f"/api/admin/requests/{ref}/decision", json={"action": "APPROVE", "tenant_id": SLUG})


def test_approval_creates_tenant_in_engine_with_no_password(make):
    eng = FakeEngine()
    c, _ = make(eng)
    tid, r = approve(c)
    assert r.status_code == 200 and r.json()["status"] == "APPROVED"
    e = r.json()["engine"]
    assert (e["state"], e["created"], e["admin_email"]) == ("synced", True, "jo@acme.com")
    assert "one_time_password" not in e and "password" not in json.dumps(r.json()).lower()
    path, headers, body = eng.calls[0]
    assert path == "/internal/local-tenants" and headers["x-service-secret"] == "svc-secret"
    assert body["tenant_id"] == SLUG and "REQ-" not in json.dumps(body) and body["admin_email"] == "jo@acme.com" and body["plan"] == "growth" and body["sso"] == "OIDC"
    assert "deploy.apps" in body["permissions"] and "reset_password" not in body and "password" not in json.dumps(body).lower()
    again = c.get(f"/api/admin/requests/{tid}").json()
    assert "password" not in json.dumps(again).lower()      # (engine_sync is None here: only the Postgres store records it)


def test_reject_does_not_call_engine(make):
    eng = FakeEngine()
    c, _ = make(eng)
    tid = c.post("/api/tenants/onboard", json=SUB).json()["request_ref"]
    r = c.post(f"/api/admin/requests/{tid}/decision", json={"action": "REJECT"})
    assert r.status_code == 200 and "engine" not in r.json() and eng.calls == []


@pytest.mark.parametrize("status,needle", [(401, "service secret"), (404, "switched off"), (409, "another tenant"), (503, "not configured"), (500, "500")])
def test_engine_errors_never_roll_back_the_approval(make, status, needle):
    c, repo = make(FakeEngine(status=status))
    tid, r = approve(c)
    assert r.status_code == 200 and r.json()["status"] == "APPROVED"
    e = r.json()["engine"]
    assert e["state"] == "failed" and needle in e["detail"]
    assert repo.get_by_ref(tid).status.value == "APPROVED"


def test_unreachable_engine_is_reported_not_raised(make, monkeypatch):
    def boom(request):
        raise httpx.ConnectError("down")
    eng = FakeEngine()
    eng.handler = boom
    c, _ = make(eng)
    _, r = approve(c)
    assert r.status_code == 200 and r.json()["engine"]["state"] == "failed" and "unreachable" in r.json()["engine"]["detail"]


def test_disabled_when_engine_not_configured(tmp_path):
    s = Settings(data_dir=str(tmp_path), action_token_secret=ACTION_SECRET, admin_password=ADMIN_PASSWORD, session_secret=SESSION_SECRET)
    s.validate()
    c = TestClient(create_app(s, JsonFileTenantRepository(str(tmp_path))))
    c.headers["authorization"] = "Bearer " + c.post("/api/admin/login", json={"username": "admin", "password": ADMIN_PASSWORD}).json()["token"]
    _, r = approve(c)
    assert r.status_code == 200 and r.json()["engine"]["state"] == "disabled"


def test_resend_to_engine(make):
    eng = FakeEngine(created=False)
    c, _ = make(eng)
    tid, _ = approve(c)
    r = c.post(f"/api/admin/requests/{tid}/engine")
    assert r.status_code == 200 and r.json()["engine"]["state"] == "synced" and len(eng.calls) == 2
    pending = c.post("/api/tenants/onboard", json={**SUB, "contact": {**SUB["contact"], "work_email": "x@acme.com"}}).json()["request_ref"]
    assert c.post(f"/api/admin/requests/{pending}/engine").status_code == 409   # not approved yet
    assert c.post("/api/admin/requests/nope/engine").status_code == 404


def test_engine_routes_need_admin_session(make):
    c, _ = make(FakeEngine())
    tid, _ = approve(c)
    c.headers.pop("authorization")
    assert c.post(f"/api/admin/requests/{tid}/engine").status_code == 401


def test_the_role_given_on_the_form_is_sent_to_the_engine_as_the_admin_role(make):
    eng = FakeEngine()
    c, _ = make(eng)
    approve(c)
    body = eng.calls[0][2]
    assert body["admin_role"] == "CTO" and body["admin_name"] == "Jo Doe"
    assert set(body) >= {"tenant_id", "name", "plan", "sso", "admin_email", "admin_name", "admin_role", "permissions"}


def test_the_role_is_display_text_only_it_never_becomes_a_permission_or_a_secret(make):
    eng = FakeEngine()
    c, _ = make(eng)
    approve(c)
    body = eng.calls[0][2]
    assert "CTO" not in body["permissions"] and "CTO" not in json.dumps({k: v for k, v in body.items() if k != "admin_role"})
