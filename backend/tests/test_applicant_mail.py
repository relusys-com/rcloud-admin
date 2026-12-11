# Copyright (c) 2026 ReLU Technologies Private Limited. All rights reserved.
"""Task B5: the messages to the applicant (plan 12.6). The risks are a leak of ops-only information, header injection, a mail problem that undoes
a request, a message sent twice, and mail sent without verified TLS."""
import json
import re
import smtplib

import pytest
from fastapi.testclient import TestClient

from app import mailer, service
from app.applicant_mail import build_approved, build_received, build_rejected
from app.config import Settings
from app.domain import Tenant, utcnow
from app.main import create_app
from app.mailer import MailError
from app.repository import JsonFileTenantRepository
from tests.creds import ACTION_SECRET, ADMIN_PASSWORD, SESSION_SECRET

SUB = {"organization": {"company_name": "Acme Corp", "official_domain": "acme.com", "data_residency": "IN_AP_SOUTH_1"},
       "contact": {"name": "Jo Doe", "work_email": "jo@acme.com", "role": "CTO", "phone": "9999911111"}}
PROFILE = {"plan": "growth", "sso_provider": "OIDC", "db_quota_gb": 25}
PRIVATE = "INTERNAL: suspected competitor, do not tell them"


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


@pytest.fixture
def c(tmp_path, box):
    s = Settings(data_dir=str(tmp_path), action_token_secret=ACTION_SECRET, admin_password=ADMIN_PASSWORD, session_secret=SESSION_SECRET, rate_limit_per_minute=1000, ops_email="ops@x.test", mail_from="noreply@x.test")
    s.validate()
    cl = TestClient(create_app(s, JsonFileTenantRepository(str(tmp_path))))
    cl.headers["authorization"] = "Bearer " + cl.post("/api/admin/login", json={"username": "admin", "password": ADMIN_PASSWORD}).json()["token"]
    return cl


def submit(c, email="jo@acme.com", **contact):
    body = {**SUB, "contact": {**SUB["contact"], "work_email": email, **contact}}
    return c.post("/api/tenants/onboard", json=body).json()["request_ref"]


def approve(c, ref, tid="acme"):
    c.put(f"/api/admin/requests/{ref}/profile", json={"profile": PROFILE})
    return c.post(f"/api/admin/requests/{ref}/decision", json={"action": "APPROVE", "tenant_id": tid, "note": PRIVATE})


def reject(c, ref, **kw):
    return c.post(f"/api/admin/requests/{ref}/decision", json={"action": "REJECT", **kw})


def text(m):
    return m.get_body(("plain",)).get_content()


def html(m):
    return m.get_body(("html",)).get_content()


def to_tenant(**kw):
    now = utcnow()
    return Tenant(request_ref="REQ-0007", created_at=now, updated_at=now, organization=SUB["organization"], contact=SUB["contact"], **kw)


# ---------------------------------------------------------------- 1: received
def test_a_received_message_goes_to_the_applicant_on_submit(c, box):
    ref = submit(c)
    mine = box.to("jo@acme.com")
    assert len(mine) == 1
    m = mine[0]
    assert m["Subject"] == f"We received your request ({ref})" and m["From"] == "noreply@x.test"
    assert ref in text(m) and "Acme Corp" in text(m) and "Jo Doe" in text(m) and ref in html(m)
    assert len(box.to("ops@x.test")) == 1                                              # the ops mail is separate and still sent


def test_a_received_message_has_only_the_confirm_link_and_no_ops_information(c, box):
    submit(c)
    m = box.to("jo@acme.com")[0]
    body = text(m) + html(m)
    links = set(re.findall(r"https?://[^\s'\"<>]+", body))
    assert len(links) == 1 and next(iter(links)).startswith("http://localhost:5173/onboard/confirm?token=")      # the one link, and it is the confirm page
    assert "password" not in body.lower().replace("does not contain a password", "")
    for private in ("admin", "trust", "mismatch", "free-mail", "PENDING", "decision", "approve"):
        assert private.lower() not in body.lower(), private

def test_the_honeypot_sends_nothing_to_anyone(c, box):
    r = c.post("/api/tenants/onboard", json={**SUB, "website": "spam"})
    assert r.status_code == 201 and box.sent == []


