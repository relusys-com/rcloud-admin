# Copyright (c) 2026 ReLU Technologies Private Limited. All rights reserved.
import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.repository import JsonFileTenantRepository
from tests.creds import ACTION_SECRET, ADMIN_PASSWORD, SESSION_SECRET

SUB = {"organization": {"company_name": "Acme", "official_domain": "acme.com", "data_residency": "IN_AP_SOUTH_1"},
       "contact": {"name": "Jo Doe", "work_email": "jo@acme.com", "role": "CTO", "phone": "9999911111"}}
PROFILE = {"plan": "growth", "sso_provider": "OIDC"}
SLUG = "acme"


@pytest.fixture
def ctx(tmp_path):
    s = Settings(data_dir=str(tmp_path), action_token_secret=ACTION_SECRET, admin_password=ADMIN_PASSWORD, session_secret=SESSION_SECRET, rate_limit_per_minute=100)
    s.validate()
    app = create_app(s, JsonFileTenantRepository(str(tmp_path)))
    c = TestClient(app)
    tok = c.post("/api/admin/login", json={"username": "admin", "password": ADMIN_PASSWORD}).json()["token"]
    c.headers["authorization"] = f"Bearer {tok}"
    return c, s


def _tokens(c, tid):
    # re-sign with the same secret to simulate the two emailed links
    from app.domain import Action
    from app.tokens import TokenService
    ts = TokenService(ACTION_SECRET, 168)
    return ts.sign(tid, Action.APPROVE), ts.sign(tid, Action.REJECT)


def test_submit_and_profile_fields_rejected(ctx):
    c, _ = ctx
    assert c.post("/api/tenants/onboard", json=SUB).status_code == 201
    bad = {**SUB, "provisioning_profile": PROFILE}
    assert c.post("/api/tenants/onboard", json=bad).status_code == 422


def test_approve_needs_profile_then_single_use(ctx):
    c, _ = ctx
    tid = c.post("/api/tenants/onboard", json=SUB).json()["request_ref"]
    ap, rj = _tokens(c, tid)
    assert c.get("/api/tenants/decision", params={"token": ap}).status_code == 200
    assert c.post("/api/tenants/decision", json={"token": ap, "action": "APPROVE", "tenant_id": SLUG}).status_code == 422
    r = c.post("/api/tenants/decision", json={"token": ap, "action": "APPROVE", "profile": PROFILE, "tenant_id": SLUG})
    assert r.status_code == 200 and r.json()["status"] == "APPROVED"
    assert c.post("/api/tenants/decision", json={"token": ap, "action": "APPROVE", "profile": PROFILE, "tenant_id": SLUG}).status_code == 409
    assert c.post("/api/tenants/decision", json={"token": rj, "action": "REJECT"}).status_code == 409


def test_tampered_and_expired_tokens(ctx):
    c, _ = ctx
    tid = c.post("/api/tenants/onboard", json=SUB).json()["request_ref"]
    ap, _ = _tokens(c, tid)
    assert c.get("/api/tenants/decision", params={"token": ap[:-3] + "abc"}).status_code == 400
    from app.domain import Action
    from app.tokens import TokenService
    assert c.get("/api/tenants/decision", params={"token": TokenService(ACTION_SECRET, -1).sign(tid, Action.APPROVE)}).status_code == 400


def test_reject_without_profile_and_admin_list(ctx):
    c, _ = ctx
    tid = c.post("/api/tenants/onboard", json=SUB).json()["request_ref"]
    assert len(c.get("/api/admin/requests").json()) == 1
    r = c.post(f"/api/admin/requests/{tid}/decision", json={"action": "REJECT", "note": "no"})
    assert r.status_code == 200 and r.json()["status"] == "REJECTED"
    assert c.put(f"/api/admin/requests/{tid}/profile", json={"profile": PROFILE}).status_code == 409


def test_honeypot_and_rate_limit(tmp_path):
    s = Settings(data_dir=str(tmp_path), action_token_secret=ACTION_SECRET, admin_password=ADMIN_PASSWORD, session_secret=SESSION_SECRET, rate_limit_per_minute=2)
    s.validate()
    c = TestClient(create_app(s, JsonFileTenantRepository(str(tmp_path))))
    c.headers["authorization"] = "Bearer " + c.post("/api/admin/login", json={"username": "admin", "password": ADMIN_PASSWORD}).json()["token"]
    c.post("/api/tenants/onboard", json={**SUB, "website": "spam"})
    assert c.get("/api/admin/requests").json() == []
    c.post("/api/tenants/onboard", json=SUB)
    assert c.post("/api/tenants/onboard", json=SUB).status_code == 429


