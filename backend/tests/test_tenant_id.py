# Copyright (c) 2026 ReLU Technologies Private Limited. All rights reserved.
"""Task B1: request references, and a tenant id chosen by ops at review (never generated, validated, unique, locked at approval)."""
import json
import os
import re

import pytest
from fastapi.testclient import TestClient

from app import identity
from app.config import Settings
from app.main import create_app
from app.repository import JsonFileTenantRepository
from tests.creds import ACTION_SECRET, ADMIN_PASSWORD, SESSION_SECRET

SUB = {"organization": {"company_name": "Acme", "official_domain": "acme.com", "data_residency": "IN_AP_SOUTH_1"},
       "contact": {"name": "Jo Doe", "work_email": "jo@acme.com", "role": "CTO", "phone": "9999911111"}}
PROFILE = {"plan": "growth", "sso_provider": "OIDC"}


@pytest.fixture
def c(tmp_path):
    s = Settings(data_dir=str(tmp_path), action_token_secret=ACTION_SECRET, admin_password=ADMIN_PASSWORD, session_secret=SESSION_SECRET, rate_limit_per_minute=1000)
    s.validate()
    cl = TestClient(create_app(s, JsonFileTenantRepository(str(tmp_path))))
    cl.headers["authorization"] = "Bearer " + cl.post("/api/admin/login", json={"username": "admin", "password": ADMIN_PASSWORD}).json()["token"]
    return cl


def submit(c, email="jo@acme.com"):
    return c.post("/api/tenants/onboard", json={**SUB, "contact": {**SUB["contact"], "work_email": email}}).json()["request_ref"]


def approve(c, ref, tenant_id, profile=PROFILE):
    if profile:
        assert c.put(f"/api/admin/requests/{ref}/profile", json={"profile": profile}).status_code == 200
    return c.post(f"/api/admin/requests/{ref}/decision", json={"action": "APPROVE", "tenant_id": tenant_id})


# ---------------------------------------------------------------- references
def test_submit_returns_a_sequential_request_reference_and_no_tenant_id(c):
    r1 = c.post("/api/tenants/onboard", json=SUB).json()
    r2 = c.post("/api/tenants/onboard", json=SUB).json()
    assert (r1["request_ref"], r2["request_ref"]) == ("REQ-0001", "REQ-0002") and "tenant_id" not in r1
    row = c.get("/api/admin/requests/REQ-0001").json()
    assert row["request_ref"] == "REQ-0001" and row["tenant_id"] is None            # nothing is generated: ops choose it
    assert "relu-ten" not in json.dumps(c.get("/api/admin/requests").json())


def test_the_honeypot_answers_in_the_real_format_and_stores_nothing(c):
    r = c.post("/api/tenants/onboard", json={**SUB, "website": "spam"}).json()
    assert re.fullmatch(r"REQ-[0-9]{4}", r["request_ref"]) and "relu-ten" not in json.dumps(r)
    assert c.get("/api/admin/requests").json() == []
    assert submit(c) == "REQ-0001"                                                    # the fake reference did not use up a number


def test_unknown_reference_is_404(c):
    assert c.get("/api/admin/requests/REQ-9999").status_code == 404
    assert c.post("/api/admin/requests/REQ-9999/decision", json={"action": "REJECT"}).status_code == 404


# ---------------------------------------------------------------- the rule itself
@pytest.mark.parametrize("good", ["acme", "ab", "a1", "a-b", "acme-corp-2", "a" + "b" * 29, "qa-test", "kptcl"])
def test_valid_slugs(good):
    assert identity.validate_tenant_id(good) == good


@pytest.mark.parametrize("bad", [
    "", "a", "A", "Acme", "acme corp", "acme_corp", "1acme", "-acme", "acme-", "ac--me", "a" + "b" * 30, "acme.com", "ac/me", "\u00e1cme", "acme\n", " acme",
    "master", "relucloud", "relusys", "admin", "platform",                            # the engine's reserved ids
    "vault", "mail", "api", "login", "www", "keycloak", "grafana", "webmail",         # the SDK's reserved labels (the engine does not check these)
])
def test_invalid_and_reserved_slugs(bad):
    with pytest.raises(identity.InvalidTenantId):
        identity.validate_tenant_id(bad)


