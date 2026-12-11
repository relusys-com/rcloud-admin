# Copyright (c) 2026 ReLU Technologies Private Limited. All rights reserved.
"""Task D1-D5 end to end against a mock of the real engine (D2: mock first, never production)."""
import json
import logging

import pytest
from fastapi.testclient import TestClient

from app import provisioner as prov_mod, service
from app.config import Settings
from app.domain import Status
from app.engine_client import EngineClient
from app.main import create_app
from app.repository import JsonFileTenantRepository
from tests.creds import ACTION_SECRET, ADMIN_PASSWORD, SESSION_SECRET
from tests.mock_engine import MockEngine

PASSWORD = "Zk8Qm2Vx7Lp4Wc9Ba3Tn5Rd1"
SUB = {"organization": {"company_name": "Acme Corp", "official_domain": "acme.com", "data_residency": "IN_AP_SOUTH_1"},
       "contact": {"name": "Asha Rao", "work_email": "asha@acme.com", "role": "CTO", "phone": "9123456780"}}
PROFILE = {"plan": "growth", "sso_provider": "SAML", "db_quota_gb": 25}


class Outbox:
    def __init__(self):
        self.sent = []

    def send(self, s, m, tls_context=None):
        self.sent.append(m)

    def to(self, addr):
        return [m for m in self.sent if m["To"] == addr]

    def subjects(self, addr):
        return [m["Subject"] for m in self.to(addr)]


class Rig:
    def __init__(self, tmp_path, monkeypatch, engine_on=True):
        self.box = Outbox()
        monkeypatch.setattr(service, "send", self.box.send)
        self.eng = MockEngine()
        s = Settings(data_dir=str(tmp_path), action_token_secret=ACTION_SECRET, admin_password=ADMIN_PASSWORD, session_secret=SESSION_SECRET,
                     rate_limit_per_minute=1000, ops_email="ops@x.example.com", mail_from="noreply@x.example.com")
        s.validate()
        self.repo = JsonFileTenantRepository(str(tmp_path))
        client = EngineClient("http://engine.test", http=self.eng.client()) if engine_on else None
        self.app = create_app(s, self.repo, engine=client)
        self.c = TestClient(self.app)
        self.token = self.c.post("/api/admin/login", json={"username": "admin", "password": ADMIN_PASSWORD}).json()["token"]
        self.c.headers["authorization"] = "Bearer " + self.token
        self.eng.token = self.token                       # the engine accepts the operator's own sign-in: the one the portal was given

    def submit(self):
        return self.c.post("/api/tenants/onboard", json=SUB).json()["request_ref"]

    def confirm(self, ref):
        from app.tokens import TokenService
        tok = TokenService(ACTION_SECRET, 168).sign_confirm(ref, "asha@acme.com")
        assert self.c.post("/api/tenants/confirm", json={"token": tok}).status_code == 200

    def approve(self, tid="acme", confirmed=True):
        ref = self.submit()
        if confirmed:                                     # message 3 goes only to a confirmed address (plan 12.6)
            self.confirm(ref)
        self.c.put(f"/api/admin/requests/{ref}/profile", json={"profile": PROFILE})
        r = self.c.post(f"/api/admin/requests/{ref}/decision", json={"action": "APPROVE", "tenant_id": tid, "note": "x"})
        assert r.status_code == 200, r.text
        return ref

    def t(self, ref):
        return self.repo.get_by_ref(ref)

    def provisioner(self):
        return self.c.app.state.svc.provisioner if hasattr(self.c.app.state, "svc") else None


@pytest.fixture
def rig(tmp_path, monkeypatch):
    return Rig(tmp_path, monkeypatch)


def prov(rig):
    """The Provisioner of the running app."""
    import gc
    for o in gc.get_objects():
        if isinstance(o, prov_mod.Provisioner) and o.repo is rig.repo:
            return o
    raise AssertionError("no provisioner")


def ready_notices(rig):
    return [m for m in rig.box.to("asha@acme.com") if "ready" in m["Subject"]]


def alerts(rig):
    return [m for m in rig.box.sent if "ATTENTION" in m["Subject"]]


