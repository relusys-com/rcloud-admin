# Copyright (c) 2026 ReLU Technologies Private Limited. All rights reserved.
"""Task D1/D2: the client for the real engine's tenant API, against a mock of it. The operator's own sign-in is sent with the one create call, the call
waits for the answer, the jobs are read as the engine lists them, and the first admin's one-time password is never held (plan 12.6, task D5)."""
import json
import logging

import httpx
import pytest

from app.domain import Tenant, utcnow
from app.engine_client import EngineClient, SIGN_IN_AGAIN, scrub
from tests.mock_engine import LEAKY_PLAYBOOK_TAIL, MockEngine

PASSWORD = "Zk8Qm2Vx7Lp4Wc9Ba3Tn5Rd1"


def tenant(tid="acme", quota=25, profile=True, **org):
    now = utcnow()
    prof = {"plan": "growth", "sso_provider": "OIDC", "db_quota_gb": quota} if profile else None
    return Tenant(request_ref="REQ-0001", tenant_id=tid, status="APPROVED", created_at=now, updated_at=now, provisioning_profile=prof,
                  organization={"company_name": "Acme Corp", "data_residency": "IN_AP_SOUTH_1", **org},
                  contact={"name": "Asha Rao", "work_email": "asha@acme.com", "role": "CTO", "phone": "9123456780"})


@pytest.fixture
def eng():
    return MockEngine()


def client(eng):
    return EngineClient("http://engine.test", http=eng.client())


# ---------------------------------------------------------------- what is sent
def test_the_create_call_sends_exactly_id_name_admin_email_and_the_chosen_size(eng):
    r = client(eng).create(tenant(quota=25), eng.token)
    assert r.ok and r.all_done
    assert eng.posts()[0]["body"] == {"id": "acme", "name": "Acme Corp", "admin_email": "asha@acme.com", "db_gb": 25}


@pytest.mark.parametrize("gb", [1, 10, 25, 1000])
def test_the_size_the_operator_chose_is_the_size_sent(eng, gb):
    client(eng).create(tenant(quota=gb), eng.token)
    assert eng.posts()[-1]["body"]["db_gb"] == gb


def test_a_missing_size_sends_no_db_gb_so_the_engine_applies_its_own_default(eng):
    client(eng).create(tenant(quota=None), eng.token)
    assert "db_gb" not in eng.posts()[0]["body"]


def test_nothing_else_about_the_applicant_or_the_review_is_sent(eng):
    client(eng).create(tenant(), eng.token)
    sent = json.dumps(eng.posts()[0]["body"])
    for private in ("Asha Rao", "CTO", "9123456780", "growth", "OIDC", "IN_AP_SOUTH_1"):
        assert private not in sent


def test_the_operators_own_token_is_what_is_sent_as_the_bearer(eng):
    client(eng).create(tenant(), eng.token)
    assert eng.posts()[0]["auth"] == f"Bearer {eng.token}"


def test_a_request_without_a_tenant_id_or_profile_sends_nothing(eng):
    assert not client(eng).create(tenant(tid=None), eng.token).ok
    assert not client(eng).create(tenant(profile=False), eng.token).ok
    assert eng.requests == []


def test_the_client_keeps_no_copy_of_the_operators_token(eng):
    c = client(eng)
    c.create(tenant(), eng.token)
    assert eng.token not in repr(vars(c)) and eng.token not in repr(vars(c._http))


# ---------------------------------------------------------------- the jobs the engine lists
def test_the_jobs_are_read_as_the_engine_lists_them_whatever_they_are_called(eng):
    r = client(eng).create(tenant(), eng.token)
    assert set(r.steps) == {"provision", "tenant-realm", "welcome-mail-hook", "hub-hook"} and r.all_done and r.failed_jobs == []


def test_a_job_the_portal_has_never_heard_of_still_counts(eng):
    eng._steps = lambda state_for: {"brand-new-job": {"state": "pending", "detail": None}, "provision": {"state": "done", "detail": None}}
    r = client(eng).create(tenant(), eng.token)
    assert r.ok and not r.all_done and set(r.steps) == {"brand-new-job", "provision"}


