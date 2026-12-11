# Copyright (c) 2026 ReLU Technologies Private Limited. All rights reserved.
"""Creating the approved tenant in the REAL engine (task D, plan 12.6 / 12.8).

The rules this module holds:

  * An approval is final and is never undone by the engine. A request stays APPROVED whatever happens here; only the engine answering "created" with every
    job done moves it to READY, once, and never back.
  * The engine is asked ONCE per press of Approve, with the operator's own sign-in, and the call waits until the tenant is fully made. There is no
    background polling and no read-back: the answer is the result.
  * Nothing here may raise into an approval. Every failure is recorded on the request (a short, scrubbed reason) and shown to the operator.
  * The operator's sign-in is used for that one call and is never stored or logged (it is a parameter, not an attribute).
  * The engine's `admin` block (the first admin's one-time password) is ignored: it is never saved, shown, logged or mailed. The engine mails it to
    the new admin itself. If something fails after the admin was created, the operator is told the admin's password must be reset.
  * Creating is safe to repeat (the engine resumes a half-made tenant): after any failure, pressing Approve again simply continues.
"""
import logging
from typing import Callable, Optional

from .domain import Provisioning, ProvisioningStep, Status, Tenant, utcnow
from .engine_client import EngineClient, EngineResult, scrub
from .repository import TenantRepository

log = logging.getLogger("provisioner")

RESET_NOTE = " The new admin may already exist: if so, the admin's password must be reset."


class Provisioner:
    def __init__(self, repo: TenantRepository, client: Optional[EngineClient], notify_ready: Callable[[Tenant], None]):
        self.repo, self.client, self._notify_ready = repo, client, notify_ready

    @property
    def enabled(self) -> bool:
        return self.client is not None

    def _record(self, t: Tenant, res: EngineResult, state: str, error: Optional[str] = None, ready: bool = False) -> Tenant:
        prev = t.provisioning or Provisioning()
        now = utcnow()
        steps = {n: ProvisioningStep(**v) for n, v in res.steps.items()} or prev.steps
        prov = Provisioning(
            state=state, steps=steps, error=error,
            attempts=prev.attempts + (1 if state == "failed" else 0), retryable=res.retryable if state == "failed" else None,
            first_attempt_at=prev.first_attempt_at or now, last_attempt_at=now,
            ready_at=now if ready else prev.ready_at)
        stored = self.repo.record_provisioning(t.request_ref, prov.model_dump(mode="json"), ready=ready)
        return stored or t

    def create(self, t: Tenant, operator_token: str) -> Tenant:
        """Ask the engine to create the approved tenant, wait for its answer and record it. Never raises. Returns the request as stored afterwards."""
        if not self.enabled:
            return t
        if t.status != Status.APPROVED or not t.tenant_id or t.provisioning_profile is None:
            return t
        try:
            res = self.client.create(t, operator_token)                      # type: ignore[union-attr]
            if not res.ok:
                return self._failed(t, res, res.error or "the engine call failed")
            failed = res.failed_jobs
            if failed:
                detail = "; ".join(f"{n}: {res.steps[n].get('detail') or 'no detail'}" for n in failed)
                return self._failed(t, res, scrub(f"the engine could not finish: {', '.join(failed)} failed ({detail})", 300) or "a job failed")
            if not res.all_done:
                pending = [n for n, v in res.steps.items() if v.get("state") != "done"]
                return self._failed(t, res, scrub(f"the engine answered before every job was done ({', '.join(pending)})", 300) or "jobs not done")
            return self._became_ready(t, res)
        except Exception:  # noqa: BLE001 - nothing about the engine may break an approval
            log.exception("provisioning failed unexpectedly for %s", t.request_ref)
            return t

    def look(self, t: Tenant, operator_token: str) -> Optional[EngineResult]:
        """Ask the engine how this tenant stands, for an operator who has just opened the request. Read-only, except for one thing: if the engine says every
        job is done for a request still APPROVED (a create whose answer was lost), it becomes READY, once, like any other "created". Never raises."""
        if not self.enabled or not t.tenant_id or t.status not in (Status.APPROVED, Status.READY):
            return None
        try:
            res = self.client.read(t.tenant_id, operator_token)                  # type: ignore[union-attr]
            if res.ok and res.all_done and t.status == Status.APPROVED:
                self._became_ready(t, res)
            return res
        except Exception:  # noqa: BLE001
            log.exception("engine read failed unexpectedly for %s", t.request_ref)
            return None

    def _failed(self, t: Tenant, res: EngineResult, err: str) -> Tenant:
        now = self.repo.get_by_ref(t.request_ref)
        if now is not None and now.status == Status.READY:         # another press of Approve finished it first: READY is one-way, keep its record
            return now
        if res.admin_created and not res.sign_in_expired:
            err = err[:300 - len(RESET_NOTE)] + RESET_NOTE
        return self._record(t, res, "failed", error=err)

    def _became_ready(self, t: Tenant, res: EngineResult) -> Tenant:
        out = self._record(t, res, "ready", ready=True)
        if out.status == Status.READY and t.status != Status.READY:           # exactly the call that made the move tells the applicant, once
            try:
                self._notify_ready(out)
            except Exception:  # noqa: BLE001
                log.exception("ready notice failed for %s", t.request_ref)
        return out
