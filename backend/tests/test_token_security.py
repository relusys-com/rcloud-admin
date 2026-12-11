# Copyright (c) 2026 ReLU Technologies Private Limited. All rights reserved.
"""Task E2: the emailed approve / reject / confirm links. Expiry, tampering, replay and double decisions, against the real API (and the real Postgres
store when TEST_DATABASE_URL is set). A link is a bearer credential for a one-way decision, so every way of misusing one must fail closed."""
import base64
import json
import threading
import time
import uuid

import jwt
import pytest
from fastapi.testclient import TestClient

from app.domain import Action, Status, utcnow
from app.tokens import TokenService
from tests.creds import ACTION_SECRET
from tests.mock_engine import MockEngine
from tests.test_engine_provisioning import PROFILE, Rig, SUB

SLUG = "acme"


@pytest.fixture
def rig(tmp_path, monkeypatch):
    return Rig(tmp_path, monkeypatch)


def links(ref, ttl=168):
    ts = TokenService(ACTION_SECRET, ttl)
    return ts.sign(ref, Action.APPROVE), ts.sign(ref, Action.REJECT)


def forge(claims: dict, secret=ACTION_SECRET, alg="HS256"):
    return jwt.encode(claims, secret, algorithm=alg)


def claims_for(ref, action="APPROVE", exp_in=3600, **over):
    now = int(utcnow().timestamp())
    c = {"tenant_id": ref, "action": action, "jti": uuid.uuid4().hex, "iat": now, "exp": now + exp_in}
    c.update(over)
    return {k: v for k, v in c.items() if v is not None}


def approve_body(tok, **o):
    return {"token": tok, "action": "APPROVE", "profile": PROFILE, "tenant_id": SLUG, **o}


def put_decision(rig, body):
    return rig.c.post("/api/tenants/decision", json=body)


def unchanged(rig, ref):
    t = rig.t(ref)
    return t.status == Status.PENDING_REVIEW and t.tenant_id is None and t.decided_at is None


# ================================================================ expiry
def test_a_link_works_before_it_expires_and_not_after(rig):
    ref = rig.submit()
    live = forge(claims_for(ref, exp_in=2))
    assert rig.c.get("/api/tenants/decision", params={"token": live}).status_code == 200
    time.sleep(2.3)
    for call in (lambda: rig.c.get("/api/tenants/decision", params={"token": live}), lambda: put_decision(rig, approve_body(live))):
        r = call()
        assert r.status_code == 400 and "expired" in r.text
    assert unchanged(rig, ref)


@pytest.mark.parametrize("action", ["APPROVE", "REJECT"])
def test_an_expired_link_cannot_decide(rig, action):
    ref = rig.submit()
    old = forge(claims_for(ref, action, exp_in=-5))
    body = approve_body(old) if action == "APPROVE" else {"token": old, "action": "REJECT"}
    assert put_decision(rig, body).status_code == 400 and unchanged(rig, ref)


def test_the_configured_lifetime_is_what_is_signed(rig):
    ref = rig.submit()
    ap, _ = links(ref, ttl=1)
    exp = jwt.decode(ap, ACTION_SECRET, algorithms=["HS256"])["exp"]
    assert 3500 < exp - int(utcnow().timestamp()) <= 3600
    assert jwt.decode(links(ref, ttl=168)[0], ACTION_SECRET, algorithms=["HS256"])["exp"] > exp


def test_an_expired_confirm_link_does_not_confirm(rig):
    ref = rig.submit()
    ts = TokenService(ACTION_SECRET, 168, confirm_ttl_hours=-1)
    tok = ts.sign_confirm(ref, "asha@acme.com")
    assert rig.c.post("/api/tenants/confirm", json={"token": tok}).status_code in (400, 410)
    assert rig.t(ref).email_verified_at is None


def test_a_token_with_no_expiry_is_refused(rig):
    ref = rig.submit()
    tok = forge(claims_for(ref, exp=None))
    assert put_decision(rig, approve_body(tok)).status_code == 400 and unchanged(rig, ref)