def test_one_pending_job_is_not_ready_and_one_failed_job_is_named(eng):
    eng.script = [("fail", "tenant-realm")]
    r = client(eng).create(tenant(), eng.token)
    assert not r.ok                                                      # the engine answers 502 for a failed job
    eng.script = []
    eng._steps = lambda state_for: {"a": {"state": "done", "detail": None}, "b": {"state": "failed", "detail": "boom"}}
    r = client(eng).create(tenant(), eng.token)
    assert r.ok and r.failed_jobs == ["b"] and not r.all_done


def test_malformed_jobs_and_unknown_states_are_dropped_and_the_list_is_bounded(eng):
    def weird(_):
        d = {"ok": {"state": "done", "detail": None}, "odd": {"state": "exploded"}, "notadict": "done", 5: {"state": "done"}}
        d.update({f"j{i}": {"state": "done", "detail": None} for i in range(200)})
        return d
    eng._steps = weird
    r = client(eng).create(tenant(), eng.token)
    assert "odd" not in r.steps and "notadict" not in r.steps and len(r.steps) <= 40


def test_a_job_name_with_a_password_shape_is_scrubbed(eng):
    eng._steps = lambda s: {f"job {PASSWORD}": {"state": "done", "detail": None}}
    r = client(eng).create(tenant(), eng.token)
    assert PASSWORD not in json.dumps(r.steps)


# ---------------------------------------------------------------- failures
@pytest.mark.parametrize("status,retryable,needle", [
    (400, False, "rejected the request"), (403, False, "not an operator"), (404, False, "no such route"), (409, False, "refused"),
    (422, False, "request body"), (500, True, "answered 500"), (502, True, "could not finish"), (503, True, "not available"), (504, True, "answered 504"),
])
def test_each_failure_is_classified_and_says_whether_trying_again_could_help(eng, status, retryable, needle):
    eng.script = [("status", status)]
    r = client(eng).create(tenant(), eng.token)
    assert not r.ok and r.retryable is retryable and needle in r.error


def test_a_401_means_the_sign_in_ran_out_and_says_to_sign_in_again_and_press_approve(eng):
    r = client(eng).create(tenant(), "an-expired-operator-token-0123456789")
    assert not r.ok and r.sign_in_expired and r.http_status == 401
    assert SIGN_IN_AGAIN in r.error and "Nothing was created" in r.error
    assert eng.tenants == {}


def test_only_a_401_is_flagged_as_an_expired_sign_in(eng):
    eng.script = [("status", 403), ("status", 502), "timeout"]
    assert [client(eng).create(tenant(), eng.token).sign_in_expired for _ in range(3)] == [False, False, False]


@pytest.mark.parametrize("action", ["timeout", "connect"])
def test_no_answer_at_all_is_retryable_and_says_so(eng, action):
    eng.script = [action]
    r = client(eng).create(tenant(), eng.token)
    assert not r.ok and r.retryable and r.http_status is None and "could not be reached" in r.error


@pytest.mark.parametrize("action", ["garbage", "no-steps"])
def test_an_unusable_201_is_not_trusted_as_success(eng, action):
    eng.script = [action]
    r = client(eng).create(tenant(), eng.token)
    assert not r.ok and r.retryable and not r.all_done


def test_the_create_call_is_given_a_long_timeout_for_the_wait():
    seen = {}

    def handler(req):
        seen["timeout"] = req.extensions["timeout"]
        return httpx.Response(401, json={"detail": "x"})
    c = EngineClient("http://engine.test", http=httpx.Client(transport=httpx.MockTransport(handler)))
    c.create(tenant(), "t" * 30)
    assert seen["timeout"]["read"] >= 1800