def test_login_and_protection(tmp_path):
    s = Settings(data_dir=str(tmp_path), action_token_secret=ACTION_SECRET, admin_password=ADMIN_PASSWORD, session_secret=SESSION_SECRET)
    s.validate()
    c = TestClient(create_app(s, JsonFileTenantRepository(str(tmp_path))))
    assert c.get("/api/admin/requests").status_code == 401
    assert c.post("/api/admin/login", json={"username": "admin", "password": "nope"}).status_code == 401
    assert c.get("/api/admin/requests", headers={"authorization": "Bearer junk"}).status_code == 401
    # an emailed action token must not work as an admin session
    from app.domain import Action
    from app.tokens import TokenService
    at = TokenService(ACTION_SECRET, 1).sign("t", Action.APPROVE)
    assert c.get("/api/admin/requests", headers={"authorization": f"Bearer {at}"}).status_code == 401
    tok = c.post("/api/admin/login", json={"username": "admin", "password": ADMIN_PASSWORD}).json()["token"]
    assert c.get("/api/admin/requests", headers={"authorization": f"Bearer {tok}"}).status_code == 200
    # decision POST needs a session too
    assert c.post("/api/tenants/decision", json={"token": at, "action": "APPROVE"}).status_code == 401


def test_feature_flags(ctx):
    c, _ = ctx
    feats = {f["key"]: f["enabled"] for f in c.get("/api/admin/features").json()}
    assert set(feats) == {"deploy", "apps", "functions", "webhooks", "databases", "chat", "mail", "dns", "docs"} and all(feats.values())
    r = c.put("/api/admin/features/chat", json={"enabled": False})
    assert r.status_code == 200 and {f["key"]: f["enabled"] for f in r.json()}["chat"] is False
    assert {f["key"]: f["enabled"] for f in c.get("/api/admin/features").json()}["chat"] is False
    assert c.put("/api/admin/features/nope", json={"enabled": True}).status_code == 404
    c.headers.pop("authorization")
    assert c.get("/api/admin/features").status_code == 401


HUB_SECRET = "hub-features-secret-0123456789abcdef"


def _hub_ctx(tmp_path, secret=HUB_SECRET):
    s = Settings(data_dir=str(tmp_path), action_token_secret=ACTION_SECRET, admin_password=ADMIN_PASSWORD, session_secret=SESSION_SECRET,
                 rate_limit_per_minute=100, hub_features_secret=secret)
    s.validate()
    c = TestClient(create_app(s, JsonFileTenantRepository(str(tmp_path))))
    tok = c.post("/api/admin/login", json={"username": "admin", "password": ADMIN_PASSWORD}).json()["token"]
    return c, {"authorization": f"Bearer {tok}"}


def test_the_hub_reads_the_switches_with_the_shared_secret_and_sees_a_change_at_once(tmp_path):
    c, admin = _hub_ctx(tmp_path)
    got = c.get("/api/internal/hub-features", headers={"x-features-secret": HUB_SECRET})
    assert got.status_code == 200 and got.headers["cache-control"] == "no-store" and all(got.json().values()) and "chat" in got.json()
    assert c.put("/api/admin/features/mail", json={"enabled": False}, headers=admin).status_code == 200
    assert c.get("/api/internal/hub-features", headers={"x-features-secret": HUB_SECRET}).json()["mail"] is False


def test_the_hub_route_refuses_a_wrong_or_missing_secret_and_an_admin_token(tmp_path):
    c, admin = _hub_ctx(tmp_path)
    assert c.get("/api/internal/hub-features").status_code == 403
    assert c.get("/api/internal/hub-features", headers={"x-features-secret": "wrong"}).status_code == 403
    assert c.get("/api/internal/hub-features", headers=admin).status_code == 403          # an operator's token is not the hub's secret


def test_without_a_secret_the_hub_route_does_not_exist(ctx):
    c, _ = ctx
    assert c.get("/api/internal/hub-features", headers={"x-features-secret": ""}).status_code == 404
    assert c.get("/api/internal/hub-features", headers={"x-features-secret": "anything"}).status_code == 404


def test_the_hub_route_carries_only_switches(tmp_path):
    c, _ = _hub_ctx(tmp_path)
    body = c.get("/api/internal/hub-features", headers={"x-features-secret": HUB_SECRET}).json()
    assert all(isinstance(v, bool) for v in body.values()) and HUB_SECRET not in str(body)


