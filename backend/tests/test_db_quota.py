# Copyright (c) 2026 ReLU Technologies Private Limited. All rights reserved.
"""Task B2: a database quota (GB) in the profile, with a default, sent to the engine as db_gb."""
import json

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app import engine_sync
from app.config import Settings
from app.domain import DEFAULT_DB_QUOTA_GB, MAX_DB_QUOTA_GB, ProvisioningProfile
from app.main import create_app
from app.repository import JsonFileTenantRepository
from tests.creds import ACTION_SECRET, ADMIN_PASSWORD, SESSION_SECRET

SUB = {"organization": {"company_name": "Acme", "official_domain": "acme.com", "data_residency": "IN_AP_SOUTH_1"},
       "contact": {"name": "Jo Doe", "work_email": "jo@acme.com", "role": "CTO", "phone": "9999911111"}}
BASE = {"plan": "growth", "sso_provider": "OIDC"}


class Engine:
    def __init__(self):
        self.bodies = []

    def handler(self, req: httpx.Request) -> httpx.Response:
        self.bodies.append(json.loads(req.content))
        return httpx.Response(201, json={"created": True})


@pytest.fixture
def stack(tmp_path, monkeypatch):
    eng = Engine()
    real = httpx.Client
    monkeypatch.setattr(engine_sync.httpx, "Client", lambda **kw: real(transport=httpx.MockTransport(eng.handler), **kw))
    s = Settings(data_dir=str(tmp_path), action_token_secret=ACTION_SECRET, admin_password=ADMIN_PASSWORD, session_secret=SESSION_SECRET, engine_url="http://e.test", engine_service_secret="k", rate_limit_per_minute=1000)
    s.validate()
    repo = JsonFileTenantRepository(str(tmp_path))
    c = TestClient(create_app(s, repo))
    c.headers["authorization"] = "Bearer " + c.post("/api/admin/login", json={"username": "admin", "password": ADMIN_PASSWORD}).json()["token"]
    return c, eng, repo


def submit(c, email="jo@acme.com"):
    return c.post("/api/tenants/onboard", json={**SUB, "contact": {**SUB["contact"], "work_email": email}}).json()["request_ref"]


def approve(c, ref, profile, tenant_id="acme"):
    r = c.put(f"/api/admin/requests/{ref}/profile", json={"profile": profile})
    if r.status_code != 200:
        return r
    return c.post(f"/api/admin/requests/{ref}/decision", json={"action": "APPROVE", "tenant_id": tenant_id})


def test_the_default_is_the_engines_and_the_bound_is_documented():
    assert DEFAULT_DB_QUOTA_GB == 10                                  # rcloud-engine CreateTenantRequest.db_gb defaults to 10
    assert MAX_DB_QUOTA_GB == 1000


@pytest.mark.parametrize("ok", [1, 2, 10, 500, 1000])
def test_valid_quotas(ok):
    assert ProvisioningProfile(**BASE, db_quota_gb=ok).db_quota_gb == ok


@pytest.mark.parametrize("bad", [0, -1, -10, 1001, 10**6, 1.5, 10.0, "10", "ten", "", True, False, [10], {"gb": 10}])
def test_invalid_quotas_are_refused(bad):
    with pytest.raises(ValidationError):
        ProvisioningProfile(**BASE, db_quota_gb=bad)


def test_the_api_refuses_a_bad_quota_and_saves_nothing(stack):
    c, _, _ = stack
    ref = submit(c)
    for bad in (0, -5, 1001, 12.5, "10", True):
        r = c.put(f"/api/admin/requests/{ref}/profile", json={"profile": {**BASE, "db_quota_gb": bad}})
        assert r.status_code == 422, bad
    assert c.get(f"/api/admin/requests/{ref}").json()["provisioning_profile"] is None


def test_a_profile_saved_without_a_quota_gets_the_default(stack):
    c, _, _ = stack
    ref = submit(c)
    r = c.put(f"/api/admin/requests/{ref}/profile", json={"profile": BASE})
    assert r.status_code == 200 and r.json()["provisioning_profile"]["db_quota_gb"] == DEFAULT_DB_QUOTA_GB


