# Copyright (c) 2026 ReLU Technologies Private Limited. All rights reserved.
"""What the APPLICANT may be told about their request (plan 12.6). The single place that decides it.

The applicant gets only what is returned here. Anything that builds a message or a page for the applicant (task B5's emails, the confirm-email
page) must take its content from this function and nowhere else, so a private field can never reach them by someone forgetting a check.

Never included, whatever is stored: ops' decision note unless it was marked shareable on a rejection, who decided (decided_by), the trust line,
the provisioning profile, the engine hand-off state, and the contact and organisation details of anyone else. The applicant is given their own
request reference and, once approved, the tenant id.
"""
from typing import Optional

from .domain import APPROVED_STATUSES, Status, Tenant


def applicant_view(t: Tenant) -> dict:
    out: dict = {"request_ref": t.request_ref, "status": t.status.value, "company_name": t.organization.company_name}
    if t.status in APPROVED_STATUSES and t.tenant_id:
        out["tenant_id"] = t.tenant_id
    if t.status == Status.REJECTED:
        note = shareable_note(t)
        if note:
            out["note"] = note
    return out


def shareable_note(t: Tenant) -> Optional[str]:
    """ops' note, but only for a rejection whose note was explicitly marked shareable. Otherwise None, always. Re-checks every condition rather than
    trusting the stored flag alone, so a record edited by hand or written by an older version cannot leak a note."""
    if t.status != Status.REJECTED or not t.decision_note_shareable:
        return None
    note = (t.decision_note or "").strip()
    return note or None