def test_a_short_hub_secret_is_refused_at_start(tmp_path):
    from app.config import _check_console_url
    s = Settings(data_dir=str(tmp_path), action_token_secret=ACTION_SECRET, admin_password=ADMIN_PASSWORD, session_secret=SESSION_SECRET, hub_features_secret="short")
    assert any("HUB_FEATURES_SECRET" in p for p in _check_console_url(s))


def test_profile_is_plan_and_sso_only(ctx):
    c, _ = ctx
    tid = c.post("/api/tenants/onboard", json=SUB).json()["request_ref"]
    # old fields are rejected, and so are incomplete or invalid profiles
    old = {"plan": "growth", "sso_provider": "OIDC", "encryption": "BYOK"}
    assert c.put(f"/api/admin/requests/{tid}/profile", json={"profile": old}).status_code == 422
    assert c.put(f"/api/admin/requests/{tid}/profile", json={"profile": {"plan": "growth"}}).status_code == 422
    assert c.put(f"/api/admin/requests/{tid}/profile", json={"profile": {"plan": "growth", "sso_provider": "OKTA"}}).status_code == 422
    assert c.put(f"/api/admin/requests/{tid}/profile", json={"profile": {"plan": "platinum", "sso_provider": "OIDC"}}).status_code == 422
    # approving with no profile saved is refused
    assert c.post(f"/api/admin/requests/{tid}/decision", json={"action": "APPROVE"}).status_code == 422
    assert c.put(f"/api/admin/requests/{tid}/profile", json={"profile": PROFILE}).status_code == 200
    assert c.post(f"/api/admin/requests/{tid}/decision", json={"action": "APPROVE", "tenant_id": SLUG}).json()["status"] == "APPROVED"


def test_legacy_nested_profile_is_migrated_on_read(tmp_path):
    import json
    from app.domain import utcnow
    now = utcnow().isoformat()
    legacy = {"tenant_id": "relu-ten-legacy", "status": "APPROVED", "created_at": now, "updated_at": now,
              "organization": SUB["organization"], "contact": SUB["contact"],
              "provisioning_profile": {"workload": {"plan": "growth", "deployment_type": "BOTH", "isolation_tier": "DEDICATED_VPC"},
                                       "security": {"sso_provider": "LDAP", "encryption": "BYOK", "compute_gpu_estimate": "1000"},
                                       "set_by": "ops", "set_at": now}}
    no_plan = {**legacy, "tenant_id": "relu-ten-noplan", "created_at": "2026-12-09T00:00:00+00:00", "provisioning_profile": {
        "workload": {"deployment_type": "BOTH", "isolation_tier": "DEDICATED_VPC"},
        "security": {"sso_provider": "OKTA", "encryption": "BYOK", "compute_gpu_estimate": "1000"}}}
    (tmp_path / "tenants.json").write_text(json.dumps({"tenants": {"relu-ten-legacy": legacy, "relu-ten-noplan": no_plan}, "used_jti": []}))
    repo = JsonFileTenantRepository(str(tmp_path))
    rows = {t.tenant_id: t for t in repo.list()}
    assert set(rows) == {"relu-ten-legacy", "relu-ten-noplan"}            # a legacy id is kept as the tenant id: it is already a valid slug
    assert sorted(t.request_ref for t in rows.values()) == ["REQ-0001", "REQ-0002"]
    p = rows["relu-ten-legacy"].provisioning_profile
    assert (p.plan.value, p.sso_provider.value, p.set_by) == ("growth", "LDAP", "ops")
    assert rows["relu-ten-noplan"].provisioning_profile is None


def test_phone_and_email_validation(ctx):
    c, _ = ctx
    def attempt(phone=None, email=None):
        sub = {**SUB, "contact": {**SUB["contact"], **({"phone": phone} if phone is not None else {}), **({"work_email": email} if email is not None else {})}}
        return c.post("/api/tenants/onboard", json=sub).status_code
    for bad in ["123456789", "12345678901", "+919999911111", "99999 11111", "99999-1111", "abcdefghij"]:
        assert attempt(phone=bad) == 422, bad
    for bad in ["a@b", "a@b.c", "a@b.c1", "no-at-sign.com", "a b@x.com", "a@@x.com", ""]:
        assert attempt(email=bad) == 422, bad
    assert attempt(phone="9876543210", email="Jo.Doe+x@Acme.co.in") == 201
    assert c.get("/api/admin/requests").json()[0]["contact"]["work_email"] == "jo.doe+x@acme.co.in"