# ---------------------------------------------------------------- the happy path: the answer is the result
def test_approval_waits_for_the_engine_and_marks_the_request_ready_from_that_one_answer(rig):
    ref = rig.approve()
    t = rig.t(ref)
    assert t.status == Status.READY and t.provisioning.state == "ready" and t.provisioning.ready_at
    assert t.provisioning.steps and all(s.state == "done" for s in t.provisioning.steps.values())
    assert len(rig.eng.posts()) == 1 and len(rig.eng.requests) == 1                       # one create, and nothing else: no read-back, no polling
    assert rig.eng.posts()[0]["body"] == {"id": "acme", "name": "Acme Corp", "admin_email": "asha@acme.com", "db_gb": 25}


def test_the_operators_own_sign_in_is_what_the_engine_receives(rig):
    rig.approve()
    assert rig.eng.posts()[0]["auth"] == f"Bearer {rig.token}"


def test_the_decision_response_already_says_ready(rig):
    ref = rig.submit()
    rig.c.put(f"/api/admin/requests/{ref}/profile", json={"profile": PROFILE})
    r = rig.c.post(f"/api/admin/requests/{ref}/decision", json={"action": "APPROVE", "tenant_id": "acme", "note": "x"})
    assert r.json()["status"] == "READY" and r.json()["provisioning"]["state"] == "ready"


def test_the_applicant_gets_one_plain_ready_notice_with_no_password_or_link(rig):
    ref = rig.approve()
    ready = ready_notices(rig)
    assert len(ready) == 1
    body = ready[0].get_body(("plain",)).get_content()
    assert ref in body and "acme" in body and "does not contain a password or a sign-in link" in body
    assert "MUST-NEVER-BE-COPIED" not in body and "http" not in body.lower()


def test_there_is_no_background_poller_and_no_engine_token_setting(rig):
    import app.main as m
    assert not hasattr(Settings(), "engine_api_token") and not hasattr(Settings(), "engine_poll_seconds")
    assert "poller" not in m.__dict__ and not getattr(rig.app.state, "poller", None)
    assert not hasattr(prov_mod.Provisioner, "poll") and not hasattr(prov_mod.Provisioner, "poll_all")


# ---------------------------------------------------------------- the password
def test_the_engines_one_time_password_is_nowhere_in_what_the_portal_stores_mails_or_logs(rig, caplog, tmp_path):
    with caplog.at_level(logging.DEBUG):
        ref = rig.approve()
    stored = json.dumps(rig.t(ref).model_dump(mode="json"))
    for f in tmp_path.rglob("*"):
        if f.is_file():
            stored += f.read_text(errors="ignore")
    mails = " ".join(m.as_string() for m in rig.box.sent)
    logs = " ".join(r.getMessage() for r in caplog.records)
    api = rig.c.get("/api/admin/requests").text + rig.c.get(f"/api/admin/requests/{ref}").text
    decision_answer = rig.c.post(f"/api/admin/requests/{ref}/provision")                  # a ready request refuses; its text must be clean too
    for blob in (stored, mails, logs, api, decision_answer.text):
        for needle in ("MUST-NEVER-BE-COPIED", "admin-acme", "Shown once", "admin_password"):
            assert needle not in blob
    assert rig.token not in stored + mails + logs + api


def test_the_approval_answer_the_browser_gets_has_no_admin_block(rig):
    ref = rig.submit()
    rig.c.put(f"/api/admin/requests/{ref}/profile", json={"profile": PROFILE})
    r = rig.c.post(f"/api/admin/requests/{ref}/decision", json={"action": "APPROVE", "tenant_id": "acme", "note": "x"})
    assert "MUST-NEVER-BE-COPIED" not in r.text and "admin-acme" not in r.text and '"admin":' not in r.text and "Shown once" not in r.text


def test_a_failed_job_with_a_password_in_its_detail_is_scrubbed_everywhere(rig, caplog):
    rig.eng.leak_password = True
    rig.eng.script = [("fail", "tenant-realm")]
    with caplog.at_level(logging.DEBUG):
        ref = rig.approve()
    t = rig.t(ref)
    assert t.status == Status.APPROVED and t.provisioning.state == "failed"
    blob = json.dumps(t.model_dump(mode="json")) + " ".join(m.as_string() for m in rig.box.sent) + " ".join(r.getMessage() for r in caplog.records)
    blob += rig.c.get("/api/admin/requests").text + rig.c.get(f"/api/admin/requests/{ref}").text
    assert PASSWORD not in blob and "Zk8Qm2" not in blob and "MUST-NEVER-BE-COPIED" not in blob


