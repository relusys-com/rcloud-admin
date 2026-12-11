# Copyright (c) 2026 ReLU Technologies Private Limited. All rights reserved.
"""Domain types and schemas. Public and admin schemas are separate so a tenant
cannot set profile fields (spec 5.1)."""
import re
from datetime import datetime, timezone
from enum import Enum
from typing import Optional

from pydantic import BaseModel, ConfigDict, EmailStr, Field, StrictBool, StrictInt, field_validator


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Status(str, Enum):
    PENDING_REVIEW = "PENDING_REVIEW"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    # Plan 12.6: reachable only from APPROVED and only once, when the engine reports every step of creating the tenant done (v2). Until then
    # an approved request stays APPROVED.
    READY = "READY"


# Statuses in which a request has been approved: the tenant was approved and is either being created or is ready. Use this, not == APPROVED,
# wherever the question is "was this approved?", so READY cannot be mistaken for "not approved".
APPROVED_STATUSES = frozenset({Status.APPROVED, Status.READY})


class DataResidency(str, Enum):
    IN_AP_SOUTH_1 = "IN_AP_SOUTH_1"  # India only for now (spec 12.2, Q12)


class SsoProvider(str, Enum):
    """How the tenant's users sign in: the protocols in keycloak.md "IdP Federation", plus Keycloak's
    built-in user store. Product names (Entra ID, Okta, Google Workspace) are OIDC or SAML providers."""
    OIDC = "OIDC"
    SAML = "SAML"
    LDAP = "LDAP"
    RADIUS = "RADIUS"
    KEYCLOAK_BUILTIN = "KEYCLOAK_BUILTIN"


class Plan(str, Enum):
    """Real ReLU plans (platform/tenant-provisioning.md): Starter, Growth, Scale."""
    STARTER = "starter"
    GROWTH = "growth"
    SCALE = "scale"


class Action(str, Enum):
    APPROVE = "APPROVE"
    REJECT = "REJECT"


# A bare hostname: two or more labels of letters, digits and '-' (1-63 characters, not starting or ending with '-'), ending in a
# letters-only TLD of 2 or more. ASCII only (an internationalised name is given in its xn-- form).
_DOMAIN_RE = re.compile(r"^(?=.{3,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$")


def _single_line(v):
    """Text typed into a one-line box. It ends up in email subjects and bodies, so line breaks and control characters are refused outright
    (rather than quietly removed): a newline is how a header gets injected, and nobody has a legitimate one in a company name or a role."""
    if not isinstance(v, str):
        return v
    v = v.strip()
    if any(ord(ch) < 32 or ord(ch) == 127 or ch in "\u2028\u2029\x85" for ch in v):
        raise ValueError("must be a single line of plain text")
    return v


class Organization(BaseModel):
    model_config = ConfigDict(extra="forbid")
    company_name: str = Field(min_length=2, max_length=200)

    @field_validator("company_name", mode="before")
    @classmethod
    def _company(cls, v):
        return _single_line(v)

    # Optional (plan 12.7): not every applicant has a company domain, and the work email may be a free-mail address. Empty or blank counts as
    # not given. When given it must be a real-looking bare domain; it is stored lower-case. Nothing downstream may assume it is there.
    official_domain: Optional[str] = None
    data_residency: DataResidency

    @field_validator("official_domain", mode="before")
    @classmethod
    def _domain(cls, v):
        if v is None:
            return None
        if not isinstance(v, str):
            raise ValueError("must be a bare domain such as example.com")
        v = v.strip().lower()
        if v == "":
            return None
        if not _DOMAIN_RE.fullmatch(v):
            raise ValueError("must be a bare domain such as example.com")
        return v


class Contact(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=2, max_length=120)
    work_email: EmailStr
    role: str = Field(min_length=2, max_length=120)

    @field_validator("name", "role", mode="before")
    @classmethod
    def _one_line(cls, v):
        return _single_line(v)
    phone: str = Field(pattern=r"^[0-9]{10}$")  # exactly 10 digits

    @field_validator("work_email")
    @classmethod
    def _email(cls, v: str) -> str:
        v = v.strip().lower()
        domain = v.rsplit("@", 1)[-1]
        # EmailStr checks syntax; also require a real-looking domain with an alphabetic TLD of 2+ letters
        if "." not in domain or not domain.rsplit(".", 1)[-1].isalpha() or len(domain.rsplit(".", 1)[-1]) < 2:
            raise ValueError("enter a valid email address")
        return v


class TenantSubmission(BaseModel):
    """Step 1 only. extra=forbid rejects any profile field."""
    model_config = ConfigDict(extra="forbid")
    organization: Organization
    contact: Contact
    website: str = ""  # honeypot, must stay empty
    captcha_token: str = Field(default="", max_length=4096)   # the provider's answer to the challenge (task G1); checked, never stored


# The database quota is the total GB for the tenant's managed databases: what the engine's POST /tenants takes as db_gb
# (rcloud-engine app/tenant_provisioning.py validate_quota: a whole number of at least 1; its own default is 10). No platform doc ties a size
# to a plan, so the default is the engine's. The upper bound is the portal's own sanity limit, not the engine's: ops can raise it with the
# engine's PATCH /tenants/{id}/quota later, so a mistyped extra zero is caught here instead of reserving terabytes.
DEFAULT_DB_QUOTA_GB = 10
MAX_DB_QUOTA_GB = 1000
# The most database storage a plan may be given (GB). Chosen with the product owner from the plans' object-storage allowance in
# platform/tenant-provisioning.md (Starter 10, Growth 50, Scale 200). Enforced when ops save a profile and again at approval (TenantService), not in the
# model, so a request stored before this rule still loads.
PLAN_MAX_DB_QUOTA_GB = {"starter": 10, "growth": 50, "scale": 200}