# ================================================================ tampering
def test_a_flipped_signature_or_payload_is_refused(rig):
    ref = rig.submit()
    ap, rj = links(ref)
    head, payload, sig = ap.split(".")
    other = rj.split(".")[1]                                            # a valid REJECT payload under the APPROVE signature
    bad_sig = sig[:-2] + ("AA" if not sig.endswith("AA") else "BB")
    for tok in (f"{head}.{other}.{sig}", f"{head}.{payload}.{bad_sig}", f"{head}.{payload}.", f"{head}.{payload}", ap + "x", ap[1:], "." + ap):
        assert rig.c.get("/api/tenants/decision", params={"token": tok}).status_code == 400, tok
        assert put_decision(rig, approve_body(tok)).status_code == 400
    assert unchanged(rig, ref)


def test_a_token_signed_with_another_secret_is_refused(rig):
    ref = rig.submit()
    tok = forge(claims_for(ref), secret="some-other-secret-that-is-long-enough-0123456789")
    assert put_decision(rig, approve_body(tok)).status_code == 400 and unchanged(rig, ref)


def _b64(d):
    return base64.urlsafe_b64encode(json.dumps(d).encode()).rstrip(b"=").decode()


def test_alg_none_and_other_algorithms_are_refused(rig):
    ref = rig.submit()
    c = claims_for(ref)
    none_tok = f"{_b64({'alg': 'none', 'typ': 'JWT'})}.{_b64(c)}."
    hs512 = forge(c, alg="HS512")
    hs384 = forge(c, alg="HS384")
    for tok in (none_tok, hs512, hs384, f"{_b64({'alg': 'none'})}.{_b64(c)}.{'A' * 43}"):
        assert put_decision(rig, approve_body(tok)).status_code == 400, tok[:30]
    assert unchanged(rig, ref)


def test_an_rs256_header_cannot_be_used_to_confuse_the_key(rig):
    ref = rig.submit()
    c = claims_for(ref)
    tok = f"{_b64({'alg': 'RS256', 'typ': 'JWT'})}.{_b64(c)}.{'A' * 342}"
    assert put_decision(rig, approve_body(tok)).status_code == 400 and unchanged(rig, ref)


@pytest.mark.parametrize("drop", ["jti", "action", "tenant_id", "exp"])
def test_a_token_missing_a_required_claim_is_refused(rig, drop):
    ref = rig.submit()
    tok = forge(claims_for(ref, **{drop: None}))
    assert put_decision(rig, approve_body(tok)).status_code == 400 and unchanged(rig, ref)


@pytest.mark.parametrize("action", ["DELETE", "approve", "", "APPROVE ", "ADMIN", None])
def test_a_token_with_an_unknown_action_is_refused(rig, action):
    ref = rig.submit()
    tok = forge(claims_for(ref, action=action if action is not None else "x"))
    assert rig.c.get("/api/tenants/decision", params={"token": tok}).status_code == 400          # the preview must refuse it too, not only the POST
    assert put_decision(rig, approve_body(tok)).status_code == 400 and unchanged(rig, ref)


@pytest.mark.parametrize("tok", ["", " ", "garbage", "a.b.c", "....", "null", "{}", "A" * 5000, "\x00", "../../etc/passwd", "eyJ", "' OR 1=1 --"])
def test_garbage_is_a_plain_400_never_a_500(rig, tok):
    rig.submit()
    assert rig.c.get("/api/tenants/decision", params={"token": tok}).status_code in (400, 422)
    assert put_decision(rig, approve_body(tok)).status_code in (400, 422)


def test_the_link_decides_only_the_request_it_names(rig):
    a, b = rig.submit(), rig.submit()
    ap_a, _ = links(a)
    assert put_decision(rig, approve_body(ap_a)).status_code == 200
    assert rig.t(a).status in (Status.APPROVED, Status.READY) and rig.t(b).status == Status.PENDING_REVIEW


def test_a_link_for_a_request_that_does_not_exist_is_404_and_changes_nothing(rig):
    ref = rig.submit()
    ghost, _ = links("REQ-9999")
    assert put_decision(rig, approve_body(ghost)).status_code == 404 and unchanged(rig, ref)