def test_the_chosen_quota_is_stored_and_sent_to_the_engine_as_db_gb(stack):
    c, eng, _ = stack
    ref = submit(c)
    r = approve(c, ref, {**BASE, "db_quota_gb": 25})
    assert r.status_code == 200 and r.json()["provisioning_profile"]["db_quota_gb"] == 25
    assert eng.bodies[0]["db_gb"] == 25 and isinstance(eng.bodies[0]["db_gb"], int) and eng.bodies[0]["tenant_id"] == "acme"
    assert c.get(f"/api/admin/requests/{ref}").json()["provisioning_profile"]["db_quota_gb"] == 25


def test_approving_with_the_default_sends_the_default(stack):
    c, eng, _ = stack
    ref = submit(c)
    assert approve(c, ref, BASE).status_code == 200
    assert eng.bodies[0]["db_gb"] == 10


def test_the_quota_can_be_changed_while_pending_and_is_locked_after_approval(stack):
    c, _, _ = stack
    ref = submit(c)
    c.put(f"/api/admin/requests/{ref}/profile", json={"profile": {**BASE, "db_quota_gb": 5}})
    c.put(f"/api/admin/requests/{ref}/profile", json={"profile": {**BASE, "db_quota_gb": 40}})
    assert c.get(f"/api/admin/requests/{ref}").json()["provisioning_profile"]["db_quota_gb"] == 40
    c.post(f"/api/admin/requests/{ref}/decision", json={"action": "APPROVE", "tenant_id": "acme"})
    assert c.put(f"/api/admin/requests/{ref}/profile", json={"profile": {**BASE, "db_quota_gb": 99}}).status_code == 409
    assert c.get(f"/api/admin/requests/{ref}").json()["provisioning_profile"]["db_quota_gb"] == 40


def test_a_request_approved_before_quotas_loads_shows_none_and_sends_no_db_gb(stack):
    c, eng, repo = stack
    ref = submit(c)
    approve(c, ref, {**BASE, "db_quota_gb": 7})
    t = repo.get_by_ref(ref)
    t.provisioning_profile = t.provisioning_profile.model_copy(update={"db_quota_gb": None})     # what a pre-B2 record looks like
    repo.update(t)
    assert c.get(f"/api/admin/requests/{ref}").json()["provisioning_profile"]["db_quota_gb"] is None     # not a made-up 10
    eng.bodies.clear()
    assert c.post(f"/api/admin/requests/{ref}/engine").status_code == 200
    assert "db_gb" not in eng.bodies[0]                                # the engine applies its own default


def test_old_records_on_disk_without_the_field_still_load(tmp_path):
    from app.domain import utcnow
    now = utcnow().isoformat()
    raw = {"request_ref": "REQ-0001", "tenant_id": "acme", "status": "APPROVED", "created_at": now, "updated_at": now,
           "organization": SUB["organization"], "contact": SUB["contact"],
           "provisioning_profile": {"plan": "growth", "sso_provider": "OIDC", "set_by": "admin", "set_at": now}}
    (tmp_path / "tenants.json").write_text(json.dumps({"tenants": {"REQ-0001": raw}, "used_jti": []}))
    assert JsonFileTenantRepository(str(tmp_path)).list()[0].provisioning_profile.db_quota_gb is None


def test_approving_an_old_pending_profile_without_a_quota_applies_the_default(stack):
    c, eng, repo = stack
    ref = submit(c)
    t = repo.get_by_ref(ref)
    from app.domain import ProvisioningProfile as P
    t.provisioning_profile = P(**BASE)                                  # saved earlier, before quotas: db_quota_gb is None
    repo.update(t)
    r = c.post(f"/api/admin/requests/{ref}/decision", json={"action": "APPROVE", "tenant_id": "acme"})
    assert r.status_code == 200 and r.json()["provisioning_profile"]["db_quota_gb"] == 10 and eng.bodies[0]["db_gb"] == 10