def test_a_failure_after_the_admin_was_made_tells_the_operator_the_admin_password_must_be_reset(rig):
    rig.eng.script = [("fail", "tenant-realm")]                        # the mock's failure answer carries an admin block, like the real engine's
    ref = rig.approve()
    err = rig.t(ref).provisioning.error
    assert "password must be reset" in err and "boom" in err                    # the engine's own reason is kept (scrubbed), and the reset is flagged


def test_a_failure_with_no_admin_does_not_claim_a_password_reset_is_needed(rig):
    rig.eng.script = [("status", 502)]
    ref = rig.approve()
    assert "reset" not in rig.t(ref).provisioning.error


# ---------------------------------------------------------------- failed and unfinished jobs
def test_a_failed_create_keeps_the_request_approved_and_shows_the_engines_reason(rig):
    rig.eng.script = [("fail", "welcome-mail-hook")]                   # the engine's failure answer is {detail, admin}: it lists no jobs
    ref = rig.approve()
    t = rig.t(ref)
    assert t.status == Status.APPROVED and t.provisioning.state == "failed" and "boom" in t.provisioning.error
    assert ready_notices(rig) == []


def test_a_201_that_lists_a_failed_job_is_named_and_is_not_ready(rig):
    rig.eng._steps = lambda s: {"a": {"state": "done", "detail": None}, "odd-job": {"state": "failed", "detail": "boom"}}
    ref = rig.approve()
    t = rig.t(ref)
    assert t.status == Status.APPROVED and "odd-job" in t.provisioning.error and "boom" in t.provisioning.error


def test_a_201_with_a_job_still_pending_is_not_ready(rig):
    rig.eng._steps = lambda s: {"a": {"state": "done", "detail": None}, "b": {"state": "pending", "detail": None}}
    ref = rig.approve()
    t = rig.t(ref)
    assert t.status == Status.APPROVED and t.provisioning.state == "failed" and "b" in t.provisioning.error and ready_notices(rig) == []


def test_any_job_names_at_all_are_fine_when_all_are_done(rig):
    rig.eng._steps = lambda s: {"whatever": {"state": "done", "detail": None}, "other-thing": {"state": "done", "detail": None}}
    ref = rig.approve()
    assert rig.t(ref).status == Status.READY


def test_pressing_approve_again_after_a_failed_job_finishes_it_and_notifies_once(rig):
    rig.eng.script = [("fail", "tenant-realm")]
    ref = rig.approve()
    assert rig.t(ref).status == Status.APPROVED
    r = rig.c.post(f"/api/admin/requests/{ref}/provision")
    assert r.status_code == 200 and r.json()["status"] == "READY" and r.json()["provisioning"]["state"] == "ready"
    assert "MUST-NEVER-BE-COPIED" not in r.text and len(ready_notices(rig)) == 1
    assert len(rig.eng.posts()) == 2 and rig.eng.posts()[0]["body"] == rig.eng.posts()[1]["body"]


def test_ready_is_one_way_a_later_failed_answer_cannot_move_it_back(rig):
    ref = rig.approve()
    t = rig.t(ref)
    from app.engine_client import EngineResult
    prov(rig)._failed(t.model_copy(update={"status": Status.APPROVED}), EngineResult(ok=False, error="x"), "late failure")
    prov(rig).create(t.model_copy(update={"status": Status.APPROVED}), rig.token)
    assert rig.t(ref).status == Status.READY and rig.t(ref).provisioning.state == "ready"


def test_an_unreachable_engine_never_breaks_the_approval(rig):
    rig.eng.script = ["connect"]
    ref = rig.approve()
    t = rig.t(ref)
    assert t.status == Status.APPROVED and t.provisioning.state == "failed" and "could not be reached" in t.provisioning.error


def test_a_409_says_so_and_keeps_the_request_approved(rig):
    rig.eng.script = [("status", 409)]
    ref = rig.approve()
    t = rig.t(ref)
    assert t.status == Status.APPROVED and "refused" in t.provisioning.error


def test_the_applicant_sees_approved_or_ready_but_never_jobs_or_errors(rig):
    from app.applicant_view import applicant_view
    rig.eng.script = [("status", 502)]
    ref = rig.approve()
    v = applicant_view(rig.t(ref))
    assert v["status"] == "APPROVED" and "provisioning" not in json.dumps(v) and "engine" not in json.dumps(v).lower()
    rig.c.post(f"/api/admin/requests/{ref}/provision")
    v = applicant_view(rig.t(ref))
    assert v["status"] == "READY" and v["tenant_id"] == "acme" and "provisioning" not in json.dumps(v)