def test_an_invalid_submission_sends_nothing(c, box):
    assert c.post("/api/tenants/onboard", json={**SUB, "contact": {**SUB["contact"], "work_email": "nope"}}).status_code == 422
    assert box.sent == []


# ---------------------------------------------------------------- 2: approved
def test_an_approval_message_has_the_reference_and_tenant_id_and_never_the_private_note(c, box):
    ref = submit(c)
    box.sent.clear()
    assert approve(c, ref, "acme-corp").status_code == 200
    (m,) = box.to("jo@acme.com")
    assert m["Subject"] == f"Your request is approved ({ref})"
    assert ref in text(m) and "acme-corp" in text(m) and "acme-corp" in html(m)
    body = text(m) + html(m)
    assert PRIVATE not in body and "INTERNAL" not in body                               # an approval note is never shared, whatever the flag
    for private in ("db_quota", "25 GB", "growth", "OIDC", "admin", "engine", "plan"):
        assert private.lower() not in body.lower().replace("we are now setting up your account", ""), private
    assert "does not contain a password" in text(m)


def test_an_approval_message_is_refused_without_a_tenant_id_or_for_the_wrong_state():
    with pytest.raises(ValueError):
        build_approved(Settings(), to_tenant(status="APPROVED"))                        # no tenant id
    with pytest.raises(ValueError):
        build_approved(Settings(), to_tenant(status="REJECTED", tenant_id="acme"))
    with pytest.raises(ValueError):
        build_rejected(Settings(), to_tenant(status="APPROVED", tenant_id="acme"))


# ---------------------------------------------------------------- the rejection, and the note
def test_a_private_note_never_reaches_the_applicant(c, box):
    ref = submit(c)
    box.sent.clear()
    assert reject(c, ref, note=PRIVATE).status_code == 200
    (m,) = box.to("jo@acme.com")
    body = text(m) + html(m)
    assert PRIVATE not in body and "INTERNAL" not in body and "competitor" not in body and "A note from our team" not in body
    assert "unable to approve" in text(m) and ref in text(m)


def test_a_shareable_note_is_included_and_is_the_only_extra(c, box):
    ref = submit(c)
    box.sent.clear()
    reject(c, ref, note="We do not serve your region yet.\nPlease apply again in Q3.", note_shareable=True)
    (m,) = box.to("jo@acme.com")
    assert "A note from our team:" in text(m) and "We do not serve your region yet.\nPlease apply again in Q3." in text(m)
    assert "We do not serve your region yet." in html(m) and "white-space:pre-wrap" in html(m)


def test_shareable_without_a_note_adds_no_note_section(c, box):
    ref = submit(c)
    box.sent.clear()
    reject(c, ref, note_shareable=True)
    (m,) = box.to("jo@acme.com")
    assert "A note from our team" not in text(m)


def test_a_note_cannot_inject_html_into_the_message(c, box):
    ref = submit(c)
    box.sent.clear()
    reject(c, ref, note='<script>alert(1)</script><a href="http://evil.test">click</a> & "q"', note_shareable=True)
    (m,) = box.to("jo@acme.com")
    h = html(m)
    assert "<script>" not in h and '<a href="http://evil.test">' not in h and "&lt;script&gt;" in h and "&amp;" in h


# ---------------------------------------------------------------- injection through the applicant's own details
@pytest.mark.parametrize("field,value", [("name", "Jo\nBcc: evil@x.com"), ("name", "Jo\r\nSubject: pwned"), ("role", "CTO\nX-Evil: 1")])
def test_a_line_break_in_a_one_line_field_is_refused_so_it_cannot_reach_a_header(c, box, field, value):
    r = c.post("/api/tenants/onboard", json={**SUB, "contact": {**SUB["contact"], field: value}})
    assert r.status_code == 422 and box.sent == [] and c.get("/api/admin/requests").json() == []


def test_a_line_break_in_the_company_name_is_refused(c, box):
    r = c.post("/api/tenants/onboard", json={"organization": {**SUB["organization"], "company_name": "Acme\nBcc: evil@x.com"}, "contact": SUB["contact"]})
    assert r.status_code == 422 and box.sent == []


