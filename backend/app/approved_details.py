# Copyright (c) 2026 ReLU Technologies Private Limited. All rights reserved.
"""What the person who creates the tenant needs, after an approval (plan 12.1, 12.8; task B7).

Two different audiences, so two different shapes:

  provisioning_event(t)   what goes to the LOG (the hook). The plan: "Logs carry the request reference only, never contact details." So: the
                          reference, the tenant id, the plan, the sign-in method and the quota. No name, email, phone, company or note.
  ops_handoff(t)          what goes in the EMAIL to ops (a mailbox ops read, not a log): everything a person needs to create the tenant by hand,
                          including the admin contact. Still never the private decision note: that is ops' own remark, already in the review page.

Both are built from the request in ONE place so the two can never drift into saying different things about the same tenant.
"""
from typing import Optional

from .domain import APPROVED_STATUSES, Plan, SsoProvider, Status, Tenant

PLAN_LABEL = {Plan.STARTER: "Starter", Plan.GROWTH: "Growth", Plan.SCALE: "Scale"}
SSO_LABEL = {
    SsoProvider.OIDC: "OIDC (e.g. Entra ID, Google Workspace, Okta)", SsoProvider.SAML: "SAML 2.0", SsoProvider.LDAP: "LDAP / Active Directory",
    SsoProvider.RADIUS: "RADIUS", SsoProvider.KEYCLOAK_BUILTIN: "Keycloak built-in users",
}


class NotApproved(ValueError):
    """The request is not an approved one that has everything needed to create a tenant."""


def _require_approved(t: Tenant) -> None:
    if t.status not in APPROVED_STATUSES:
        raise NotApproved("not an approved request")
    if not t.tenant_id:
        raise NotApproved("an approved request has no tenant id")
    if t.provisioning_profile is None:
        raise NotApproved("an approved request has no profile")


def provisioning_event(t: Tenant) -> dict:
    """The log line for the hook. No personal data, no note, no company name (plan 12.7: logs carry the reference only)."""
    _require_approved(t)
    p = t.provisioning_profile
    return {
        "event": "tenant.approved",
        "request_ref": t.request_ref,
        "tenant_id": t.tenant_id,
        "plan": p.plan.value,
        "sso_provider": p.sso_provider.value,
        "db_quota_gb": p.db_quota_gb,
        "email_verified": t.email_verified_at is not None,
    }


def ops_handoff(t: Tenant) -> dict:
    """The facts for the ops email, as plain strings, in the order a person will work through them."""
    _require_approved(t)
    p, o, c = t.provisioning_profile, t.organization, t.contact
    return {
        "request_ref": t.request_ref,
        "tenant_id": t.tenant_id,
        "company_name": o.company_name,
        "official_domain": o.official_domain,
        "data_residency": o.data_residency.value,
        "admin_name": c.name,
        "admin_email": c.work_email,
        "admin_role": c.role,
        "admin_phone": c.phone,
        "email_confirmed": t.email_verified_at is not None,
        "plan": PLAN_LABEL[p.plan],
        "sso_provider": SSO_LABEL[p.sso_provider],
        "db_quota_gb": p.db_quota_gb,                         # None for a request approved before quotas existed
        "approved_by": t.decided_by or "unknown",
    }
