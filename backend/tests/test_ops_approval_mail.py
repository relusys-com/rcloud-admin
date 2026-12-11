# Copyright (c) 2026 ReLU Technologies Private Limited. All rights reserved.
"""Task B7: email ops the approved details and the tenant id after an approval (plan 12.1/12.8), and keep contact details out of the log."""
import json
import logging

import httpx
import pytest
from fastapi.testclient import TestClient

from app import engine_sync, service
from app.approved_details import NotApproved, ops_handoff, provisioning_event
from app.config import Settings
from app.domain import Tenant, utcnow
from app.main import create_app
from app.repository import JsonFileTenantRepository
from tests.creds import ACTION_SECRET, ADMIN_PASSWORD, SESSION_SECRET

SUB = {"organization": {"company_name": "Acme Corp", "official_domain": "acme.com", "data_residency": "IN_AP_SOUTH_1"},
       "contact": {"name": "Asha Rao", "work_email": "asha@acme.com", "role": "CTO", "phone": "9123456780"}}
PROFILE = {"plan": "growth", "sso_provider": "SAML", "db_quota_gb": 25}
PRIVATE = "INTERNAL: VIP, ring the CEO before anything else"
PII = ["asha@acme.com", "Asha Rao", "9123456780", "Acme Corp", "CTO", "acme.com"]


class Outbox:
    def __init__(self):
        self.sent = []

    def send(self, s, m, tls_context=None):
        self.sent.append(m)

    def to(self, addr):
        return [m for m in self.sent if m["To"] == addr]


@pytest.fixture
def box(monkeypatch):
    b = Outbox()
    monkeypatch.setattr(service, "send", b.send)
    return b


def make(tmp_path, **over):
    s = Settings(data_dir=str(tmp_path), action_token_secret=ACTION_SECRET, admin_password=ADMIN_PASSWORD, session_secret=SESSION_SECRET, rate_limit_per_minute=1000, ops_email="ops@x.example.com", mail_from="noreply@x.example.com", **over)
    s.validate()
    c = TestClient(create_app(s, JsonFileTenantRepository(str(tmp_path))))
    c.headers["authorization"] = "Bearer " + c.post("/api/admin/login", json={"username": "admin", "password": ADMIN_PASSWORD}).json()["token"]
    return c


@pytest.fixture
def c(tmp_path, box):
    return make(tmp_path)


def submit(c, email="asha@acme.com", **org):
    return c.post("/api/tenants/onboard", json={"organization": {**SUB["organization"], **org}, "contact": {**SUB["contact"], "work_email": email}}).json()["request_ref"]


def approve(c, ref, tid="acme", note=PRIVATE, profile=PROFILE):
    c.put(f"/api/admin/requests/{ref}/profile", json={"profile": profile})
    return c.post(f"/api/admin/requests/{ref}/decision", json={"action": "APPROVE", "tenant_id": tid, "note": note})


def text(m):
    return m.get_body(("plain",)).get_content()


def html(m):
    return m.get_body(("html",)).get_content()


def approved_mail(box):
    return [m for m in box.to("ops@x.example.com") if m["Subject"].startswith("[ReLU] Approved")]


def tenant(**kw):
    now = utcnow()
    return Tenant(request_ref="REQ-0001", created_at=now, updated_at=now, organization=SUB["organization"], contact=SUB["contact"], **kw)


# ---------------------------------------------------------------- the email
def test_ops_get_one_email_with_everything_needed_to_create_the_tenant(c, box):
    ref = submit(c)
    box.sent.clear()
    assert approve(c, ref, "acme-corp").status_code == 200
    (m,) = approved_mail(box)
    assert m["Subject"] == f"[ReLU] Approved: create tenant acme-corp ({ref})" and m["From"] == "noreply@x.example.com"
    body = text(m)
    for fact in ("Tenant ID: acme-corp", f"Request reference: {ref}", "Company: Acme Corp", "Official domain: acme.com", "Data residency: IN_AP_SOUTH_1",
                 "First admin: name: Asha Rao", "First admin: email: asha@acme.com", "First admin: role: CTO", "First admin: phone: 9123456780",
                 "Plan: Growth", "Sign-in method: SAML 2.0", "Database quota: 25 GB", "Approved by: admin"):
        assert fact in body, fact
    assert "acme-corp" in html(m) and "asha@acme.com" in html(m) and "SAML 2.0" in html(m)


def test_the_private_decision_note_is_never_in_the_ops_email(c, box):
    ref = submit(c)
    box.sent.clear()
    approve(c, ref)
    (m,) = approved_mail(box)
    assert PRIVATE not in text(m) and PRIVATE not in html(m) and "VIP" not in text(m) + html(m)


