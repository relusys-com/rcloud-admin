# Copyright (c) 2026 ReLU Technologies Private Limited. All rights reserved.
"""Task B4: ops' reject note is private unless marked shareable (plan 12.6, Q9). The risk is a LEAK, so most tests try to make one."""
import json

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.applicant_view import applicant_view, shareable_note
from app.config import Settings
from app.domain import DecisionRequest, ManualDecisionRequest, Status, Tenant, utcnow
from app.main import create_app
from app.repository import JsonFileTenantRepository
from tests.creds import ACTION_SECRET, ADMIN_PASSWORD, SESSION_SECRET

SUB = {"organization": {"company_name": "Acme", "data_residency": "IN_AP_SOUTH_1"},
       "contact": {"name": "Jo Doe", "work_email": "jo@acme.com", "role": "CTO", "phone": "9999911111"}}
PROFILE = {"plan": "growth", "sso_provider": "OIDC"}
SECRET_NOTE = "INTERNAL: looks like a competitor, do not tell them"


@pytest.fixture
def c(tmp_path):
    s = Settings(data_dir=str(tmp_path), action_token_secret=ACTION_SECRET, admin_password=ADMIN_PASSWORD, session_secret=SESSION_SECRET, rate_limit_per_minute=1000)
    s.validate()
    cl = TestClient(create_app(s, JsonFileTenantRepository(str(tmp_path))))
    cl.headers["authorization"] = "Bearer " + cl.post("/api/admin/login", json={"username": "admin", "password": ADMIN_PASSWORD}).json()["token"]
    return cl


def submit(c, email="jo@acme.com"):
    return c.post("/api/tenants/onboard", json={**SUB, "contact": {**SUB["contact"], "work_email": email}}).json()["request_ref"]


def reject(c, ref, **body):
    return c.post(f"/api/admin/requests/{ref}/decision", json={"action": "REJECT", **body})


def tenant(**kw):
    now = utcnow()
    return Tenant(request_ref="REQ-0001", created_at=now, updated_at=now, organization=SUB["organization"], contact=SUB["contact"], **kw)


# ---------------------------------------------------------------- storing the flag
def test_a_rejection_is_private_by_default(c):
    ref = submit(c)
    r = reject(c, ref, note=SECRET_NOTE)
    assert r.status_code == 200 and r.json()["decision_note"] == SECRET_NOTE and r.json()["decision_note_shareable"] is False


def test_a_rejection_can_be_marked_shareable(c):
    ref = submit(c)
    r = reject(c, ref, note="We cannot support your region yet", note_shareable=True)
    assert r.json()["decision_note_shareable"] is True
    assert c.get(f"/api/admin/requests/{ref}").json()["decision_note_shareable"] is True


def test_shareable_without_a_note_is_stored_as_false(c):
    for note in (None, "", "   ", "\n\t "):
        ref = submit(c, f"u{abs(hash(str(note)))}@acme.com")
        r = reject(c, ref, note=note, note_shareable=True)
        assert r.status_code == 200 and r.json()["decision_note"] is None and r.json()["decision_note_shareable"] is False, repr(note)


def test_shareable_on_an_approval_is_never_stored(c):
    ref = submit(c)
    c.put(f"/api/admin/requests/{ref}/profile", json={"profile": PROFILE})
    r = c.post(f"/api/admin/requests/{ref}/decision", json={"action": "APPROVE", "tenant_id": "acme", "note": "welcome aboard", "note_shareable": True})
    assert r.status_code == 200 and r.json()["decision_note"] == "welcome aboard" and r.json()["decision_note_shareable"] is False


@pytest.mark.parametrize("bad", ["true", "yes", 1, 0, "false", None, [], {}, "True"])
def test_the_flag_must_be_a_real_boolean(c, bad):
    ref = submit(c)
    assert reject(c, ref, note="x1", note_shareable=bad).status_code == 422
    assert c.get(f"/api/admin/requests/{ref}").json()["status"] == "PENDING_REVIEW"             # nothing was decided


def test_the_note_is_trimmed_and_cleaned(c):
    ref = submit(c)
    r = reject(c, ref, note="  Please re-apply in Q2.\n  ", note_shareable=True)
    assert r.json()["decision_note"] == "Please re-apply in Q2."


@pytest.mark.parametrize("bad", ["a\x00b", "bell\x07", "esc\x1b[31m", "x\x7fy", "head\r\nBcc: evil@x.com"])
def test_control_characters_are_refused_so_a_note_cannot_inject_into_an_email(c, bad):
    ref = submit(c)
    assert reject(c, ref, note=bad, note_shareable=True).status_code == 422
    assert c.get(f"/api/admin/requests/{ref}").json()["status"] == "PENDING_REVIEW"


def test_newlines_and_tabs_inside_a_note_are_allowed(c):
    ref = submit(c)
    assert reject(c, ref, note="Line one.\nLine two.\tIndented.").json()["decision_note"] == "Line one.\nLine two.\tIndented."


def test_the_note_length_limit_still_holds(c):
    ref = submit(c)
    assert reject(c, ref, note="x" * 1001).status_code == 422
    assert reject(c, ref, note="x" * 1000).status_code == 200