# ---------------------------------------------------------------- the operator's sign-in ran out (engine answers 401)
def test_an_expired_sign_in_says_sign_in_again_and_press_approve_and_creates_nothing(rig):
    rig.eng.script = [("status", 401)]
    ref = rig.submit()
    rig.c.put(f"/api/admin/requests/{ref}/profile", json={"profile": PROFILE})
    r = rig.c.post(f"/api/admin/requests/{ref}/decision", json={"action": "APPROVE", "tenant_id": "acme", "note": "x"})
    t = rig.t(ref)
    assert t.status == Status.APPROVED and t.provisioning.state == "failed"
    assert "Please sign in again and press Approve" in t.provisioning.error and rig.eng.tenants == {}
    assert "Please sign in again and press Approve" in r.json()["provisioning"]["error"]
    assert alerts(rig) == []                                            # not an emergency: the operator just presses Approve again


def test_pressing_approve_again_after_an_expired_sign_in_is_safe_and_creates_the_tenant_once(rig):
    rig.eng.script = [("status", 401)]
    ref = rig.approve()
    assert rig.t(ref).status == Status.APPROVED
    r = rig.c.post(f"/api/admin/requests/{ref}/provision")
    assert r.json()["status"] == "READY" and len(rig.eng.tenants) == 1 and len(ready_notices(rig)) == 1


def test_a_real_engine_refusal_of_a_stale_token_is_handled_the_same_way(rig):
    rig.eng.token = "some-other-token-than-the-one-the-operator-holds"
    ref = rig.approve()
    t = rig.t(ref)
    assert t.status == Status.APPROVED and "Please sign in again and press Approve" in t.provisioning.error


def test_the_operators_token_is_never_stored_logged_or_mailed(rig, caplog, tmp_path):
    rig.eng.script = [("status", 502), ("fail", "provision")]
    with caplog.at_level(logging.DEBUG):
        ref = rig.approve()
        rig.c.post(f"/api/admin/requests/{ref}/provision")
    blob = json.dumps(rig.t(ref).model_dump(mode="json")) + " ".join(m.as_string() for m in rig.box.sent)
    blob += " ".join(r.getMessage() for r in caplog.records)
    for f in tmp_path.rglob("*"):
        if f.is_file():
            blob += f.read_text(errors="ignore")
    stored_only = json.dumps(rig.t(ref).model_dump(mode="json")) + "".join(f.read_text(errors="ignore") for f in tmp_path.rglob("*.json"))
    assert rig.token not in stored_only
    assert rig.token not in " ".join(m.as_string() for m in rig.box.sent) and rig.token not in " ".join(r.getMessage() for r in caplog.records)


def test_the_provisioner_holds_no_copy_of_the_operators_token(rig):
    rig.approve()
    p = prov(rig)
    assert rig.token not in repr(vars(p)) and rig.token not in repr(vars(p.client)) and rig.token not in repr(vars(p.client._http))


# ---------------------------------------------------------------- the retry route
def test_the_retry_needs_an_operator_and_refuses_a_ready_or_unapproved_request(rig):
    ref = rig.approve()
    assert rig.c.post(f"/api/admin/requests/{ref}/provision").status_code == 409                        # already ready
    from fastapi.testclient import TestClient as TC
    assert TC(rig.app).post(f"/api/admin/requests/{ref}/provision").status_code == 401
    pending = rig.submit()
    assert rig.c.post(f"/api/admin/requests/{pending}/provision").status_code == 409
    assert rig.c.post("/api/admin/requests/REQ-9999/provision").status_code == 404


def test_without_an_engine_configured_approval_is_unchanged_and_retry_says_why(tmp_path, monkeypatch):
    r = Rig(tmp_path, monkeypatch, engine_on=False)
    ref = r.approve()
    assert r.t(ref).status == Status.APPROVED and r.t(ref).provisioning is None and r.eng.requests == []
    assert r.c.post(f"/api/admin/requests/{ref}/provision").status_code == 409


def test_a_ready_request_cannot_be_decided_again(rig):
    ref = rig.approve()
    r = rig.c.post(f"/api/admin/requests/{ref}/decision", json={"action": "REJECT", "note": "x"})
    assert r.status_code == 409 and rig.t(ref).status == Status.READY


