# Copyright (c) 2026 ReLU Technologies Private Limited. All rights reserved.
"""Provisioning hook: logging stub in v1, Terraform/IaC trigger in v2.

The log line carries the request reference and the technical facts only (plan 12.7: "Logs carry the request reference only, never contact
details"). The applicant's name, email, phone and company, and ops' private note, are NOT logged: the person creating the tenant gets them by
email (task B7, app/ops_mail.py), which is a mailbox, not a log that is shipped and kept.
"""
import json
import logging

from .approved_details import NotApproved, provisioning_event
from .domain import Tenant, utcnow

log = logging.getLogger("provisioning")


def trigger_provisioning_hook(tenant: Tenant) -> None:
    """Idempotent; must never fail the approval itself."""
    try:
        log.info(json.dumps({**provisioning_event(tenant), "timestamp": utcnow().isoformat()}))
    except NotApproved:
        log.error("provisioning hook called for %s which is not a complete approval", tenant.request_ref)
    except Exception:  # noqa: BLE001
        log.exception("provisioning hook failed for %s", tenant.request_ref)
