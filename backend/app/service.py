# Copyright (c) 2026 ReLU Technologies Private Limited. All rights reserved.
"""Business rules. Routes only parse, call this, and return."""
import logging
from typing import Optional

from .config import Settings
from .domain import (APPROVED_STATUSES, DEFAULT_DB_QUOTA_GB, PLAN_MAX_DB_QUOTA_GB, Action, ProvisioningProfile, Status, Tenant, TenantSubmission, utcnow)
from .engine_sync import SyncResult, sync_to_engine
from .hooks import trigger_provisioning_hook
from .identity import InvalidTenantId, validate_tenant_id
from .applicant_mail import build_approved, build_ready, build_received, build_rejected
from .mailer import MailError, build_ops_email, send
from .engine_client import EngineClient
from .ops_mail import build_approved_ops_email
from .provisioner import Provisioner
from .repository import TenantRepository
from .tokens import TokenError, TokenService, email_fingerprint


log = logging.getLogger(__name__)


class ServiceError(Exception):
    def __init__(self, status: int, msg: str):
        self.status, self.msg = status, msg


class TenantService:
    def __init__(self, repo: TenantRepository, tokens: TokenService, settings: Settings, engine: Optional[EngineClient] = None):
        self.repo, self.tokens, self.s = repo, tokens, settings
        if engine is None and settings.engine_api_url:
            engine = EngineClient(settings.engine_api_url, create_timeout=settings.engine_create_timeout_seconds)
        self.provisioner = Provisioner(repo, engine, notify_ready=self._mail_ready)

    def submit(self, sub: TenantSubmission) -> Tenant:
        now = utcnow()
        t = Tenant(request_ref=self.repo.next_request_ref(), created_at=now, updated_at=now,
                   organization=sub.organization, contact=sub.contact)
        self.repo.create(t)
        try:
            send(self.s, build_ops_email(self.s, t, self.tokens.sign(t.request_ref, Action.APPROVE),
                                         self.tokens.sign(t.request_ref, Action.REJECT)))
        except Exception:  # noqa: BLE001 - request is stored; ops can use the dashboard
            log.exception("ops email failed for %s", t.request_ref)
        self._mail_applicant(t, "received", lambda st, tt: build_received(st, tt, self.confirm_url(tt)))
        return t

    def get(self, request_ref: str) -> Tenant:
        t = self.repo.get_by_ref(request_ref)
        if not t:
            raise ServiceError(404, "request not found")
        return t

    def confirm_url(self, t: Tenant) -> str:
        """The link in message 1. It opens a PAGE (a GET that changes nothing); only the button on that page, a POST, verifies the address."""
        return f"{self.s.app_base_url.rstrip('/')}/onboard/confirm?token={self.tokens.sign_confirm(t.request_ref, t.contact.work_email)}"

    def _confirm_claims(self, token: str) -> tuple[Tenant, dict]:
        """The request a confirm link is for. Refuses a bad, expired or mismatched link; the same wording for 'no such request' and 'wrong
        address' so a link cannot be used to probe which requests exist."""
        try:
            c = self.tokens.verify_confirm(token)
        except TokenError as e:
            raise ServiceError(410 if str(e) == "expired" else 400, "this link has expired" if str(e) == "expired" else "this link is not valid") from e
        t = self.repo.get_by_ref(c["ref"])
        if t is None or email_fingerprint(t.contact.work_email) != c["eh"]:
            raise ServiceError(400, "this link is not valid")
        return t, c

    def confirm_preview(self, token: str) -> dict:
        """What the confirm PAGE may show (a GET): read-only, no state change. Deliberately little: the applicant's own company name and
        reference, and whether the address is already confirmed. Never the email address itself, a name, or anything about the review."""
        t, _ = self._confirm_claims(token)
        return {"request_ref": t.request_ref, "company_name": t.organization.company_name, "already_confirmed": t.email_verified_at is not None}

    def confirm_email(self, token: str) -> dict:
        """The applicant pressed the button (a POST). Records the time once; pressing again, or a replayed link, changes nothing and still
        answers success. It approves nothing and unblocks nothing: ops decide exactly as before."""
        t, _ = self._confirm_claims(token)
        already = t.email_verified_at is not None
        t = self.repo.mark_email_verified(t.request_ref, utcnow()) or t
        return {"request_ref": t.request_ref, "company_name": t.organization.company_name, "confirmed": True, "already_confirmed": already}

    def _mail_ready(self, t: Tenant) -> None:
        """Message 3 to the applicant: the tenant exists (task D5). A plain notice; see applicant_mail.build_ready. Goes only to an address the applicant has
        confirmed (plan 12.6): a request whose confirm link was never pressed gets no message 3, and ops see that on the request."""
        if t.email_verified_at is None:
            log.info("no ready notice for %s: the applicant's address was never confirmed", t.request_ref)
            return
        self._mail_applicant(t, "ready", build_ready)

    def _mail_ops_approved(self, t: Tenant, sync: Optional[SyncResult]) -> None:
        """Email ops the approved details and the tenant id (task B7). NEVER raises and never changes the request: if it fails the approval
        stands, the failure is logged with the reference only, and the review page still has everything. Sent once: only the single caller whose
        transition succeeded reaches here. Always goes to ops, whatever APPLICANT_MAIL says."""
        try:
            send(self.s, build_approved_ops_email(self.s, t, sync))
        except Exception:  # noqa: BLE001 - nothing about mail may break a decision
            log.exception("ops approval email failed for %s", t.request_ref)

    def _mail_applicant(self, t: Tenant, kind: str, build) -> None:
        """Send one message to the applicant. NEVER raises and never changes the request: a mail failure is logged (the reference and the kind
        only, no address or content) and the decision stands. Switched off entirely with APPLICANT_MAIL=false."""
        if not self.s.applicant_mail:
            return
        try:
            send(self.s, build(self.s, t))
        except (MailError, ValueError):
            log.exception("applicant mail '%s' failed for %s", kind, t.request_ref)
        except Exception:  # noqa: BLE001 - nothing about mail may break a submission or a decision
            log.exception("applicant mail '%s' failed unexpectedly for %s", kind, t.request_ref)

    @staticmethod
    def with_default_quota(profile: ProvisioningProfile) -> ProvisioningProfile:
        """A profile saved by ops always has a database quota: the default when none was given (task B2), and never more than the plan allows."""
        if profile.db_quota_gb is None:
            profile = profile.model_copy(update={"db_quota_gb": DEFAULT_DB_QUOTA_GB})
        TenantService.check_quota_for_plan(profile)
        return profile

    @staticmethod
    def check_quota_for_plan(profile: ProvisioningProfile) -> None:
        """422 when the database size is above what the plan allows (PLAN_MAX_DB_QUOTA_GB). Nothing is created or changed."""
        cap = PLAN_MAX_DB_QUOTA_GB[profile.plan.value]
        if profile.db_quota_gb is not None and profile.db_quota_gb > cap:
            raise ServiceError(422, f"the {profile.plan.value} plan allows at most {cap} GB of database storage (you entered {profile.db_quota_gb})")

    def check_tenant_id(self, tenant_id: Optional[str], request_ref: Optional[str] = None) -> str:
        """The slug, if it is acceptable for this request; raises ServiceError(422 or 409) otherwise. Never normalises it."""
        if not tenant_id:
            raise ServiceError(422, "a tenant id is required to approve")
        try:
            validate_tenant_id(tenant_id)
        except InvalidTenantId as e:
            raise ServiceError(422, f"tenant id: {e}") from e
        if self.repo.tenant_id_taken(tenant_id, except_ref=request_ref):
            raise ServiceError(409, f"tenant id '{tenant_id}' is already used by another request")
        return tenant_id

    def peek_token(self, token: str) -> tuple[Tenant, dict]:
        """Read-only: a GET never changes state."""
        try:
            c = self.tokens.verify(token)
        except TokenError as e:
            raise ServiceError(400, str(e)) from e
        if self.repo.is_token_used(c["jti"]):
            raise ServiceError(409, "link already used")
        return self.get(c["tenant_id"]), c          # the token's "tenant_id" claim is the request_ref

    def decide_by_token(self, token: str, action: Action, profile: Optional[ProvisioningProfile],
                        note: Optional[str], operator: str, tenant_id: Optional[str] = None,
                        note_shareable: bool = False, operator_token: str = "") -> tuple[Tenant, Optional[SyncResult]]:
        tenant, claims = self.peek_token(token)
        if claims["action"] != action.value:
            raise ServiceError(400, "action does not match link")
        t, sync = self._decide(tenant.request_ref, action, profile, note, operator, tenant_id, note_shareable, operator_token)
        self.repo.mark_token_used(claims["jti"])
        return t, sync

    def decide_manual(self, request_ref: str, action: Action, profile: Optional[ProvisioningProfile],
                      note: Optional[str], operator: str, tenant_id: Optional[str] = None,
                      note_shareable: bool = False, operator_token: str = "") -> tuple[Tenant, Optional[SyncResult]]:
        return self._decide(request_ref, action, profile, note, operator, tenant_id, note_shareable, operator_token)

    def set_profile(self, request_ref: str, profile: ProvisioningProfile, operator: str,
                    tenant_id: Optional[str] = None) -> Tenant:
        """Ops fill the profile (and may already pick the tenant id) while the request is pending; both are locked once it is decided."""
        t = self.get(request_ref)
        if t.status != Status.PENDING_REVIEW:
            raise ServiceError(409, "profile is locked once decided")
        if tenant_id:
            t.tenant_id = self.check_tenant_id(tenant_id, t.request_ref)
        t.provisioning_profile = self.with_default_quota(profile).model_copy(update={"set_by": operator, "set_at": utcnow()})
        t.updated_at = utcnow()
        try:
            self.repo.update(t)
        except ValueError as e:      # the unique index caught a race the pre-check could not
            raise ServiceError(409, "that tenant id was just taken by another request") from e
        return t

    def _decide(self, request_ref, action, profile, note, operator, tenant_id=None,
                note_shareable=False, operator_token="") -> tuple[Tenant, Optional[SyncResult]]:
        current = self.get(request_ref)
        to = Status.APPROVED if action == Action.APPROVE else Status.REJECTED
        prof = current.provisioning_profile
        if profile:
            prof = self.with_default_quota(profile).model_copy(update={"set_by": operator, "set_at": utcnow()})
        if to == Status.APPROVED and prof is None:
            raise ServiceError(422, "a complete provisioning profile is required to approve")
        if to == Status.APPROVED:
            self.check_quota_for_plan(prof)                          # a profile stored before this rule may be over the cap: refuse, nothing changes
        if to == Status.APPROVED and prof.db_quota_gb is None:      # a profile saved before quotas existed: ops must give one now
            prof = prof.model_copy(update={"db_quota_gb": DEFAULT_DB_QUOTA_GB})
        # The note is kept on any decision, but it can be shared with the applicant only on a REJECTION that actually has a note (plan 12.6).
        # Enforced here, once, so no caller (the dashboard, the email link, a script) can store a shareable flag on an approval or an empty note.
        updates = {"decided_at": utcnow(), "updated_at": utcnow(), "decided_by": operator,
                   "decision_note": note, "decision_note_shareable": bool(note_shareable and note and to == Status.REJECTED),
                   "provisioning_profile": prof}
        if to == Status.APPROVED:
            # the slug typed now wins over one picked earlier with set_profile; one of them must exist. It is validated BEFORE anything
            # changes, and locked by the transition: only a PENDING_REVIEW request can be decided, so it cannot change after approval.
            updates["tenant_id"] = self.check_tenant_id(tenant_id or current.tenant_id, request_ref)
        try:
            t = self.repo.transition_status(request_ref, Status.PENDING_REVIEW, to, updates)
        except ValueError as e:
            raise ServiceError(409, "that tenant id was just taken by another request") from e
        if t is None:
            raise ServiceError(409, "request already decided")
        # Applicant messages go out only after the decision is durably recorded, and only once: the transition above succeeded for exactly one
        # caller, so a double click or a replayed email link (which gets a 409) never sends a second message.
        if to == Status.APPROVED:
            trigger_provisioning_hook(t)
            self._mail_applicant(t, "approved", build_approved)
            sync = self._sync(t)                                   # the local development stand-in (ENGINE_URL), unchanged
            t = self.provisioner.create(t, operator_token)         # the REAL engine (ENGINE_API_URL): waits until the tenant is made. Never raises.
            self._mail_ops_approved(t, sync)      # after the engine attempt, so the email can say truthfully what it did
            return t, sync
        self._mail_applicant(t, "rejected", build_rejected)
        return t, None

    # ---- hand-off to the local rcloud-engine ----
    def _sync(self, t: Tenant) -> SyncResult:
        res = sync_to_engine(self.s, t)
        rec = getattr(self.repo, "record_engine_sync", None)
        if rec and res.state != "disabled":
            try:
                rec(t.request_ref, res.state, res.detail, res.admin_email)
            except Exception:  # noqa: BLE001 - recording must never fail an approval
                log.exception("could not record engine sync for %s", t.request_ref)
        return res

    def retry_provisioning(self, request_ref: str, operator_token: str) -> Tenant:
        """The operator presses Approve again on a request that is approved but not ready (the engine failed, or their sign-in ran out). Safe to repeat: the
        engine resumes a half-made tenant. Waits for the engine, like the first Approve, and returns the request as stored."""
        t = self.get(request_ref)
        if t.status != Status.APPROVED:
            raise ServiceError(409, "only an approved request that is not ready yet can be sent to the engine" if t.status != Status.READY else "this tenant is already ready")
        if not self.provisioner.enabled:
            raise ServiceError(409, "the portal is not connected to the real engine (ENGINE_API_URL)")
        return self.provisioner.create(t, operator_token)

    def engine_progress(self, request_ref: str, operator_token: str) -> dict:
        """What the real engine says about this tenant now (jobs and states), read with the operator's own sign-in when they open the request."""
        t = self.get(request_ref)
        res = self.provisioner.look(t, operator_token)
        if res is None:
            return {"available": False}
        return {"available": True, "ok": res.ok, "steps": res.steps, "error": res.error, "sign_in_expired": res.sign_in_expired,
                "status": self.get(request_ref).status.value}

    def resend_to_engine(self, request_ref: str) -> SyncResult:
        t = self.get(request_ref)
        if t.status != Status.APPROVED:
            raise ServiceError(409, "only an approved request can be sent to the engine")
        return self._sync(t)

    def engine_state(self, request_ref: str) -> Optional[dict]:
        g = getattr(self.repo, "get_engine_sync", None)
        return g(request_ref) if g else None
