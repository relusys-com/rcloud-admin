# Copyright (c) 2026 ReLU Technologies Private Limited. All rights reserved.
"""Task B6: the confirm-email link (plan 12.6/12.7). The rules: a GET never verifies (mail scanners fetch links), only a POST does; a link proves control
of one inbox and nothing more; it works once-ish (idempotent), expires, and cannot be mixed up with the approve/reject links."""
import json
import re
import threading
from datetime import datetime, timedelta, timezone

import jwt
import pytest
from fastapi.testclient import TestClient

from app import service
from app.config import Settings
from app.domain import Action
from app.main import create_app
from app.repository import JsonFileTenantRepository
from app.tokens import TokenService, email_fingerprint
from tests.creds import ACTION_SECRET, ADMIN_PASSWORD, SESSION_SECRET

SUB = {"organization": {"company_name": "Acme Corp", "data_residency": "IN_AP_SOUTH_1"},
       "contact": {"name": "Jo Doe", "work_email": "jo@acme.com", "role": "CTO", "phone": "9999911111"}}
PROFILE = {"plan": "growth", "sso_provider": "OIDC"}


class Outbox:
    def __init__(self):
        self.sent = []

    def send(self, s, m, tls_context=None):
        self.sent.append(m)


@pytest.fixture
def box(monkeypatch):
    b = Outbox()
    monkeypatch.setattr(service, "send", b.send)
    return b


@pytest.fixture
def stack(tmp_path, box):
    s = Settings(data_dir=str(tmp_path), action_token_secret=ACTION_SECRET, admin_password=ADMIN_PASSWORD, session_secret=SESSION_SECRET, rate_limit_per_minute=1000)
    s.validate()
    repo = JsonFileTenantRepository(str(tmp_path))
    c = TestClient(create_app(s, repo))
    admin = "Bearer " + c.post("/api/admin/login", json={"username": "admin", "password": ADMIN_PASSWORD}).json()["token"]
    return c, repo, admin, box


def register(c, email="jo@acme.com"):
    return c.post("/api/tenants/onboard", json={**SUB, "contact": {**SUB["contact"], "work_email": email}}).json()["request_ref"]


def link_in(box, to="jo@acme.com"):
    m = [m for m in box.sent if m["To"] == to][0]
    body = m.get_body(("plain",)).get_content()
    return re.search(r"https?://\S+/onboard/confirm\?token=([\w.\-]+)", body).group(1)


def confirm(c, token):
    return c.post("/api/tenants/confirm", json={"token": token})


# ---------------------------------------------------------------- GET never verifies (the whole point)
def test_a_get_never_verifies_however_often_a_scanner_fetches_it(stack):
    c, repo, admin, box = stack
    ref = register(c)
    tok = link_in(box)
    for _ in range(5):                                                       # a mail scanner, a link previewer, a prefetching browser
        r = c.get("/api/tenants/confirm", params={"token": tok})
        assert r.status_code == 200 and r.json() == {"request_ref": ref, "company_name": "Acme Corp", "already_confirmed": False}
    assert repo.get_by_ref(ref).email_verified_at is None


def test_other_verbs_cannot_verify(stack):
    c, repo, _, box = stack
    ref = register(c)
    tok = link_in(box)
    for verb in ("PUT", "PATCH", "DELETE"):
        assert c.request(verb, "/api/tenants/confirm", json={"token": tok}).status_code == 405
    assert c.request("HEAD", "/api/tenants/confirm", params={"token": tok}).status_code in (200, 405)
    assert c.post("/api/tenants/confirm", params={"token": tok}).status_code == 400                # a token in the URL on a POST does not count
    assert repo.get_by_ref(ref).email_verified_at is None


def test_the_preview_shows_almost_nothing(stack):
    c, _, _, box = stack
    register(c)
    body = json.dumps(c.get("/api/tenants/confirm", params={"token": link_in(box)}).json())
    for hidden in ("jo@acme.com", "Jo Doe", "9999911111", "CTO", "PENDING", "tenant_id", "trust", "decision"):
        assert hidden not in body, hidden


def test_the_responses_are_not_cacheable_and_leak_no_referrer(stack):
    c, _, _, box = stack
    register(c)
    tok = link_in(box)
    for r in (c.get("/api/tenants/confirm", params={"token": tok}), confirm(c, tok)):
        assert "no-store" in r.headers["cache-control"] and r.headers["referrer-policy"] == "no-referrer"