def test_there_is_no_password_no_secret_and_no_link_that_acts_on_anything(c, box):
    ref = submit(c)
    box.sent.clear()
    approve(c, ref)
    (m,) = approved_mail(box)
    body = text(m) + html(m)
    import re
    links = set(re.findall(r"https?://[^\s'\"<>]+", body))
    assert links == {"http://localhost:5173/admin/requests"}                       # the review page only: no token, no action link
    assert "token" not in body.lower() and "does not contain" not in body.lower() and "No password or secret is in this message" in body


def test_it_says_nothing_has_been_created_when_no_engine_is_connected(c, box):
    ref = submit(c)
    box.sent.clear()
    approve(c, ref)
    assert "NOTHING has been created" in text(approved_mail(box)[0])


def test_it_states_how_to_proceed_in_order(c, box):
    ref = submit(c)
    box.sent.clear()
    approve(c, ref, "acme-corp")
    body = text(approved_mail(box)[0])
    assert body.index("1. Create the tenant with the tenant ID") < body.index("2. Create the first admin") < body.index("3. Tell the applicant")
    assert "acme-corp" not in body.split("What to do")[1].split("1.")[0]               # the steps point at the table above, they do not repeat values


def test_an_unconfirmed_address_is_flagged_and_a_confirmed_one_is_not(tmp_path, box):
    c = make(tmp_path)
    ref = submit(c)
    box.sent.clear()
    approve(c, ref)
    assert "NOT YET" in text(approved_mail(box)[0])
    box.sent.clear()
    ref2 = submit(c, "second@acme.com")
    import re
    from email import message_from_string
    link = re.search(r"/onboard/confirm\?token=([\w.\-]+)", text(box.to("second@acme.com")[0]).replace("=\n", "")).group(1)
    assert c.post("/api/tenants/confirm", json={"token": link}).status_code == 200
    box.sent.clear()
    approve(c, ref2, "acme2")
    body = text(approved_mail(box)[0])
    assert "Email confirmed by the applicant: yes" in body and "NOT YET" not in body


def test_a_missing_domain_and_a_missing_quota_are_stated_not_blank(tmp_path, box):
    c = make(tmp_path)
    ref = c.post("/api/tenants/onboard", json={"organization": {"company_name": "Acme", "data_residency": "IN_AP_SOUTH_1"}, "contact": SUB["contact"]}).json()["request_ref"]
    box.sent.clear()
    approve(c, ref)
    body = text(approved_mail(box)[0])
    assert "Official domain: not given" in body and "None" not in body
    d = ops_handoff(tenant(status="APPROVED", tenant_id="acme", provisioning_profile={"plan": "growth", "sso_provider": "OIDC"}))
    assert d["db_quota_gb"] is None


def test_values_an_applicant_typed_are_escaped_in_the_html(tmp_path, box):
    c = make(tmp_path)
    ref = c.post("/api/tenants/onboard", json={"organization": {"company_name": "<b>Acme</b> & <i>Co</i>", "data_residency": "IN_AP_SOUTH_1"},
                                              "contact": {**SUB["contact"], "name": "<script>alert(1)</script>", "role": "A&B"}}).json()["request_ref"]
    box.sent.clear()
    approve(c, ref)
    h = html(approved_mail(box)[0])
    assert "<script>" not in h and "<b>Acme</b>" not in h and "&lt;script&gt;" in h and "&lt;b&gt;Acme&lt;/b&gt; &amp; &lt;i&gt;Co&lt;/i&gt;" in h


def test_the_subject_stays_short_and_one_line(c, box):
    ref = submit(c)
    box.sent.clear()
    approve(c, ref, "a" * 30)
    m = approved_mail(box)[0]
    assert len(m["Subject"]) <= 120 and "\n" not in m["Subject"]


# ---------------------------------------------------------------- what the email says about the engine is true
class Engine:
    def __init__(self, status=201):
        self.status = status

    def handler(self, req):
        return httpx.Response(self.status, json={"created": True, "email": "asha@acme.com"})


def with_engine(tmp_path, monkeypatch, status):
    eng = Engine(status)
    real = httpx.Client
    monkeypatch.setattr(engine_sync.httpx, "Client", lambda **kw: real(transport=httpx.MockTransport(eng.handler), **kw))
    return make(tmp_path, engine_url="http://e.test", engine_service_secret="k")


def test_when_the_engine_accepted_it_says_so_and_that_it_is_not_production(tmp_path, monkeypatch, box):
    c = with_engine(tmp_path, monkeypatch, 201)
    ref = submit(c)
    box.sent.clear()
    approve(c, ref)
    body = text(approved_mail(box)[0])
    assert "created in the engine" in body and "development engine" in body and "create the real tenant by hand" in body and "NOTHING has been created" not in body