class ProvisioningProfile(BaseModel):
    """What ReLU actually provisions from: the plan (tenant-provisioning.md), the SSO provider
    (Keycloak IdP federation, keycloak.md) and the database quota (the engine's db_gb). All three are required to approve."""
    model_config = ConfigDict(extra="forbid")
    plan: Plan
    sso_provider: SsoProvider
    # StrictInt: 10 is accepted, "10", 10.5 and true are not (the engine is strict too, and a bool is an int in Python).
    # None means "not chosen": a request approved before B2 has none, and the panel says so instead of showing a made-up 10. When ops save a
    # profile without one, the service applies DEFAULT_DB_QUOTA_GB (see TenantService.with_default_quota), so every new approval has a number.
    db_quota_gb: Optional[StrictInt] = Field(default=None, ge=1, le=MAX_DB_QUOTA_GB)
    set_by: Optional[str] = None
    set_at: Optional[datetime] = None


class ProvisioningStep(BaseModel):
    """One job of the engine's create (the engine decides the names). `detail` is the engine's own text with anything that
    could be a password already removed (app/engine_client.py scrub): the portal must never hold the first admin's one-time password."""
    model_config = ConfigDict(extra="ignore")
    state: str                                  # pending | done | failed
    detail: Optional[str] = Field(default=None, max_length=300)


class Provisioning(BaseModel):
    """The state of creating the tenant in the real engine. `state` is what the portal knows, not what it hopes:
       not_started  nothing sent yet (or the engine is not configured)
       failed       the engine or the network refused or lost the call, or a job failed (see `error`); the request stays APPROVED and
                    the operator can press Approve again
       ready        the engine answered "created" with every job done
       (an older record may still say `requested`)"""
    model_config = ConfigDict(extra="ignore")
    state: str = "not_started"
    steps: dict[str, ProvisioningStep] = Field(default_factory=dict)
    error: Optional[str] = Field(default=None, max_length=300)
    attempts: int = 0
    # False when the failure is one that pressing Approve again cannot fix by itself. Kept for records already written; nothing retries on its own any more.
    retryable: Optional[bool] = None
    first_attempt_at: Optional[datetime] = None
    last_attempt_at: Optional[datetime] = None
    ready_at: Optional[datetime] = None


class Tenant(BaseModel):
    request_ref: str                      # REQ-0001: the portal's handle on the request, set on submit, never sent to the engine
    tenant_id: Optional[str] = None       # the slug ops choose at review (app/identity.py); None until then, locked at approval
    status: Status = Status.PENDING_REVIEW
    created_at: datetime
    updated_at: datetime
    decided_at: Optional[datetime] = None
    decided_by: Optional[str] = None
    decision_note: Optional[str] = None
    # Plan 12.6 (Q9): ops' note on a rejection goes to the applicant ONLY if ops marked it shareable. Private unless ticked; only ever true on
    # a rejection that has a note. Read it through app/applicant_view.py, the single place that decides what an applicant may see.
    decision_note_shareable: bool = False
    # Set once, by the applicant, when they press the confirm button on the page their emailed link opens (a POST: task B6, plan 12.6/12.7). It
    # proves they can read that inbox and nothing else: it does not approve anything and ops are not blocked by it. Written only by
    # TenantRepository.mark_email_verified, never by update(), so a stale full-record write can not undo it.
    email_verified_at: Optional[datetime] = None
    # What the engine said about creating this tenant (task D). Written only by the repository's targeted methods, never by update().
    provisioning: Optional["Provisioning"] = None
    organization: Organization
    contact: Contact
    provisioning_profile: Optional[ProvisioningProfile] = None


def _clean_note(v):
    """A note is what a person typed: trim it, and treat blank as 'no note'. Control characters other than newline/tab are refused, so a note
    cannot smuggle a header or terminal escape into the email it may later be put in."""
    if v is None:
        return None
    if not isinstance(v, str):
        raise ValueError("note must be text")
    v = v.strip()
    if v == "":
        return None
    if any(ord(ch) < 32 and ch not in "\n\t" for ch in v) or "\x7f" in v:
        raise ValueError("note must not contain control characters")
    return v


class DecisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    token: str
    action: Action
    tenant_id: Optional[str] = None        # approve: the slug to create (ignored for reject)
    profile: Optional[ProvisioningProfile] = None
    note: Optional[str] = Field(default=None, max_length=1000)
    note_shareable: StrictBool = False     # reject only: let the applicant see the note (a real boolean; "true" or 1 are refused)

    @field_validator("note", mode="before")
    @classmethod
    def _note(cls, v):
        return _clean_note(v)



class ManualDecisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Action
    tenant_id: Optional[str] = None        # approve: the slug to create (ignored for reject)
    note: Optional[str] = Field(default=None, max_length=1000)
    note_shareable: StrictBool = False     # reject only: let the applicant see the note (a real boolean; "true" or 1 are refused)

    @field_validator("note", mode="before")
    @classmethod
    def _note(cls, v):
        return _clean_note(v)
