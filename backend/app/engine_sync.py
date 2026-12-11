# Copyright (c) 2026 ReLU Technologies Private Limited. All rights reserved.
"""On approval, create the tenant and its admin login in the local rcloud-engine (POST /internal/local-tenants).

Local development only: the engine's local login (rcloud-engine app/local_login.py) is off unless enabled there. The call is
best-effort and never rolls back an approval; the outcome is recorded (engine_sync table) and shown to the operator, and the
approval can be re-sent. There is no password: the contact's email is the tenant's login.
"""
import logging
from dataclasses import dataclass
from typing import Optional

import httpx

from .config import Settings
from .domain import Tenant

log = logging.getLogger("engine_sync")


@dataclass
class SyncResult:
    state: str                      # "synced" | "failed" | "disabled"
    detail: str
    admin_email: str = ""
    created: bool = False



def sync_to_engine(s: Settings, t: Tenant, client: Optional[httpx.Client] = None) -> SyncResult:
    email = t.contact.work_email
    if not s.engine_url or not s.engine_service_secret:
        return SyncResult("disabled", "ENGINE_URL / ENGINE_SERVICE_SECRET are not set", email)
    if not t.tenant_id:
        return SyncResult("failed", "this request has no tenant id (ops set it when they approve)", email)
    prof = t.provisioning_profile
    body = {"tenant_id": t.tenant_id, "name": t.organization.company_name,
            "plan": prof.plan.value if prof else None, "sso": prof.sso_provider.value if prof else None,
            "admin_email": email, "admin_name": t.contact.name, "admin_role": t.contact.role, "permissions": s.engine_permissions}
    if prof and prof.db_quota_gb is not None:     # a request approved before quotas existed sends none: the engine then uses its own default
        body["db_gb"] = prof.db_quota_gb
    try:
        c = client or httpx.Client(timeout=10)
        r = c.post(f"{s.engine_url}/internal/local-tenants", json=body, headers={"x-service-secret": s.engine_service_secret})
    except httpx.HTTPError as e:
        log.warning("engine unreachable for %s: %s", t.request_ref, type(e).__name__)
        return SyncResult("failed", f"engine unreachable ({type(e).__name__})", email)
    if r.status_code == 201:
        j = r.json()
        return SyncResult("synced", "created in the engine" if j.get("created") else "already in the engine, grants updated",
                          email, bool(j.get("created")))
    detail = {401: "engine refused the service secret", 404: "engine local login is switched off",
              409: "that email already belongs to another tenant in the engine", 503: "engine local login is not configured"}.get(
        r.status_code, f"engine answered {r.status_code}")
    log.warning("engine sync failed for %s: %s", t.request_ref, detail)
    return SyncResult("failed", detail, email)