def test_the_rule_is_never_normalised():
    for typed in ("Acme", " acme", "acme "):
        with pytest.raises(identity.InvalidTenantId):
            identity.validate_tenant_id(typed)


@pytest.mark.skipif(not os.path.exists(os.path.expanduser("~/rcloud-engine/app/tenant_identity.py")), reason="engine source not present")
def test_the_slug_rule_equals_the_engines():
    """Guard against drift: the portal's copy must accept exactly what the engine accepts."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("engine_identity", os.path.expanduser("~/rcloud-engine/app/tenant_identity.py"))
    eng = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(eng)
    assert identity.TENANT_ID_RE.pattern == eng.TENANT_ID_RE.pattern and identity.ENGINE_RESERVED_IDS == eng.RESERVED_IDS
    for sample in ["acme", "a", "A1", "ac--me", "acme-", "master", "x" * 31, "qa-test", "a1-b2"]:
        try:
            eng.validate_tenant_id(sample); engine_ok = True
        except eng.InvalidTenantId:
            engine_ok = False
        try:
            identity.validate_tenant_id(sample); mine_ok = True
        except identity.InvalidTenantId:
            mine_ok = False
        assert mine_ok == engine_ok or (engine_ok and not mine_ok and sample in identity.SDK_RESERVED_LABELS), sample


def test_the_sdk_reserved_labels_are_the_sdks():
    try:
        from relucloud_sdk.urls import RESERVED_LABELS
    except ImportError:
        pytest.skip("relucloud_sdk not installed")
    assert identity.SDK_RESERVED_LABELS == frozenset(RESERVED_LABELS)


# ---------------------------------------------------------------- approving with a tenant id
def test_approval_needs_a_tenant_id(c):
    ref = submit(c)
    c.put(f"/api/admin/requests/{ref}/profile", json={"profile": PROFILE})
    r = c.post(f"/api/admin/requests/{ref}/decision", json={"action": "APPROVE"})
    assert r.status_code == 422 and "tenant id is required" in r.json()["detail"]
    assert c.get(f"/api/admin/requests/{ref}").json()["status"] == "PENDING_REVIEW"


@pytest.mark.parametrize("bad", ["Acme", "ac--me", "master", "vault", "a", "x" * 31, "acme_corp"])
def test_approval_refuses_a_bad_tenant_id_and_changes_nothing(c, bad):
    ref = submit(c)
    r = approve(c, ref, bad)
    assert r.status_code == 422 and "tenant id" in r.json()["detail"]
    row = c.get(f"/api/admin/requests/{ref}").json()
    assert row["status"] == "PENDING_REVIEW" and row["tenant_id"] is None


def test_approval_sets_the_tenant_id_exactly_as_typed(c):
    ref = submit(c)
    r = approve(c, ref, "acme-corp")
    assert r.status_code == 200 and r.json()["status"] == "APPROVED" and r.json()["tenant_id"] == "acme-corp" and r.json()["request_ref"] == ref


def test_two_requests_cannot_take_the_same_tenant_id(c):
    a, b = submit(c, "a@acme.com"), submit(c, "b@acme.com")
    assert approve(c, a, "acme").status_code == 200
    r = approve(c, b, "acme")
    assert r.status_code == 409 and "already used" in r.json()["detail"]
    assert c.get(f"/api/admin/requests/{b}").json()["status"] == "PENDING_REVIEW"
    assert approve(c, b, "acme2").status_code == 200


def test_a_rejected_request_does_not_need_or_keep_a_tenant_id(c):
    ref = submit(c)
    r = c.post(f"/api/admin/requests/{ref}/decision", json={"action": "REJECT", "tenant_id": "ignored-anyway"})
    assert r.status_code == 200 and r.json()["status"] == "REJECTED" and r.json()["tenant_id"] is None
    assert approve(c, submit(c, "b@acme.com"), "ignored-anyway").status_code == 200      # and the unused name was never reserved


def test_the_tenant_id_is_locked_at_approval(c):
    ref = submit(c)
    assert approve(c, ref, "acme").status_code == 200
    assert c.post(f"/api/admin/requests/{ref}/decision", json={"action": "APPROVE", "tenant_id": "other"}).status_code == 409   # already decided
    assert c.put(f"/api/admin/requests/{ref}/profile", json={"profile": PROFILE, "tenant_id": "other"}).status_code == 409
    assert c.get(f"/api/admin/requests/{ref}").json()["tenant_id"] == "acme"


def test_a_tenant_id_can_be_picked_early_then_confirmed_or_changed_while_pending(c):
    ref = submit(c)
    assert c.put(f"/api/admin/requests/{ref}/profile", json={"profile": PROFILE, "tenant_id": "first"}).status_code == 200
    assert c.get(f"/api/admin/requests/{ref}").json()["tenant_id"] == "first"
    assert c.put(f"/api/admin/requests/{ref}/profile", json={"profile": PROFILE, "tenant_id": "second"}).status_code == 200
    r = c.post(f"/api/admin/requests/{ref}/decision", json={"action": "APPROVE"})         # no slug typed now: the earlier pick is used
    assert r.status_code == 200 and r.json()["tenant_id"] == "second"
    assert approve(c, submit(c, "x@acme.com"), "first").status_code == 200               # the abandoned pick was released


def test_a_bad_early_pick_is_refused(c):
    ref = submit(c)
    assert c.put(f"/api/admin/requests/{ref}/profile", json={"profile": PROFILE, "tenant_id": "Vault"}).status_code == 422
    assert c.get(f"/api/admin/requests/{ref}").json()["tenant_id"] is None


def test_the_email_link_decision_takes_the_tenant_id_too(c):
    from app.domain import Action
    from app.tokens import TokenService
    ref = submit(c)
    ap = TokenService(ACTION_SECRET, 168).sign(ref, Action.APPROVE)
    r = c.post("/api/tenants/decision", json={"token": ap, "action": "APPROVE", "profile": PROFILE})
    assert r.status_code == 422                                                           # no tenant id
    r = c.post("/api/tenants/decision", json={"token": ap, "action": "APPROVE", "profile": PROFILE, "tenant_id": "via-link"})
    assert r.status_code == 200 and r.json()["tenant_id"] == "via-link"
    assert c.post("/api/tenants/decision", json={"token": ap, "action": "APPROVE", "profile": PROFILE, "tenant_id": "again"}).status_code == 409


# ---------------------------------------------------------------- the live check on the review page
def test_the_live_check_reports_why_a_slug_is_not_acceptable(c):
    a, b = submit(c, "a@acme.com"), submit(c, "b@acme.com")
    approve(c, a, "taken")
    chk = lambda t, ref=None: c.get("/api/admin/tenant-id-check", params={"tenant_id": t, **({"request_ref": ref} if ref else {})}).json()
    assert chk("fresh-one") == {"ok": True, "reason": ""}
    assert chk("Bad")["ok"] is False and "lowercase" in chk("Bad")["reason"]
    assert chk("vault")["ok"] is False and "reserved" in chk("vault")["reason"]
    assert chk("taken", b)["ok"] is False and "already used" in chk("taken", b)["reason"]
    assert chk("taken", a)["ok"] is True                                                   # a request does not clash with itself
    assert c.get("/api/admin/tenant-id-check", params={"tenant_id": "x"}, headers={"authorization": ""}).status_code == 401


# ---------------------------------------------------------------- what is sent to the engine
def test_the_engine_gets_the_slug_and_never_the_request_reference(tmp_path, monkeypatch):
    import httpx
    from app import engine_sync
    seen = []
    real = httpx.Client
    monkeypatch.setattr(engine_sync.httpx, "Client", lambda **kw: real(transport=httpx.MockTransport(
        lambda req: (seen.append(json.loads(req.content)) or httpx.Response(201, json={"created": True}))), **kw))
    s = Settings(data_dir=str(tmp_path), action_token_secret=ACTION_SECRET, admin_password=ADMIN_PASSWORD, session_secret=SESSION_SECRET, engine_url="http://e.test", engine_service_secret="k", rate_limit_per_minute=1000)
    s.validate()
    cl = TestClient(create_app(s, JsonFileTenantRepository(str(tmp_path))))
    cl.headers["authorization"] = "Bearer " + cl.post("/api/admin/login", json={"username": "admin", "password": ADMIN_PASSWORD}).json()["token"]
    ref = submit(cl)
    assert approve(cl, ref, "acme").status_code == 200
    assert seen[0]["tenant_id"] == "acme" and "REQ-" not in json.dumps(seen[0])
