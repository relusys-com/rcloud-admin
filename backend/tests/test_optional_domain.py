# Copyright (c) 2026 ReLU Technologies Private Limited. All rights reserved.
"""Task B3: official_domain is optional (plan 12.7), and the review page's trust line."""
import json

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.config import Settings
from app.domain import Organization
from app.main import create_app
from app.repository import JsonFileTenantRepository
from app.trust import FREE_MAIL_DOMAINS, TRUST_TEXT, trust_level
from tests.creds import ACTION_SECRET, ADMIN_PASSWORD, SESSION_SECRET

ORG = {"company_name": "Acme", "data_residency": "IN_AP_SOUTH_1"}
CONTACT = {"name": "Jo Doe", "work_email": "jo@acme.com", "role": "CTO", "phone": "9999911111"}


@pytest.fixture
def c(tmp_path):
    s = Settings(data_dir=str(tmp_path), action_token_secret=ACTION_SECRET, admin_password=ADMIN_PASSWORD, session_secret=SESSION_SECRET, rate_limit_per_minute=1000)
    s.validate()
    cl = TestClient(create_app(s, JsonFileTenantRepository(str(tmp_path))))
    cl.headers["authorization"] = "Bearer " + cl.post("/api/admin/login", json={"username": "admin", "password": ADMIN_PASSWORD}).json()["token"]
    return cl


def submit(c, domain="__omit__", email="jo@acme.com"):
    org = dict(ORG) if domain == "__omit__" else {**ORG, "official_domain": domain}
    return c.post("/api/tenants/onboard", json={"organization": org, "contact": {**CONTACT, "work_email": email}})


# ---------------------------------------------------------------- the field
@pytest.mark.parametrize("given", ["__omit__", None, "", "   ", "\t", "\n"])
def test_a_missing_or_blank_domain_is_accepted_and_stored_as_none(c, given):
    r = submit(c, given)
    assert r.status_code == 201, r.text
    assert c.get(f"/api/admin/requests/{r.json()['request_ref']}").json()["organization"]["official_domain"] is None


@pytest.mark.parametrize("good,stored", [("acme.com", "acme.com"), (" Acme.COM ", "acme.com"), ("www.abc.com", "www.abc.com"), ("a-b.co.in", "a-b.co.in"),
                                         ("xn--bcher-kva.de", "xn--bcher-kva.de"), ("relucloud.in", "relucloud.in")])
def test_a_valid_domain_is_still_accepted_and_lower_cased(c, good, stored):
    r = submit(c, good)
    assert r.status_code == 201
    assert c.get(f"/api/admin/requests/{r.json()['request_ref']}").json()["organization"]["official_domain"] == stored


@pytest.mark.parametrize("bad", ["a.b", "a..b", "-a.com", "a-.com", "acme", "acme.c", "acme.c0m", "ac me.com", "acme.com/x", "https://acme.com",
                                 "b\u00fccher.de", "a" * 64 + ".com", "acme.com:8080", "user@acme.com", "acme .com", "acme.com.", 123, True, ["a.com"], {"d": 1}])
def test_a_given_but_invalid_domain_is_still_refused_and_nothing_is_stored(c, bad):
    assert submit(c, bad).status_code == 422
    assert c.get("/api/admin/requests").json() == []


def test_the_model_normalises_and_keeps_none():
    assert Organization(**ORG).official_domain is None
    assert Organization(**ORG, official_domain="  ").official_domain is None
    assert Organization(**ORG, official_domain="ACME.com").official_domain == "acme.com"
    with pytest.raises(ValidationError):
        Organization(**ORG, official_domain="nope")


def test_an_unknown_field_is_still_refused(c):
    r = c.post("/api/tenants/onboard", json={"organization": {**ORG, "domain": "acme.com"}, "contact": CONTACT})
    assert r.status_code == 422                                           # extra="forbid" still holds


# ---------------------------------------------------------------- nothing downstream assumes it is there
def test_every_view_copes_with_no_domain(c):
    ref = submit(c, "__omit__").json()["request_ref"]
    assert c.get("/api/admin/requests").json()[0]["organization"]["official_domain"] is None
    assert c.get(f"/api/admin/requests/{ref}").status_code == 200
    from app.domain import Action
    from app.tokens import TokenService
    ap = TokenService(ACTION_SECRET, 168).sign(ref, Action.APPROVE)
    r = c.get("/api/tenants/decision", params={"token": ap})
    assert r.status_code == 200 and r.json()["tenant"]["organization"]["official_domain"] is None and r.json()["trust"]["level"] == "no_domain"