def test_updating_a_request_does_not_undo_provisioning(rig):
    ref = rig.approve()
    stale = rig.t(ref).model_copy(update={"status": Status.APPROVED, "provisioning": None})
    rig.repo.update(stale)
    after = rig.t(ref)
    assert after.status == Status.READY and after.provisioning and after.provisioning.state == "ready"


def test_record_provisioning_refuses_a_request_that_is_not_approved(rig):
    ref = rig.submit()
    from app.domain import Provisioning
    assert rig.repo.record_provisioning(ref, Provisioning(state="failed").model_dump(mode="json")) is None


# ---------------------------------------------------------------- message 3
def test_message_3_goes_only_to_an_address_the_applicant_confirmed(rig):
    """Plan 12.6: 'Message 3 goes only to a verified address.' The request still becomes READY."""
    ref = rig.approve(confirmed=False)
    assert rig.t(ref).status == Status.READY and rig.t(ref).email_verified_at is None
    assert ready_notices(rig) == []


def test_message_3_is_sent_once_when_the_address_was_confirmed(rig):
    ref = rig.approve()
    assert rig.t(ref).status == Status.READY and len(ready_notices(rig)) == 1


def test_a_broken_ready_mailbox_does_not_break_provisioning(rig, monkeypatch):
    def boom(s, m, tls_context=None):
        if "ready" in m["Subject"]:
            raise RuntimeError("smtp down")
        rig.box.sent.append(m)
    monkeypatch.setattr(service, "send", boom)
    ref = rig.approve()
    assert rig.t(ref).status == Status.READY


# ---------------------------------------------------------------- settings
def _s(**kw):
    base = dict(action_token_secret=ACTION_SECRET, admin_password=ADMIN_PASSWORD, session_secret=SESSION_SECRET)
    return Settings(**{**base, **kw})


def test_the_engine_address_alone_is_enough_and_there_is_no_token_setting(monkeypatch):
    monkeypatch.setenv("ENGINE_API_TOKEN", "x" * 40)                              # an old deployment value is simply ignored
    s = _s(engine_api_url="https://engine.example")
    from app.config import _check_engine_api
    assert _check_engine_api(s) == []
    assert not hasattr(s, "engine_api_token")


@pytest.mark.parametrize("url,bad", [("https://engine.example", False), ("http://localhost:8100", False), ("http://engine.example", True),
                                     ("ftp://engine.example", True), ("https://u:p@engine.example", True)])
def test_the_engine_address_must_be_https_except_for_localhost(url, bad):
    from app.config import _check_engine_api
    assert bool(_check_engine_api(_s(engine_api_url=url))) is bad


@pytest.mark.parametrize("secs,bad", [(59, True), (60, False), (2100, False), (7200, False), (7201, True)])
def test_the_create_wait_is_bounded(secs, bad):
    from app.config import _check_engine_api
    assert bool(_check_engine_api(_s(engine_api_url="https://engine.example", engine_create_timeout_seconds=secs))) is bad


def test_the_wait_setting_reaches_the_client(tmp_path):
    from app.service import TenantService
    s = _s(data_dir=str(tmp_path), engine_api_url="https://engine.example", engine_create_timeout_seconds=900)
    svc = TenantService(JsonFileTenantRepository(str(tmp_path)), None, s)
    assert svc.provisioner.client._create_timeout == 900


# ---------------------------------------------------------------- reading a tenant when an operator opens a request
def test_opening_a_request_reads_the_tenant_with_that_operators_sign_in(rig):
    ref = rig.approve()
    rig.eng.requests.clear()
    r = rig.c.get(f"/api/admin/requests/{ref}/engine-progress")
    assert r.status_code == 200 and r.json()["available"] and r.json()["ok"] and r.json()["steps"]
    assert [g["auth"] for g in rig.eng.gets()] == [f"Bearer {rig.token}"] and rig.eng.posts() == []
    assert "MUST-NEVER-BE-COPIED" not in r.text and r.headers["cache-control"] == "no-store"


def test_nothing_reads_the_engine_unless_an_operator_asks(rig):
    rig.approve()
    assert rig.eng.gets() == []