def test_the_action_in_the_body_must_match_the_action_signed_into_the_link(rig):
    ref = rig.submit()
    ap, rj = links(ref)
    assert put_decision(rig, {"token": rj, "action": "APPROVE", "profile": PROFILE, "tenant_id": SLUG}).status_code == 400
    assert put_decision(rig, {"token": ap, "action": "REJECT"}).status_code == 400
    assert unchanged(rig, ref)
    assert put_decision(rig, {"token": rj, "action": "REJECT"}).status_code == 200


def test_decision_and_confirm_links_cannot_stand_in_for_each_other(rig):
    ref = rig.submit()
    ts = TokenService(ACTION_SECRET, 168)
    confirm = ts.sign_confirm(ref, "asha@acme.com")
    ap, _ = links(ref)
    assert put_decision(rig, approve_body(confirm)).status_code == 400
    assert rig.c.post("/api/tenants/confirm", json={"token": ap}).status_code == 400
    assert rig.c.get("/api/tenants/decision", params={"token": confirm}).status_code == 400
    assert unchanged(rig, ref)


def test_a_confirm_link_made_for_another_address_does_not_confirm(rig):
    ref = rig.submit()
    ts = TokenService(ACTION_SECRET, 168)
    tok = ts.sign_confirm(ref, "someone-else@evil.example.com")
    r = rig.c.post("/api/tenants/confirm", json={"token": tok})
    assert r.status_code in (400, 409)


def test_a_decision_link_never_works_without_an_operator_signed_in(rig):
    ref = rig.submit()
    ap, _ = links(ref)
    anon = TestClient(rig.c.app)
    assert anon.post("/api/tenants/decision", json=approve_body(ap)).status_code == 401
    anon.headers["authorization"] = "Bearer not-a-session"
    assert anon.post("/api/tenants/decision", json=approve_body(ap)).status_code == 401
    assert unchanged(rig, ref)


def test_opening_a_link_with_GET_changes_nothing_even_repeatedly(rig):
    ref = rig.submit()
    ap, _ = links(ref)
    before = rig.t(ref).model_dump(mode="json")
    for _ in range(3):
        assert rig.c.get("/api/tenants/decision", params={"token": ap}).status_code == 200
    assert rig.t(ref).model_dump(mode="json") == before and rig.repo.is_token_used(jwt.decode(ap, ACTION_SECRET, algorithms=["HS256"])["jti"]) is False


def test_the_GET_preview_does_not_hand_out_private_fields(rig):
    ref = rig.submit()
    ap, _ = links(ref)
    text = rig.c.get("/api/tenants/decision", params={"token": ap}).text
    assert ACTION_SECRET not in text and "session" not in text.lower()


# ================================================================ replay
def test_an_approve_link_works_once_then_is_dead_on_GET_and_POST(rig):
    ref = rig.submit()
    ap, _ = links(ref)
    assert put_decision(rig, approve_body(ap)).status_code == 200
    assert rig.c.get("/api/tenants/decision", params={"token": ap}).status_code == 409
    assert put_decision(rig, approve_body(ap)).status_code == 409


def test_replaying_an_approve_link_creates_nothing_and_sends_nothing_more(rig):
    ref = rig.submit()
    ap, _ = links(ref)
    assert put_decision(rig, approve_body(ap)).status_code == 200
    sent, posts = len(rig.box.sent), len(rig.eng.posts())
    for _ in range(5):
        assert put_decision(rig, approve_body(ap)).status_code == 409
    assert len(rig.box.sent) == sent and len(rig.eng.posts()) == posts == 1


def test_one_link_of_a_pair_being_used_kills_the_other(rig):
    ref = rig.submit()
    ap, rj = links(ref)
    assert put_decision(rig, {"token": rj, "action": "REJECT", "note": "no"}).status_code == 200
    assert put_decision(rig, approve_body(ap)).status_code == 409
    assert rig.t(ref).status == Status.REJECTED and rig.t(ref).tenant_id is None


def test_a_fresh_link_for_a_decided_request_is_still_refused(rig):
    """Replay protection must not rest on the jti list alone: a newly signed valid link cannot reopen a decided request."""
    ref = rig.submit()
    ap, _ = links(ref)
    put_decision(rig, approve_body(ap))
    ap2, rj2 = links(ref)
    assert put_decision(rig, {"token": rj2, "action": "REJECT"}).status_code == 409
    assert put_decision(rig, approve_body(ap2)).status_code == 409
    assert rig.t(ref).status != Status.REJECTED