def test_the_ops_email_says_not_given(tmp_path, monkeypatch):
    from app import service
    sent = []
    monkeypatch.setattr(service, "send", lambda s, m: sent.append(m))
    s = Settings(data_dir=str(tmp_path), action_token_secret=ACTION_SECRET, admin_password=ADMIN_PASSWORD, session_secret=SESSION_SECRET, rate_limit_per_minute=1000, ops_email="ops@x.test")
    s.validate()
    cl = TestClient(create_app(s, JsonFileTenantRepository(str(tmp_path))))
    assert cl.post("/api/tenants/onboard", json={"organization": ORG, "contact": CONTACT}).status_code == 201
    m = sent[0]
    assert "Domain: not given" in m.get_body(("plain",)).get_content()
    html = m.get_body(("html",)).get_content()
    assert "not given" in html and "None" not in html and "None" not in m.get_body(("plain",)).get_content()


def test_the_engine_never_receives_a_domain(tmp_path, monkeypatch):
    """The domain is not part of what the engine needs (tenant id, name, admin email, quota); a missing one must not appear as null either."""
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
    ref = cl.post("/api/tenants/onboard", json={"organization": ORG, "contact": CONTACT}).json()["request_ref"]
    cl.put(f"/api/admin/requests/{ref}/profile", json={"profile": {"plan": "growth", "sso_provider": "OIDC"}})
    assert cl.post(f"/api/admin/requests/{ref}/decision", json={"action": "APPROVE", "tenant_id": "acme"}).status_code == 200
    assert "domain" not in json.dumps(seen[0]).lower() and seen[0]["tenant_id"] == "acme"


def test_old_records_with_a_domain_still_load(tmp_path):
    from app.domain import utcnow
    now = utcnow().isoformat()
    raw = {"request_ref": "REQ-0001", "tenant_id": "acme", "status": "APPROVED", "created_at": now, "updated_at": now,
           "organization": {"company_name": "Acme", "official_domain": "www.abc.com", "data_residency": "IN_AP_SOUTH_1"}, "contact": CONTACT}
    (tmp_path / "tenants.json").write_text(json.dumps({"tenants": {"REQ-0001": raw}, "used_jti": []}))
    assert JsonFileTenantRepository(str(tmp_path)).list()[0].organization.official_domain == "www.abc.com"


# ---------------------------------------------------------------- the trust line
@pytest.mark.parametrize("email,domain,level", [
    ("jo@acme.com", "acme.com", "company_email"),
    ("jo@mail.acme.com", "acme.com", "company_email"),            # a subdomain of the official domain
    ("jo@ACME.com", "Acme.com", "company_email"),
    ("jo@notacme.com", "acme.com", "mismatch"),
    ("jo@evilacme.com", "acme.com", "mismatch"),                  # ends with the same letters but is a different domain
    ("jo@acme.com.evil.io", "acme.com", "mismatch"),
    ("jo@gmail.com", "acme.com", "free_mail"),
    ("jo@gmail.com", None, "free_mail"),
    ("jo@gmail.com", "gmail.com", "free_mail"),                   # claiming a free-mail provider as the company is still free-mail
    ("jo@YAHOO.co.in", None, "free_mail"),
    ("jo@acme.com", None, "no_domain"),
    ("jo@acme.com", "", "no_domain"),
    ("x@sub.gmail.com", None, "no_domain"),                       # not a listed provider: falls to the manual check, never to "company"
])
def test_trust_levels(email, domain, level):
    assert trust_level(email, domain) == level


def test_every_level_has_text_and_the_list_is_lower_case():
    assert set(TRUST_TEXT) == {"company_email", "mismatch", "free_mail", "no_domain"}
    assert all(d == d.lower() and "." in d for d in FREE_MAIL_DOMAINS)


def test_the_trust_line_is_on_the_detail_and_the_decision_preview_but_not_the_applicants_answer(c):
    ref = submit(c, "acme.com", "jo@gmail.com").json()["request_ref"]
    d = c.get(f"/api/admin/requests/{ref}").json()
    assert d["trust"]["level"] == "free_mail" and "Free-mail" in d["trust"]["text"]
    submitted = submit(c, "acme.com", "jo@acme.com").json()
    assert set(submitted) == {"request_ref", "status"}                   # the applicant learns nothing about how they were rated


def test_a_mismatch_warns_but_never_blocks_a_decision(c):
    ref = submit(c, "acme.com", "jo@other.org").json()["request_ref"]
    assert c.get(f"/api/admin/requests/{ref}").json()["trust"]["level"] == "mismatch"
    c.put(f"/api/admin/requests/{ref}/profile", json={"profile": {"plan": "growth", "sso_provider": "OIDC"}})
    r = c.post(f"/api/admin/requests/{ref}/decision", json={"action": "APPROVE", "tenant_id": "acme"})
    assert r.status_code == 200 and r.json()["status"] == "APPROVED"      # advice only


def test_the_trust_endpoint_needs_an_admin_session(c):
    ref = submit(c).json()["request_ref"]
    c.headers.pop("authorization")
    assert c.get(f"/api/admin/requests/{ref}").status_code == 401