def test_html_in_a_name_is_escaped_in_the_html_part(c, box):
    ref = c.post("/api/tenants/onboard", json={"organization": {**SUB["organization"], "company_name": "<b>Acme</b> & Co"},
                                              "contact": {**SUB["contact"], "name": "<i>Jo</i>"}}).json()["request_ref"]
    m = box.to("jo@acme.com")[0]
    assert "<b>Acme</b>" not in html(m) and "&lt;b&gt;Acme&lt;/b&gt; &amp; Co" in html(m) and "<i>Jo</i>" not in html(m)
    assert "<b>Acme</b> & Co" in text(m)                                               # plain text is literal, which is right for text/plain


def test_a_very_long_company_name_keeps_every_subject_short_and_the_reference_visible(c, box):
    ref = c.post("/api/tenants/onboard", json={"organization": {**SUB["organization"], "company_name": "A" * 200}, "contact": SUB["contact"]}).json()["request_ref"]
    assert len(box.sent) == 2                                                          # the ops message and the applicant's
    for m in box.sent:
        assert len(m["Subject"]) <= 120 and ref in m["Subject"], m["Subject"]


def test_the_recipient_is_exactly_one_clean_address(c, box):
    submit(c, "Jo <jo@acme.com>")
    m = box.to("jo@acme.com")[0]
    assert m["To"] == "jo@acme.com" and "," not in m["To"] and m["Cc"] is None and m["Bcc"] is None


def test_the_messages_say_they_are_automatic(c, box):
    submit(c)
    m = box.to("jo@acme.com")[0]
    assert m["Auto-Submitted"] == "auto-generated" and m["X-Auto-Response-Suppress"] == "All"


def test_reply_to_is_set_only_when_configured(tmp_path, box):
    s = Settings(data_dir=str(tmp_path), action_token_secret=ACTION_SECRET, admin_password=ADMIN_PASSWORD, session_secret=SESSION_SECRET, rate_limit_per_minute=1000, mail_from="noreply@x.test", reply_to="help@x.test")
    s.validate()
    cl = TestClient(create_app(s, JsonFileTenantRepository(str(tmp_path))))
    cl.post("/api/tenants/onboard", json=SUB)
    assert box.to("jo@acme.com")[0]["Reply-To"] == "help@x.test"


# ---------------------------------------------------------------- a mail problem never undoes anything
def test_a_failing_mail_server_does_not_fail_the_submission_or_the_decisions(tmp_path, monkeypatch):
    def boom(s, m, tls_context=None):
        raise MailError("SMTPServerDisconnected: gone")
    monkeypatch.setattr(service, "send", boom)
    s = Settings(data_dir=str(tmp_path), action_token_secret=ACTION_SECRET, admin_password=ADMIN_PASSWORD, session_secret=SESSION_SECRET, rate_limit_per_minute=1000)
    s.validate()
    cl = TestClient(create_app(s, JsonFileTenantRepository(str(tmp_path))))
    cl.headers["authorization"] = "Bearer " + cl.post("/api/admin/login", json={"username": "admin", "password": ADMIN_PASSWORD}).json()["token"]
    ref = submit(cl)
    assert cl.get(f"/api/admin/requests/{ref}").json()["status"] == "PENDING_REVIEW"       # stored despite the mail failure
    assert approve(cl, ref).json()["status"] == "APPROVED"
    ref2 = submit(cl, "two@acme.com")
    assert reject(cl, ref2).json()["status"] == "REJECTED"


def test_an_unexpected_error_in_a_builder_is_contained_too(tmp_path, monkeypatch):
    monkeypatch.setattr(service, "build_received", lambda s, t: (_ for _ in ()).throw(RuntimeError("template bug")))
    s = Settings(data_dir=str(tmp_path), action_token_secret=ACTION_SECRET, admin_password=ADMIN_PASSWORD, session_secret=SESSION_SECRET, rate_limit_per_minute=1000)
    s.validate()
    cl = TestClient(create_app(s, JsonFileTenantRepository(str(tmp_path))))
    assert cl.post("/api/tenants/onboard", json=SUB).status_code == 201


def test_the_failure_log_has_the_reference_but_not_the_address_or_content(tmp_path, monkeypatch, caplog):
    monkeypatch.setattr(service, "send", lambda s, m, tls_context=None: (_ for _ in ()).throw(MailError("x")))
    s = Settings(data_dir=str(tmp_path), action_token_secret=ACTION_SECRET, admin_password=ADMIN_PASSWORD, session_secret=SESSION_SECRET, rate_limit_per_minute=1000)
    s.validate()
    cl = TestClient(create_app(s, JsonFileTenantRepository(str(tmp_path))))
    with caplog.at_level("ERROR"):
        cl.post("/api/tenants/onboard", json=SUB)
    logged = " ".join(r.getMessage() for r in caplog.records)
    assert "REQ-0001" in logged and "jo@acme.com" not in logged and "Jo Doe" not in logged