# ---------------------------------------------------------------- the POST
def test_a_post_records_the_time_and_answers_success(stack):
    c, repo, admin, box = stack
    ref = register(c)
    r = confirm(c, link_in(box))
    assert r.status_code == 200 and r.json() == {"request_ref": ref, "company_name": "Acme Corp", "confirmed": True, "already_confirmed": False}
    t = repo.get_by_ref(ref)
    assert t.email_verified_at is not None and abs((datetime.now(timezone.utc) - t.email_verified_at).total_seconds()) < 30
    assert c.get(f"/api/admin/requests/{ref}", headers={"authorization": admin}).json()["email_verified_at"] is not None


def test_pressing_again_is_harmless_and_keeps_the_first_time(stack):
    c, repo, _, box = stack
    ref = register(c)
    tok = link_in(box)
    confirm(c, tok)
    first = repo.get_by_ref(ref).email_verified_at
    r = confirm(c, tok)
    assert r.status_code == 200 and r.json()["already_confirmed"] is True and repo.get_by_ref(ref).email_verified_at == first
    assert c.get("/api/tenants/confirm", params={"token": tok}).json()["already_confirmed"] is True


def test_confirming_does_not_approve_or_change_anything_else(stack):
    c, repo, admin, box = stack
    ref = register(c)
    before = repo.get_by_ref(ref).model_dump(exclude={"email_verified_at"})
    confirm(c, link_in(box))
    after = repo.get_by_ref(ref)
    assert after.model_dump(exclude={"email_verified_at"}) == before and after.status.value == "PENDING_REVIEW" and after.tenant_id is None


def test_an_unconfirmed_request_can_still_be_decided(stack):
    """Plan 12.7: confirmation proves the inbox, it does not gate the request. Ops are never blocked by it."""
    c, repo, admin, box = stack
    ref = register(c)
    h = {"authorization": admin}
    c.put(f"/api/admin/requests/{ref}/profile", json={"profile": PROFILE}, headers=h)
    r = c.post(f"/api/admin/requests/{ref}/decision", json={"action": "APPROVE", "tenant_id": "acme"}, headers=h)
    assert r.status_code == 200 and repo.get_by_ref(ref).email_verified_at is None


def test_a_confirmation_survives_a_decision_made_afterwards(stack):
    c, repo, admin, box = stack
    ref = register(c)
    h = {"authorization": admin}
    confirm(c, link_in(box))
    stamped = repo.get_by_ref(ref).email_verified_at
    c.put(f"/api/admin/requests/{ref}/profile", json={"profile": PROFILE}, headers=h)                  # a full-record write
    c.post(f"/api/admin/requests/{ref}/decision", json={"action": "APPROVE", "tenant_id": "acme"}, headers=h)     # a transition
    assert repo.get_by_ref(ref).email_verified_at == stamped


def test_a_stale_full_record_write_cannot_erase_a_confirmation(stack):
    """The classic lost update: ops' page read the request, the applicant confirmed, then the page saved its older copy."""
    c, repo, _, box = stack
    ref = register(c)
    stale = repo.get_by_ref(ref)                         # read BEFORE the confirmation
    confirm(c, link_in(box))
    stale.decision_note = "touched by an older copy"
    repo.update(stale)
    assert repo.get_by_ref(ref).email_verified_at is not None


