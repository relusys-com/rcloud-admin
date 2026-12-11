# Copyright (c) 2026 ReLU Technologies Private Limited. All rights reserved.
"""PostgresTenantRepository against a real database. Skipped unless TEST_DATABASE_URL is set (it creates and drops a schema)."""
import os
import threading
import uuid

import pytest

from app.domain import Status, Tenant, utcnow

URL = os.environ.get("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not URL, reason="set TEST_DATABASE_URL to run against Postgres")

ORG = {"company_name": "Acme", "official_domain": "acme.com", "data_residency": "IN_AP_SOUTH_1"}
CON = {"name": "Jo Doe", "work_email": "jo@acme.com", "role": "CTO", "phone": "9999911111"}


@pytest.fixture
def repo():
    import psycopg
    from app.repository import PostgresTenantRepository
    schema = f"t_{uuid.uuid4().hex[:8]}"
    with psycopg.connect(URL, autocommit=True) as c:
        c.execute(f"CREATE SCHEMA {schema}")
    dsn = f"{URL}{'&' if '?' in URL else '?'}options=-csearch_path%3D{schema}"
    with psycopg.connect(dsn, autocommit=True) as c:
        c.execute(open(os.path.join(os.path.dirname(__file__), "..", "db", "schema.sql")).read())
    r = PostgresTenantRepository(dsn)
    yield r
    r.close()
    with psycopg.connect(URL, autocommit=True) as c:
        c.execute(f"DROP SCHEMA {schema} CASCADE")


def mk(ref="REQ-0001", tid=None):
    now = utcnow()
    return Tenant(request_ref=ref, tenant_id=tid, created_at=now, updated_at=now, organization=ORG, contact=CON)


def test_create_get_list_filter_update(repo):
    repo.create(mk("REQ-0001"))
    repo.create(mk("REQ-0002"))
    with pytest.raises(ValueError):
        repo.create(mk("REQ-0001"))
    assert repo.get_by_ref("REQ-0001").contact.work_email == "jo@acme.com"
    assert repo.get_by_ref("nope") is None
    assert [t.request_ref for t in repo.list()] == ["REQ-0002", "REQ-0001"]
    assert repo.list(Status.APPROVED) == []
    t = repo.get_by_ref("REQ-0001")
    t.decision_note = "hi"
    repo.update(t)
    assert repo.get_by_ref("REQ-0001").decision_note == "hi"
    with pytest.raises(KeyError):
        repo.update(mk("REQ-9999"))


def test_request_refs_are_sequential_and_never_reused(repo):
    assert [repo.next_request_ref() for _ in range(3)] == ["REQ-0001", "REQ-0002", "REQ-0003"]


def test_request_refs_are_unique_under_concurrency(repo):
    out, lock = [], threading.Lock()

    def go():
        r = repo.next_request_ref()
        with lock:
            out.append(r)

    ts = [threading.Thread(target=go) for _ in range(20)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert len(set(out)) == 20


def test_a_tenant_id_can_be_held_by_only_one_request(repo):
    repo.create(mk("REQ-0001", tid="acme"))
    assert repo.tenant_id_taken("acme") is True and repo.tenant_id_taken("acme", except_ref="REQ-0001") is False
    assert repo.tenant_id_taken("free") is False
    with pytest.raises(Exception):                         # the unique index refuses a second holder, even if a pre-check raced
        repo.create(mk("REQ-0002", tid="acme"))
    repo.create(mk("REQ-0003"))                            # many requests may have no tenant id yet
    repo.create(mk("REQ-0004"))


def test_transition_sets_the_tenant_id_and_refuses_one_already_taken(repo):
    repo.create(mk("REQ-0001", tid="acme"))
    repo.create(mk("REQ-0002"))
    with pytest.raises(ValueError, match="already taken"):
        repo.transition_status("REQ-0002", Status.PENDING_REVIEW, Status.APPROVED, {"tenant_id": "acme", "updated_at": utcnow()})
    assert repo.get_by_ref("REQ-0002").status == Status.PENDING_REVIEW and repo.get_by_ref("REQ-0002").tenant_id is None   # nothing changed
    t = repo.transition_status("REQ-0002", Status.PENDING_REVIEW, Status.APPROVED, {"tenant_id": "beta", "updated_at": utcnow()})
    assert t.tenant_id == "beta" and repo.get_by_ref("REQ-0002").tenant_id == "beta"


def test_transition_is_compare_and_set_even_under_concurrency(repo):
    repo.create(mk())
    wins, lock = [], threading.Lock()

    def go(to):
        r = repo.transition_status("REQ-0001", Status.PENDING_REVIEW, to, {"decided_by": "x", "updated_at": utcnow()})
        with lock:
            wins.append(r is not None)

    ts = [threading.Thread(target=go, args=(Status.APPROVED if i % 2 else Status.REJECTED,)) for i in range(8)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert wins.count(True) == 1
    assert repo.get_by_ref("REQ-0001").status in (Status.APPROVED, Status.REJECTED)


def test_links_flags_and_engine_sync(repo):
    assert repo.mark_token_used("j1") is True and repo.mark_token_used("j1") is False
    assert repo.is_token_used("j1") and not repo.is_token_used("j2")
    repo.set_feature_flags({"a": True, "b": False})
    repo.set_feature_flags({"a": False})
    assert repo.get_feature_flags() == {"a": False, "b": False}
    repo.create(mk())
    assert repo.get_engine_sync("REQ-0001") is None
    repo.record_engine_sync("REQ-0001", "failed", "x", "jo@acme.com")
    repo.record_engine_sync("REQ-0001", "synced", "ok", "jo@acme.com")
    assert repo.get_engine_sync("REQ-0001")["state"] == "synced"


# ---------------------------------------------------------------- task B6: the email confirmation, in real SQL
def test_mark_email_verified_is_set_once_and_idempotent(repo):
    from datetime import timedelta
    repo.create(mk("REQ-0001"))
    t1 = utcnow()
    first = repo.mark_email_verified("REQ-0001", t1)
    assert first.email_verified_at is not None
    again = repo.mark_email_verified("REQ-0001", t1 + timedelta(hours=5))
    assert again.email_verified_at == first.email_verified_at                  # the first time is kept
    assert repo.mark_email_verified("REQ-9999", t1) is None


def test_a_stale_full_record_update_cannot_erase_a_confirmation(repo):
    repo.create(mk("REQ-0001"))
    stale = repo.get_by_ref("REQ-0001")                                       # read before the applicant confirmed
    repo.mark_email_verified("REQ-0001", utcnow())
    stale.decision_note = "older copy"
    repo.update(stale)
    after = repo.get_by_ref("REQ-0001")
    assert after.email_verified_at is not None and after.decision_note == "older copy"


def test_a_transition_keeps_the_confirmation(repo):
    repo.create(mk("REQ-0001"))
    repo.mark_email_verified("REQ-0001", utcnow())
    t = repo.transition_status("REQ-0001", Status.PENDING_REVIEW, Status.REJECTED, {"decided_by": "x", "updated_at": utcnow()})
    assert t.email_verified_at is not None and repo.get_by_ref("REQ-0001").email_verified_at is not None


def test_concurrent_confirmations_and_decisions_lose_nothing(repo):
    repo.create(mk("REQ-0001"))
    errs, lock = [], threading.Lock()

    def confirm():
        try:
            repo.mark_email_verified("REQ-0001", utcnow())
        except Exception as e:  # noqa: BLE001
            with lock:
                errs.append(e)

    def decide():
        try:
            repo.transition_status("REQ-0001", Status.PENDING_REVIEW, Status.APPROVED, {"tenant_id": "acme", "updated_at": utcnow()})
        except Exception as e:  # noqa: BLE001
            with lock:
                errs.append(e)

    ts = [threading.Thread(target=confirm) for _ in range(8)] + [threading.Thread(target=decide) for _ in range(4)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    final = repo.get_by_ref("REQ-0001")
    assert errs == [] and final.email_verified_at is not None and final.status == Status.APPROVED and final.tenant_id == "acme"


# ---------------------------------------------------------------- task D: provisioning record and READY
def test_ready_is_one_way_and_update_does_not_undo_provisioning(repo):
    from app.domain import Provisioning
    repo.create(mk("REQ-0001"))
    pending = Provisioning(state="requested").model_dump(mode="json")
    assert repo.record_provisioning("REQ-0001", pending) is None                      # not approved yet
    t = repo.transition_status("REQ-0001", Status.PENDING_REVIEW, Status.APPROVED, {"tenant_id": "acme"})
    assert t is not None and t.status == Status.APPROVED
    out = repo.record_provisioning("REQ-0001", pending)
    assert out.status == Status.APPROVED and out.provisioning.state == "requested"
    out = repo.record_provisioning("REQ-0001", Provisioning(state="ready").model_dump(mode="json"), ready=True)
    assert out.status == Status.READY
    out = repo.record_provisioning("REQ-0001", Provisioning(state="failed", error="late").model_dump(mode="json"))
    assert out.status == Status.READY
    repo.update(t.model_copy(update={"status": Status.APPROVED, "provisioning": None}))
    after = repo.get_by_ref("REQ-0001")
    assert after.status == Status.READY and after.provisioning is not None
    assert [x.request_ref for x in repo.list(Status.READY)] == ["REQ-0001"] and repo.list(Status.APPROVED) == []