def test_applicant_mail_can_be_switched_off_and_ops_mail_still_goes(tmp_path, box):
    s = Settings(data_dir=str(tmp_path), action_token_secret=ACTION_SECRET, admin_password=ADMIN_PASSWORD, session_secret=SESSION_SECRET, rate_limit_per_minute=1000, applicant_mail=False, ops_email="ops@x.test")
    s.validate()
    cl = TestClient(create_app(s, JsonFileTenantRepository(str(tmp_path))))
    cl.post("/api/tenants/onboard", json=SUB)
    assert box.to("jo@acme.com") == [] and len(box.to("ops@x.test")) == 1


# ---------------------------------------------------------------- exactly once
def test_a_decision_sends_exactly_one_message_even_if_repeated(c, box):
    ref = submit(c)
    approve(c, ref, "acme")
    again = c.post(f"/api/admin/requests/{ref}/decision", json={"action": "APPROVE", "tenant_id": "other"})
    assert again.status_code == 409
    other = reject(c, ref)
    assert other.status_code == 409
    kinds = [m["Subject"].split(" (")[0] for m in box.to("jo@acme.com")]
    assert kinds == ["We received your request", "Your request is approved"]


def test_the_email_link_path_also_sends_one_decision_message(c, box):
    from app.domain import Action
    from app.tokens import TokenService
    ref = submit(c)
    rj = TokenService(ACTION_SECRET, 168).sign(ref, Action.REJECT)
    assert c.post("/api/tenants/decision", json={"token": rj, "action": "REJECT", "note": "no thanks", "note_shareable": True}).status_code == 200
    assert c.post("/api/tenants/decision", json={"token": rj, "action": "REJECT"}).status_code == 409
    assert [m["Subject"].split(" (")[0] for m in box.to("jo@acme.com")] == ["We received your request", "About your request"]


def test_a_refused_approval_sends_no_message(c, box):
    ref = submit(c)
    box.sent.clear()
    assert c.post(f"/api/admin/requests/{ref}/decision", json={"action": "APPROVE"}).status_code == 422       # no tenant id / profile
    assert box.sent == []


# ---------------------------------------------------------------- settings and the real transport
def test_smtp_settings_are_validated():
    strong = dict(action_token_secret=ACTION_SECRET, admin_password=ADMIN_PASSWORD, session_secret=SESSION_SECRET)
    with pytest.raises(RuntimeError, match="SMTP_TLS"):
        Settings(smtp_tls="maybe", **strong).validate()
    with pytest.raises(RuntimeError, match="local test servers"):
        Settings(env="production", smtp_host="h", smtp_tls="none", **strong).validate()
    Settings(smtp_tls="none", **strong).validate()                                           # fine in development


def test_without_smtp_host_it_only_logs_and_never_leaks_the_body(caplog):
    s = Settings()
    from email.message import EmailMessage
    m = EmailMessage()
    m["To"], m["Subject"] = "jo@acme.com", "hello"
    m.set_content("PRIVATE BODY")
    with caplog.at_level("INFO"):
        mailer.send(s, m)
    logged = " ".join(r.getMessage() for r in caplog.records)
    assert "hello" in logged and "PRIVATE BODY" not in logged


def test_the_password_never_appears_in_a_send_error(monkeypatch):
    s = Settings(smtp_host="mail.invalid", smtp_tls="none", smtp_user="u", smtp_pass="s3cr3t-pass")
    class Boom:
        def __init__(self, *a, **k): pass
        def __enter__(self): return self
        def __exit__(self, *a): pass
        def login(self, u, p): raise smtplib.SMTPAuthenticationError(535, b"bad credentials for s3cr3t-pass")
    monkeypatch.setattr(mailer.smtplib, "SMTP", Boom)
    from email.message import EmailMessage
    m = EmailMessage(); m["To"] = "a@b.co"; m.set_content("x")
    with pytest.raises(MailError) as e:
        mailer.send(s, m)
    assert "s3cr3t-pass" not in str(e.value)