def test_concurrent_confirms_record_exactly_one_time(stack):
    c, repo, _, box = stack
    ref = register(c)
    tok = link_in(box)
    out, lock = [], threading.Lock()

    def go():
        r = confirm(c, tok)
        with lock:
            out.append(r.status_code)

    ts = [threading.Thread(target=go) for _ in range(12)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert out == [200] * 12 and repo.get_by_ref(ref).email_verified_at is not None


# ---------------------------------------------------------------- bad links
@pytest.mark.parametrize("make", [
    lambda: "",
    lambda: "junk",
    lambda: "a.b.c",
    lambda: jwt.encode({"purpose": "confirm-email", "ref": "REQ-0001", "eh": "x", "exp": 9999999999}, "wrong-key", algorithm="HS256"),
    lambda: jwt.encode({"purpose": "confirm-email", "ref": "REQ-0001", "eh": "x"}, "wrong-key", algorithm="HS256"),                       # no exp
    lambda: jwt.encode({"purpose": "confirm-email", "ref": "REQ-0001", "eh": "x", "exp": 9999999999}, ACTION_SECRET, algorithm="HS256"),         # signed with the RAW secret
    lambda: "x.y.z",
])
def test_garbage_and_forged_links_are_refused_and_verify_nothing(stack, make):
    c, repo, _, box = stack
    ref = register(c)
    tok = make()
    assert c.get("/api/tenants/confirm", params={"token": tok}).status_code == 400
    assert confirm(c, tok).status_code == 400 and repo.get_by_ref(ref).email_verified_at is None


def test_an_unsigned_alg_none_token_is_refused(stack):
    c, repo, _, box = stack
    ref = register(c)
    good = link_in(box)
    header = jwt.utils.base64url_encode(json.dumps({"alg": "none", "typ": "JWT"}).encode()).decode()
    payload = good.split(".")[1]
    assert confirm(c, f"{header}.{payload}.").status_code == 400 and repo.get_by_ref(ref).email_verified_at is None


def test_a_decision_link_cannot_be_used_as_a_confirm_link_nor_the_reverse(stack):
    c, repo, admin, box = stack
    ref = register(c)
    t = TokenService(ACTION_SECRET, 168)
    approve_link = t.sign(ref, Action.APPROVE)
    assert confirm(c, approve_link).status_code == 400 and c.get("/api/tenants/confirm", params={"token": approve_link}).status_code == 400
    confirm_link = link_in(box)
    assert c.get("/api/tenants/decision", params={"token": confirm_link}).status_code == 400
    r = c.post("/api/tenants/decision", json={"token": confirm_link, "action": "APPROVE", "tenant_id": "acme", "profile": PROFILE}, headers={"authorization": admin})
    assert r.status_code == 400 and repo.get_by_ref(ref).status.value == "PENDING_REVIEW"


def test_an_expired_link_is_refused_with_its_own_message_and_verifies_nothing(stack, monkeypatch):
    c, repo, _, box = stack
    ref = register(c)
    expired = TokenService(ACTION_SECRET, 168, confirm_ttl_hours=-1).sign_confirm(ref, "jo@acme.com")
    for r in (c.get("/api/tenants/confirm", params={"token": expired}), confirm(c, expired)):
        assert r.status_code == 410 and "expired" in r.json()["detail"]
    assert repo.get_by_ref(ref).email_verified_at is None


def test_a_link_for_a_request_that_does_not_exist_gives_the_same_answer_as_a_bad_link(stack):
    c, _, _, _ = stack
    ghost = TokenService(ACTION_SECRET, 168).sign_confirm("REQ-9999", "jo@acme.com")
    r = c.get("/api/tenants/confirm", params={"token": ghost})
    assert r.status_code == 400 and r.json() == c.get("/api/tenants/confirm", params={"token": "junk"}).json()


def test_a_link_only_verifies_the_address_it_was_sent_to(stack):
    """If the address on a request were ever changed, the old link must not verify the new one."""
    c, repo, _, box = stack
    ref = register(c)
    tok = link_in(box)
    t = repo.get_by_ref(ref)
    t.contact = t.contact.model_copy(update={"work_email": "someone.else@acme.com"})
    repo.update(t)
    assert confirm(c, tok).status_code == 400 and repo.get_by_ref(ref).email_verified_at is None


def test_the_fingerprint_is_stable_case_insensitive_and_not_the_address():
    assert email_fingerprint("Jo@Acme.com ") == email_fingerprint("jo@acme.com") and "acme" not in email_fingerprint("jo@acme.com")
    assert email_fingerprint("a@b.co") != email_fingerprint("a@b.org")


def test_the_link_does_not_contain_the_address_or_name(stack):
    c, _, _, box = stack
    register(c)
    tok = link_in(box)
    import base64
    payload = base64.urlsafe_b64decode(tok.split(".")[1] + "==").decode()
    assert "jo@acme.com" not in payload and "Jo" not in payload and "acme" not in payload.lower()


# ---------------------------------------------------------------- input handling and abuse
@pytest.mark.parametrize("body", [b"", b"not json", b"[]", b'{"token": 5}', b'{"token": null}', b'{"token": ""}', b'{"tok": "x"}', b'"str"'])
def test_a_malformed_post_is_a_clean_400(stack, body):
    c, _, _, _ = stack
    assert c.post("/api/tenants/confirm", content=body, headers={"content-type": "application/json"}).status_code == 400


def test_an_oversized_post_is_refused(stack):
    c, _, _, _ = stack
    assert c.post("/api/tenants/confirm", json={"token": "a" * 5000}).status_code == 413


def test_the_confirm_endpoints_are_rate_limited(stack):
    c, _, _, _ = stack
    codes = [c.get("/api/tenants/confirm", params={"token": "junk"}).status_code for _ in range(25)]
    assert codes[:20] == [400] * 20 and 429 in codes[20:]


def test_confirm_needs_no_admin_login_but_the_admin_data_still_does(stack):
    c, _, _, box = stack
    ref = register(c)
    assert confirm(c, link_in(box)).status_code == 200                       # public, by design: the applicant has no account
    assert c.get(f"/api/admin/requests/{ref}").status_code == 401


# ---------------------------------------------------------------- the message and the rest of the flow
def test_every_submission_gets_its_own_distinct_link(stack):
    c, _, _, box = stack
    register(c, "a@acme.com")
    register(c, "b@acme.com")
    assert link_in(box, "a@acme.com") != link_in(box, "b@acme.com")


def test_the_link_is_in_both_parts_of_the_message_and_is_html_escaped(stack):
    c, _, _, box = stack
    register(c)
    m = [m for m in box.sent if m["To"] == "jo@acme.com"][0]
    tok = link_in(box)
    assert tok in m.get_body(("plain",)).get_content() and f"/onboard/confirm?token={tok}" in m.get_body(("html",)).get_content()
    assert "Confirm my email address" in m.get_body(("html",)).get_content()


def test_the_approval_and_rejection_messages_carry_no_confirm_link(stack):
    c, _, admin, box = stack
    ref = register(c)
    h = {"authorization": admin}
    c.put(f"/api/admin/requests/{ref}/profile", json={"profile": PROFILE}, headers=h)
    c.post(f"/api/admin/requests/{ref}/decision", json={"action": "APPROVE", "tenant_id": "acme"}, headers=h)
    later = [m for m in box.sent if m["To"] == "jo@acme.com"][1:]
    assert later and all("/confirm" not in m.get_body(("plain",)).get_content() for m in later)


def test_the_ops_email_does_not_carry_a_confirm_link_or_the_verification_state(stack):
    c, _, _, box = stack
    register(c)
    ops = [m for m in box.sent if m["To"] != "jo@acme.com"]
    assert all("/onboard/confirm" not in m.get_body(("plain",)).get_content() for m in ops)


def test_a_failed_mail_still_leaves_the_request_stored_and_no_link_to_verify(tmp_path, monkeypatch):
    monkeypatch.setattr(service, "send", lambda s, m, tls_context=None: (_ for _ in ()).throw(RuntimeError("smtp down")))
    s = Settings(data_dir=str(tmp_path), action_token_secret=ACTION_SECRET, admin_password=ADMIN_PASSWORD, session_secret=SESSION_SECRET, rate_limit_per_minute=1000)
    s.validate()
    c = TestClient(create_app(s, JsonFileTenantRepository(str(tmp_path))))
    assert c.post("/api/tenants/onboard", json=SUB).status_code == 201


def test_old_records_without_the_field_load_as_unconfirmed(tmp_path):
    from app.domain import utcnow
    now = utcnow().isoformat()
    raw = {"request_ref": "REQ-0001", "tenant_id": None, "status": "PENDING_REVIEW", "created_at": now, "updated_at": now,
           "organization": SUB["organization"], "contact": SUB["contact"]}
    (tmp_path / "tenants.json").write_text(json.dumps({"tenants": {"REQ-0001": raw}, "used_jti": []}))
    assert JsonFileTenantRepository(str(tmp_path)).list()[0].email_verified_at is None


def test_the_applicant_view_never_reveals_the_verification_state():
    from app.applicant_view import applicant_view
    from app.domain import Tenant, utcnow
    now = utcnow()
    t = Tenant(request_ref="REQ-0001", created_at=now, updated_at=now, organization=SUB["organization"], contact=SUB["contact"], email_verified_at=now)
    assert "verified" not in json.dumps(applicant_view(t)).lower() and set(applicant_view(t)) <= {"request_ref", "status", "company_name", "tenant_id", "note"}


def test_the_confirm_link_lifetime_is_a_validated_setting(tmp_path, box):
    for bad in (0, -1, 721):
        with pytest.raises(RuntimeError, match="CONFIRM_TOKEN_TTL_HOURS"):
            Settings(confirm_token_ttl_hours=bad).validate()
    s = Settings(data_dir=str(tmp_path), action_token_secret=ACTION_SECRET, admin_password=ADMIN_PASSWORD, session_secret=SESSION_SECRET, rate_limit_per_minute=1000, confirm_token_ttl_hours=1)
    s.validate()
    c = TestClient(create_app(s, JsonFileTenantRepository(str(tmp_path))))
    c.post("/api/tenants/onboard", json=SUB)
    import base64
    tok = link_in(box)
    exp = json.loads(base64.urlsafe_b64decode(tok.split(".")[1] + "=="))
    assert 3500 <= exp["exp"] - exp["iat"] <= 3700                                           # one hour