@pytest.mark.parametrize("status,reason", [(500, "500"), (401, "service secret"), (404, "switched off")])
def test_when_the_engine_failed_it_says_nothing_was_created_and_why(tmp_path, monkeypatch, box, status, reason):
    c = with_engine(tmp_path, monkeypatch, status)
    ref = submit(c)
    box.sent.clear()
    approve(c, ref)
    body = text(approved_mail(box)[0])
    assert "it failed" in body and reason in body and "Nothing has been created" in body and "created in the engine" not in body


# ---------------------------------------------------------------- it never breaks or repeats a decision
def test_exactly_one_ops_email_per_approval_even_if_repeated(c, box):
    ref = submit(c)
    box.sent.clear()
    approve(c, ref)
    assert c.post(f"/api/admin/requests/{ref}/decision", json={"action": "APPROVE", "tenant_id": "other"}).status_code == 409
    assert c.post(f"/api/admin/requests/{ref}/engine").status_code == 200                       # re-sending to the engine is not a new approval
    assert len(approved_mail(box)) == 1


def test_a_rejection_sends_ops_no_approval_email(c, box):
    ref = submit(c)
    box.sent.clear()
    c.post(f"/api/admin/requests/{ref}/decision", json={"action": "REJECT", "note": PRIVATE})
    assert approved_mail(box) == []


def test_a_refused_approval_sends_nothing(c, box):
    ref = submit(c)
    box.sent.clear()
    assert c.post(f"/api/admin/requests/{ref}/decision", json={"action": "APPROVE"}).status_code == 422
    assert box.sent == []


def test_a_failing_mail_server_does_not_undo_the_approval_and_the_log_names_only_the_reference(tmp_path, monkeypatch, caplog):
    def boom(s, m, tls_context=None):
        raise RuntimeError("smtp is down for asha@acme.com")
    c = make(tmp_path)
    ref = submit(c)
    monkeypatch.setattr(service, "send", boom)
    with caplog.at_level("ERROR"):
        r = approve(c, ref)
    assert r.status_code == 200 and r.json()["status"] == "APPROVED" and r.json()["tenant_id"] == "acme"
    assert c.get(f"/api/admin/requests/{ref}").json()["status"] == "APPROVED"
    assert any(ref in rec.getMessage() for rec in caplog.records)


def test_a_bug_while_building_the_email_does_not_break_the_approval(tmp_path, monkeypatch, box):
    monkeypatch.setattr(service, "build_approved_ops_email", lambda s, t, sync=None: (_ for _ in ()).throw(RuntimeError("template bug")))
    c = make(tmp_path)
    ref = submit(c)
    assert approve(c, ref).status_code == 200


def test_it_is_sent_even_when_applicant_mail_is_switched_off(tmp_path, box):
    c = make(tmp_path, applicant_mail=False)
    ref = submit(c)
    box.sent.clear()
    approve(c, ref)
    assert len(approved_mail(box)) == 1 and box.to("asha@acme.com") == []


def test_the_email_link_decision_path_also_notifies_ops_once(c, box):
    from app.domain import Action
    from app.tokens import TokenService
    ref = submit(c)
    box.sent.clear()
    c.put(f"/api/admin/requests/{ref}/profile", json={"profile": PROFILE})
    ap = TokenService(ACTION_SECRET, 168).sign(ref, Action.APPROVE)
    assert c.post("/api/tenants/decision", json={"token": ap, "action": "APPROVE", "tenant_id": "via-link"}).status_code == 200
    assert c.post("/api/tenants/decision", json={"token": ap, "action": "APPROVE", "tenant_id": "via-link"}).status_code == 409
    assert len(approved_mail(box)) == 1 and "via-link" in text(approved_mail(box)[0])


# ---------------------------------------------------------------- the LOG carries no personal data
def test_the_provisioning_log_line_has_the_reference_and_facts_but_no_personal_data_and_no_note(tmp_path, box, caplog):
    c = make(tmp_path)
    ref = submit(c)
    with caplog.at_level(logging.INFO, logger="provisioning"):
        approve(c, ref, "acme-corp")
    lines = [r.getMessage() for r in caplog.records if r.name == "provisioning"]
    assert len(lines) == 1
    ev = json.loads(lines[0])
    assert ev["event"] == "tenant.approved" and ev["request_ref"] == ref and ev["tenant_id"] == "acme-corp"
    assert (ev["plan"], ev["sso_provider"], ev["db_quota_gb"], ev["email_verified"]) == ("growth", "SAML", 25, False) and "timestamp" in ev
    for secret in PII + [PRIVATE, "INTERNAL", "VIP"]:
        assert secret not in lines[0], secret
    assert set(ev) == {"event", "request_ref", "tenant_id", "plan", "sso_provider", "db_quota_gb", "email_verified", "timestamp"}