def test_a_link_is_not_used_up_by_a_decision_that_failed_so_ops_can_fix_and_retry(rig):
    ref = rig.submit()
    ap, _ = links(ref)
    assert put_decision(rig, {"token": ap, "action": "APPROVE", "tenant_id": SLUG}).status_code == 422          # no profile
    assert put_decision(rig, approve_body(ap, tenant_id="Not A Slug!!")).status_code in (400, 422)
    assert unchanged(rig, ref)
    assert put_decision(rig, approve_body(ap)).status_code == 200


def test_a_used_link_stays_dead_across_a_restart_of_the_app(tmp_path, monkeypatch):
    r1 = Rig(tmp_path, monkeypatch)
    ref = r1.submit()
    ap, _ = links(ref)
    assert put_decision(r1, approve_body(ap)).status_code == 200
    from app.config import Settings
    from app.main import create_app
    from tests.creds import ADMIN_PASSWORD, SESSION_SECRET
    s = Settings(data_dir=str(tmp_path), action_token_secret=ACTION_SECRET, admin_password=ADMIN_PASSWORD, session_secret=SESSION_SECRET, rate_limit_per_minute=1000)
    c2 = TestClient(create_app(s, type(r1.repo)(str(tmp_path))))
    c2.headers["authorization"] = "Bearer " + c2.post("/api/admin/login", json={"username": "admin", "password": ADMIN_PASSWORD}).json()["token"]
    assert c2.post("/api/tenants/decision", json=approve_body(ap)).status_code == 409


def test_a_confirm_link_can_be_pressed_again_without_harm_and_never_resets_the_time(rig):
    ref = rig.submit()
    ts = TokenService(ACTION_SECRET, 168)
    tok = ts.sign_confirm(ref, "asha@acme.com")
    first = rig.c.post("/api/tenants/confirm", json={"token": tok})
    assert first.status_code == 200
    stamp = rig.t(ref).email_verified_at
    again = rig.c.post("/api/tenants/confirm", json={"token": tok})
    assert again.status_code == 200 and again.json().get("already_confirmed") is True
    assert rig.t(ref).email_verified_at == stamp


# ================================================================ double decisions
def test_approve_then_reject_by_ops_is_refused_and_keeps_the_approval(rig):
    ref = rig.approve()
    r = rig.c.post(f"/api/admin/requests/{ref}/decision", json={"action": "REJECT", "note": "changed my mind"})
    assert r.status_code == 409 and rig.t(ref).status == Status.READY and rig.t(ref).decision_note != "changed my mind"


def test_reject_then_approve_is_refused_and_keeps_the_rejection(rig):
    ref = rig.submit()
    rig.c.put(f"/api/admin/requests/{ref}/profile", json={"profile": PROFILE})
    assert rig.c.post(f"/api/admin/requests/{ref}/decision", json={"action": "REJECT", "note": "no"}).status_code == 200
    r = rig.c.post(f"/api/admin/requests/{ref}/decision", json={"action": "APPROVE", "tenant_id": SLUG})
    assert r.status_code == 409 and rig.t(ref).status == Status.REJECTED and rig.t(ref).tenant_id is None


def test_a_manual_decision_then_the_email_link_is_refused(rig):
    ref = rig.approve()
    ap, rj = links(ref)
    assert put_decision(rig, approve_body(ap)).status_code == 409
    assert put_decision(rig, {"token": rj, "action": "REJECT"}).status_code == 409
    assert rig.t(ref).status == Status.READY