# ---------------------------------------------------------------- the password
def test_the_admin_block_of_a_good_answer_is_ignored_and_only_its_presence_is_noted(eng):
    r = client(eng).create(tenant(), eng.token)                          # the mock's 201 body carries admin + admin_password
    blob = repr(r) + json.dumps(r.__dict__)
    assert "MUST-NEVER-BE-COPIED" not in blob and "admin-acme" not in blob and "Shown once" not in blob
    assert r.admin_created is True


def test_a_failure_answer_that_carries_an_admin_block_is_noted_but_never_copied(eng):
    eng.script = [("fail", "tenant-realm")]
    r = client(eng).create(tenant(), eng.token)
    assert not r.ok and r.admin_created and "MUST-NEVER-BE-COPIED" not in repr(r) and "admin-acme" not in repr(r)


def test_an_answer_without_an_admin_block_notes_none(eng):
    eng.script = [("status", 502)]
    assert client(eng).create(tenant(), eng.token).admin_created is False


@pytest.mark.parametrize("raw", [
    f"tenant manager step failed (500): {LEAKY_PLAYBOOK_TAIL}",
    f"admin_password={PASSWORD}", f"Admin password: {PASSWORD}", f"password is {PASSWORD}", f"one-time password {PASSWORD}",
    f"PLAY RECAP {PASSWORD} changed=3", f"msg: '{PASSWORD}'", f'"password": "{PASSWORD}"', f"temporary credential: {PASSWORD}",
    f"Authorization: Bearer eyJhbGciOiJSUzI1NiJ9.eyJzdWIiOiJ4In0.c2lnbmF0dXJl", f"https://svc:{PASSWORD}@keycloak.internal/auth",
    f"token: {PASSWORD}", f"api_key={PASSWORD}", f"secret {PASSWORD}",
])
def test_the_scrubber_removes_every_shape_a_password_might_take(raw):
    out = scrub(raw)
    assert PASSWORD not in out and "eyJhbGci" not in out and "[removed]" in out


@pytest.mark.parametrize("keep", ["tenant manager unreachable: ConnectError", "realm acme-corp already exists", "step provision failed (500)",
                                  "another operation on this tenant is already running; wait for it to finish", "Operator access required"])
def test_harmless_text_is_kept_so_the_message_is_still_useful(keep):
    assert scrub(keep) == keep


def test_the_scrubber_is_bounded_and_strips_control_characters_and_handles_none_and_non_strings():
    assert scrub(None) is None and scrub("") == ""
    assert len(scrub("x " * 5000)) <= 300 and len(scrub("y" * 9000, limit=50)) <= 50
    assert "\x00" not in scrub("a\x00b\x1b[31mc\x7fd") and "\x1b" not in scrub("a\x1b[31mc")
    assert scrub(12345) == "12345" and isinstance(scrub(["x"]), str)


def test_a_failed_jobs_detail_with_a_password_is_scrubbed_in_every_field_the_client_returns(eng):
    eng.leak_password = True
    eng.script = [("fail", "tenant-realm")]
    r = client(eng).create(tenant(), eng.token)
    blob = json.dumps({"steps": r.steps, "error": r.error})
    assert not r.ok and PASSWORD not in blob and "Zk8Qm2" not in blob


def test_a_pydantic_style_error_list_is_summarised_not_dumped(eng):
    eng.script = [("status", 422)]
    r = client(eng).create(tenant(), eng.token)
    assert not r.ok and "rejected the request body" in r.error and "asha@acme.com" not in r.error


def test_the_operators_token_is_never_in_any_error_or_log(eng, caplog):
    eng.script = [("status", 502), "timeout", "connect", ("fail", "provision"), ("status", 401)]
    with caplog.at_level(logging.DEBUG):
        results = [client(eng).create(tenant(), eng.token) for _ in range(5)]
    everything = " ".join(str(x.error) for x in results) + " ".join(r.getMessage() for r in caplog.records)
    assert eng.token not in everything


def test_the_welcome_mail_block_of_the_answer_is_not_read_or_kept(eng):
    r = client(eng).create(tenant(), eng.token)
    assert "welcome-mail-reason-text" not in repr(r) and "welcome-mail-reason-text" not in json.dumps(r.__dict__)