def test_the_whole_application_log_never_contains_the_contact_details_during_an_approval(tmp_path, box, caplog):
    c = make(tmp_path)
    with caplog.at_level(logging.DEBUG):
        ref = submit(c)
        approve(c, ref)
    everything = " ".join(r.getMessage() for r in caplog.records if not r.name.startswith("httpx"))
    for secret in ["asha@acme.com", "Asha Rao", "9123456780", PRIVATE]:
        assert secret not in everything, secret


# ---------------------------------------------------------------- the pure functions
def test_the_event_and_the_handoff_refuse_anything_that_is_not_a_complete_approval():
    prof = {"plan": "growth", "sso_provider": "OIDC"}
    for kw in (dict(status="PENDING_REVIEW"), dict(status="REJECTED"), dict(status="APPROVED", provisioning_profile=prof),
               dict(status="APPROVED", tenant_id="acme"), dict(status="APPROVED", tenant_id="", provisioning_profile=prof)):
        for fn in (provisioning_event, ops_handoff):
            with pytest.raises(NotApproved):
                fn(tenant(**kw))


def test_the_hook_logs_an_error_not_a_crash_for_an_incomplete_approval(caplog):
    from app.hooks import trigger_provisioning_hook
    with caplog.at_level("ERROR"):
        trigger_provisioning_hook(tenant(status="APPROVED"))                       # must not raise
    assert any("REQ-0001" in r.getMessage() for r in caplog.records)


def test_the_event_and_the_email_agree_on_the_shared_facts(c, box, caplog):
    ref = submit(c)
    with caplog.at_level(logging.INFO, logger="provisioning"):
        box.sent.clear()
        approve(c, ref, "acme-corp")
    ev = json.loads([r.getMessage() for r in caplog.records if r.name == "provisioning"][0])
    body = text(approved_mail(box)[0])
    assert f"Tenant ID: {ev['tenant_id']}" in body and f"Request reference: {ev['request_ref']}" in body and f"Database quota: {ev['db_quota_gb']} GB" in body


# ---------------------------------------------------------------- a long value in a subject is cut with plain ASCII dots and stays inside its bound
def test_a_long_subject_is_cut_with_three_plain_dots_and_stays_inside_its_limit():
    from app import applicant_mail, mailer, ops_mail
    for fn, limit in ((applicant_mail._subject, applicant_mail.SUBJECT_MAX), (ops_mail._subject, 120)):
        out = fn("word " * 200)
        assert len(out) <= limit and out.endswith("...") and out.isascii(), fn
        assert fn("short subject") == "short subject"
        exact = "x" * limit
        assert fn(exact) == exact                                                   # exactly at the limit: untouched
        assert fn(exact + "y").endswith("...") and len(fn(exact + "y")) <= limit    # one over: cut


def test_a_long_company_name_in_the_ops_subject_is_cut_with_plain_dots(tmp_path):
    from app.config import Settings
    from app.mailer import build_ops_email
    from tests.creds import ACTION_SECRET, ADMIN_PASSWORD, SESSION_SECRET
    s = Settings(data_dir=str(tmp_path), action_token_secret=ACTION_SECRET, admin_password=ADMIN_PASSWORD, session_secret=SESSION_SECRET, ops_email="ops@x.example.com", mail_from="n@x.example.com")
    t = tenant()
    t.organization = t.organization.model_copy(update={"company_name": "Very Long Company Name " * 6})
    subj = build_ops_email(s, t, "a", "b")["Subject"]
    assert subj.isascii() and "..." in subj and "(REQ-0001)" in subj and len(subj) <= 140


def test_no_source_file_of_the_portal_holds_a_non_ascii_character():
    """The repository rule is ASCII only in code and commit messages. Test data that needs a non-ASCII character writes it as an escape (\\u00e9)."""
    import pathlib
    root = pathlib.Path(__file__).resolve().parents[2]
    bad = []
    for sub in ("backend/app", "backend/tests", "backend/db", "backend/scripts", "frontend/src", "deploy", "keycloak"):
        for f in (root / sub).rglob("*"):
            if f.is_file() and f.suffix in {".py", ".ts", ".tsx", ".css", ".sh", ".yml", ".yaml", ".json", ".conf", ".sql", ".html", ".js"} and "node_modules" not in f.parts:
                try:
                    text = f.read_text(encoding="utf-8")
                except UnicodeDecodeError:
                    bad.append(f"{f.relative_to(root)} (not UTF-8)")
                    continue
                if not text.isascii():
                    bad.append(str(f.relative_to(root)))
    assert bad == [], bad