def test_the_email_link_reject_takes_the_flag_too(c):
    from app.domain import Action
    from app.tokens import TokenService
    ref = submit(c)
    rj = TokenService(ACTION_SECRET, 168).sign(ref, Action.REJECT)
    r = c.post("/api/tenants/decision", json={"token": rj, "action": "REJECT", "note": "Not a fit", "note_shareable": True})
    assert r.status_code == 200 and r.json()["decision_note_shareable"] is True
    ref2 = submit(c, "two@acme.com")
    rj2 = TokenService(ACTION_SECRET, 168).sign(ref2, Action.REJECT)
    r2 = c.post("/api/tenants/decision", json={"token": rj2, "action": "REJECT", "note": SECRET_NOTE})
    assert r2.json()["decision_note_shareable"] is False


def test_an_unknown_field_is_still_refused(c):
    ref = submit(c)
    assert reject(c, ref, note="x1", share=True).status_code == 422


def test_the_flag_is_locked_with_the_decision(c):
    ref = submit(c)
    reject(c, ref, note="private one")
    r = reject(c, ref, note="now share it", note_shareable=True)
    assert r.status_code == 409                                                             # already decided: it cannot be flipped later
    assert c.get(f"/api/admin/requests/{ref}").json()["decision_note_shareable"] is False


# ---------------------------------------------------------------- the leak tests: what an applicant can ever be given
def test_the_public_submit_answer_never_contains_a_note(c):
    out = c.post("/api/tenants/onboard", json=SUB).json()
    assert set(out) == {"request_ref", "status"}


def test_the_private_note_never_appears_in_the_applicant_view(c):
    view = applicant_view(tenant(status="REJECTED", decision_note=SECRET_NOTE, decision_note_shareable=False))
    assert "note" not in view and SECRET_NOTE not in json.dumps(view)


def test_a_note_stored_through_the_real_api_stays_out_of_the_applicant_view_unless_shared(c):
    """End to end: reject through the API, load the stored record, and ask the applicant view what it would tell them."""

    ref_private, ref_shared = submit(c, "p@acme.com"), submit(c, "s@acme.com")
    reject(c, ref_private, note=SECRET_NOTE)
    reject(c, ref_shared, note="We cannot serve your region yet", note_shareable=True)
    for ref, expect in ((ref_private, None), (ref_shared, "We cannot serve your region yet")):
        stored = c.get(f"/api/admin/requests/{ref}").json()
        t = Tenant.model_validate({k: v for k, v in stored.items() if k not in ("engine_sync", "trust")})
        assert applicant_view(t).get("note") == expect


def test_a_shareable_note_is_the_only_thing_that_reaches_the_applicant(c):
    v = applicant_view(tenant(status="REJECTED", decision_note="We do not serve that region", decision_note_shareable=True, decided_by="admin"))
    assert v == {"request_ref": "REQ-0001", "status": "REJECTED", "company_name": "Acme", "note": "We do not serve that region"}


@pytest.mark.parametrize("kw", [
    dict(status="APPROVED", tenant_id="acme", decision_note="welcome", decision_note_shareable=True),          # flag forced on, wrong state
    dict(status="PENDING_REVIEW", decision_note="draft", decision_note_shareable=True),
    dict(status="REJECTED", decision_note="   ", decision_note_shareable=True),                                # blank
    dict(status="REJECTED", decision_note=None, decision_note_shareable=True),
    dict(status="REJECTED", decision_note=SECRET_NOTE, decision_note_shareable=False),
])
def test_no_state_leaks_a_note_the_rules_do_not_allow(kw):
    t = tenant(**kw)
    assert shareable_note(t) is None and "note" not in applicant_view(t)


def test_the_applicant_view_never_carries_ops_only_fields():
    t = tenant(status="REJECTED", decision_note="shared", decision_note_shareable=True, decided_by="admin", tenant_id="zzz")
    v = applicant_view(t)
    blob = json.dumps(v)
    for private in ("admin", "jo@acme.com", "9999911111", "CTO", "provisioning", "trust", "engine", "zzz"):
        assert private not in blob, private
    assert set(v) <= {"request_ref", "status", "company_name", "tenant_id", "note"}


def test_an_approved_applicant_is_given_the_tenant_id_but_no_note():
    v = applicant_view(tenant(status="APPROVED", tenant_id="acme", decision_note="internal remark"))
    assert v["tenant_id"] == "acme" and "note" not in v


def test_old_records_without_the_field_load_as_private(tmp_path):
    now = utcnow().isoformat()
    raw = {"request_ref": "REQ-0001", "tenant_id": None, "status": "REJECTED", "created_at": now, "updated_at": now, "decision_note": "old note",
           "organization": SUB["organization"], "contact": SUB["contact"]}            # written before B4: no decision_note_shareable at all
    (tmp_path / "tenants.json").write_text(json.dumps({"tenants": {"REQ-0001": raw}, "used_jti": []}))
    t = JsonFileTenantRepository(str(tmp_path)).list()[0]
    assert t.decision_note_shareable is False and shareable_note(t) is None


def test_the_models_validate_the_flag_and_the_note_directly():
    assert DecisionRequest(token="t", action="REJECT", note=" hi ", note_shareable=True).note == "hi"
    assert ManualDecisionRequest(action="REJECT").note_shareable is False
    with pytest.raises(ValidationError):
        ManualDecisionRequest(action="REJECT", note_shareable="true")
    with pytest.raises(ValidationError):
        ManualDecisionRequest(action="REJECT", note=5)