def test_two_approvals_at_the_same_instant_produce_one_decision_one_tenant_one_set_of_mails(rig):
    ref = rig.submit()
    rig.c.put(f"/api/admin/requests/{ref}/profile", json={"profile": PROFILE})
    out = []
    gate = threading.Barrier(6)

    def go():
        c = TestClient(rig.c.app)
        c.headers["authorization"] = rig.c.headers["authorization"]
        gate.wait()
        out.append(c.post(f"/api/admin/requests/{ref}/decision", json={"action": "APPROVE", "tenant_id": SLUG}).status_code)

    ths = [threading.Thread(target=go) for _ in range(6)]
    [t.start() for t in ths]
    [t.join() for t in ths]
    assert sorted(out) == [200] + [409] * 5, out
    assert len(rig.eng.posts()) == 1
    assert len([m for m in rig.box.to("asha@acme.com") if "approved" in m["Subject"].lower() or "ready" in m["Subject"].lower()]) <= 2
    assert len([m for m in rig.box.to("ops@x.example.com") if "Approved: create tenant" in m["Subject"]]) == 1


def test_an_approve_and_a_reject_at_the_same_instant_leave_exactly_one_outcome(rig):
    ref = rig.submit()
    rig.c.put(f"/api/admin/requests/{ref}/profile", json={"profile": PROFILE})
    out = {}
    gate = threading.Barrier(2)

    def go(name, body):
        c = TestClient(rig.c.app)
        c.headers["authorization"] = rig.c.headers["authorization"]
        gate.wait()
        out[name] = c.post(f"/api/admin/requests/{ref}/decision", json=body).status_code

    ths = [threading.Thread(target=go, args=("a", {"action": "APPROVE", "tenant_id": SLUG})), threading.Thread(target=go, args=("r", {"action": "REJECT", "note": "n"}))]
    [t.start() for t in ths]
    [t.join() for t in ths]
    assert sorted(out.values()) == [200, 409], out
    t = rig.t(ref)
    assert (t.status == Status.REJECTED) == (out["r"] == 200) and (t.tenant_id is None) == (t.status == Status.REJECTED)


def test_the_same_link_used_by_two_people_at_once_decides_once(rig):
    ref = rig.submit()
    ap, _ = links(ref)
    out = []
    gate = threading.Barrier(6)

    def go():
        c = TestClient(rig.c.app)
        c.headers["authorization"] = rig.c.headers["authorization"]
        gate.wait()
        out.append(c.post("/api/tenants/decision", json=approve_body(ap)).status_code)

    ths = [threading.Thread(target=go) for _ in range(6)]
    [t.start() for t in ths]
    [t.join() for t in ths]
    assert out.count(200) == 1 and all(x in (200, 409) for x in out), out
    assert len(rig.eng.posts()) == 1


def test_two_requests_cannot_take_the_same_tenant_id(rig):
    a, b = rig.submit(), rig.submit()
    ap_a, _ = links(a)
    ap_b, _ = links(b)
    assert put_decision(rig, approve_body(ap_a)).status_code == 200
    r = put_decision(rig, approve_body(ap_b))
    assert r.status_code in (409, 422) and rig.t(b).status == Status.PENDING_REVIEW and rig.t(b).tenant_id is None


def test_the_tenant_id_cannot_be_changed_after_approval(rig):
    ref = rig.approve()
    r = rig.c.put(f"/api/admin/requests/{ref}/profile", json={"profile": PROFILE, "tenant_id": "different"})
    assert r.status_code == 409 and rig.t(ref).tenant_id == SLUG


def test_the_applicant_hears_about_a_decision_exactly_once(rig):
    ref = rig.submit()
    ap, _ = links(ref)
    put_decision(rig, approve_body(ap))
    for _ in range(3):
        put_decision(rig, approve_body(ap))
    subjects = [m["Subject"] for m in rig.box.to("asha@acme.com")]
    assert len([s for s in subjects if "approved" in s.lower()]) == 1, subjects


def test_the_log_of_an_unsent_email_does_not_hold_the_applicants_address(tmp_path, caplog):
    """E4 finding: with no SMTP configured the mailer logged the full recipient address."""
    import logging
    from email.message import EmailMessage
    from app.config import Settings
    from app.mailer import send
    m = EmailMessage()
    m["To"], m["Subject"], m["From"] = "asha@acme.com", "We received your request (REQ-0001)", "n@x.example.com"
    m.set_content("x")
    with caplog.at_level(logging.INFO):
        send(Settings(data_dir=str(tmp_path)), m)
    log = " ".join(r.getMessage() for r in caplog.records)
    assert "asha@acme.com" not in log and "@acme.com" in log and "REQ-0001" in log