def test_the_progress_read_needs_an_operator_and_an_engine(rig, tmp_path, monkeypatch):
    ref = rig.approve()
    from fastapi.testclient import TestClient as TC
    assert TC(rig.app).get(f"/api/admin/requests/{ref}/engine-progress").status_code == 401
    off = Rig(tmp_path / "off", monkeypatch, engine_on=False) if (tmp_path / "off").mkdir() is None else None
    ref2 = off.approve()
    assert off.c.get(f"/api/admin/requests/{ref2}/engine-progress").json() == {"available": False}


def test_a_lost_create_answer_is_picked_up_when_the_operator_opens_the_request(rig):
    rig.eng.script = ["timeout"]
    ref = rig.approve()
    assert rig.t(ref).status == Status.APPROVED
    rig.eng.tenants["acme"] = {"name": "Acme Corp", "admin_email": "asha@acme.com", "db_gb": 25, "steps": {"a": {"state": "done", "detail": None}}}
    r = rig.c.get(f"/api/admin/requests/{ref}/engine-progress")
    assert r.json()["status"] == "READY" and rig.t(ref).status == Status.READY and len(ready_notices(rig)) == 1
    rig.c.get(f"/api/admin/requests/{ref}/engine-progress")
    assert len(ready_notices(rig)) == 1


def test_an_unfinished_tenant_stays_approved_when_read(rig):
    rig.eng.script = ["timeout"]
    ref = rig.approve()
    rig.eng.tenants["acme"] = {"name": "x", "admin_email": "a@b.example.com", "db_gb": 1, "steps": {"a": {"state": "done", "detail": None}, "b": {"state": "pending", "detail": None}}}
    assert rig.c.get(f"/api/admin/requests/{ref}/engine-progress").json()["status"] == "APPROVED"


def test_a_missing_tenant_and_an_expired_sign_in_are_reported_not_raised(rig):
    ref = rig.approve()
    rig.eng.tenants.clear()
    j = rig.c.get(f"/api/admin/requests/{ref}/engine-progress").json()
    assert j["ok"] is False and "no record" in j["error"]
    rig.eng.token = "another-token-so-the-engine-answers-401"
    j = rig.c.get(f"/api/admin/requests/{ref}/engine-progress").json()
    assert j["ok"] is False and j["sign_in_expired"] is True


# ---------------------------------------------------------------- the console address in the ready email
def _ready_mail(tmp_path, monkeypatch, console):
    r = Rig(tmp_path, monkeypatch)
    r.app.state  # the rig builds its own settings: rebuild the message directly from a settings object instead
    from app.applicant_mail import build_ready
    ref = r.approve()
    s = _s(data_dir=str(tmp_path), console_url=console, mail_from="noreply@x.example.com")
    return build_ready(s, r.t(ref))


def test_the_ready_email_carries_the_console_address_and_no_password(tmp_path, monkeypatch):
    m = _ready_mail(tmp_path, monkeypatch, "https://web.p.relucloud.in")
    text = m.get_body(("plain",)).get_content()
    html = m.get_body(("html",)).get_content()
    assert "Sign in here: https://web.p.relucloud.in" in text and "href='https://web.p.relucloud.in'" in html
    assert "acme" in text and "separate message" in text and "does not contain a password" in text
    for blob in (text, html, m.as_string()):
        assert "MUST-NEVER-BE-COPIED" not in blob and "admin-acme" not in blob


def test_without_a_console_address_the_ready_email_has_no_link(tmp_path, monkeypatch):
    m = _ready_mail(tmp_path, monkeypatch, "")
    assert "http" not in m.as_string().lower() and "sign-in link" in m.get_body(("plain",)).get_content()


@pytest.mark.parametrize("url,bad", [("https://web.p.relucloud.in", False), ("http://localhost:5300", False), ("http://web.example", True),
                                     ("https://web.example/path", True), ("https://u:p@web.example", True), ("javascript:alert(1)", True),
                                     ("https://web.example?x=1", True), ("ftp://web.example", True)])
def test_the_console_address_must_be_a_plain_https_address(url, bad):
    from app.config import _check_console_url
    assert bool(_check_console_url(_s(console_url=url))) is bad


def test_the_console_address_is_escaped_in_the_html(tmp_path, monkeypatch):
    from app.applicant_mail import build_ready
    r = Rig(tmp_path, monkeypatch)
    ref = r.approve()
    m = build_ready(_s(data_dir=str(tmp_path), console_url="https://web.example\"><script>x</script>", mail_from="noreply@x.example.com"), r.t(ref))
    assert "<script>" not in m.get_body(("html",)).get_content()