def test_the_email_link_decision_takes_the_quota_too(stack):
    c, eng, _ = stack
    from app.domain import Action
    from app.tokens import TokenService
    ref = submit(c)
    ap = TokenService(ACTION_SECRET, 168).sign(ref, Action.APPROVE)
    r = c.post("/api/tenants/decision", json={"token": ap, "action": "APPROVE", "tenant_id": "via-link",
                                              "profile": {**BASE, "db_quota_gb": 45}})
    assert r.status_code == 200 and eng.bodies[0]["db_gb"] == 45
    ref2 = submit(c, "second@acme.com")
    ap2 = TokenService(ACTION_SECRET, 168).sign(ref2, Action.APPROVE)
    bad = c.post("/api/tenants/decision", json={"token": ap2, "action": "APPROVE", "tenant_id": "x1", "profile": {**BASE, "db_quota_gb": 0}})
    assert bad.status_code == 422 and "db_quota_gb" in json.dumps(bad.json())
    assert c.get(f"/api/admin/requests/{ref2}").json()["status"] == "PENDING_REVIEW"       # nothing was decided


# ---------------------------------------------------------------- the plan caps the size (Starter 10, Growth 50, Scale 200)
@pytest.mark.parametrize("plan,cap", [("starter", 10), ("growth", 50), ("scale", 200)])
def test_each_plan_accepts_its_cap_and_refuses_one_more(stack, plan, cap):
    c, eng, _ = stack
    ref = submit(c)
    over = c.put(f"/api/admin/requests/{ref}/profile", json={"profile": {"plan": plan, "sso_provider": "OIDC", "db_quota_gb": cap + 1}})
    assert over.status_code == 422 and f"at most {cap} GB" in json.dumps(over.json())
    ok = c.put(f"/api/admin/requests/{ref}/profile", json={"profile": {"plan": plan, "sso_provider": "OIDC", "db_quota_gb": cap}})
    assert ok.status_code == 200
    r = c.post(f"/api/admin/requests/{ref}/decision", json={"action": "APPROVE", "tenant_id": "cap-" + plan, "note": "x"})
    assert r.status_code == 200 and eng.bodies[-1]["db_gb"] == cap


def test_a_starter_tenant_cannot_be_given_1000_gb_by_any_route(stack):
    c, eng, _ = stack
    from app.domain import Action
    from app.tokens import TokenService
    ref = submit(c)
    assert c.put(f"/api/admin/requests/{ref}/profile", json={"profile": {"plan": "starter", "sso_provider": "OIDC", "db_quota_gb": 1000}}).status_code == 422
    ap = TokenService(ACTION_SECRET, 168).sign(ref, Action.APPROVE)
    r = c.post("/api/tenants/decision", json={"token": ap, "action": "APPROVE", "tenant_id": "big", "profile": {"plan": "starter", "sso_provider": "OIDC", "db_quota_gb": 1000}})
    assert r.status_code == 422 and eng.bodies == []
    assert c.get(f"/api/admin/requests/{ref}").json()["status"] == "PENDING_REVIEW"


def test_a_profile_stored_over_the_cap_before_this_rule_is_refused_at_approval_and_changes_nothing(stack):
    c, eng, repo = stack
    ref = submit(c)
    c.put(f"/api/admin/requests/{ref}/profile", json={"profile": {"plan": "growth", "sso_provider": "OIDC", "db_quota_gb": 20}})
    t = repo.get_by_ref(ref)
    repo.update(t.model_copy(update={"provisioning_profile": t.provisioning_profile.model_copy(update={"plan": "starter", "db_quota_gb": 500})}))   # an old record
    assert repo.get_by_ref(ref).provisioning_profile.db_quota_gb == 500
    r = c.post(f"/api/admin/requests/{ref}/decision", json={"action": "APPROVE", "tenant_id": "old", "note": "x"})
    assert r.status_code == 422 and eng.bodies == []
    assert c.get(f"/api/admin/requests/{ref}").json()["status"] == "PENDING_REVIEW"


def test_the_caps_are_pinned():
    from app.domain import PLAN_MAX_DB_QUOTA_GB
    assert PLAN_MAX_DB_QUOTA_GB == {"starter": 10, "growth": 50, "scale": 200}
