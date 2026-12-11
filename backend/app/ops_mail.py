# Copyright (c) 2026 ReLU Technologies Private Limited. All rights reserved.
"""The email to ops after an approval (task B7, plan 12.1 and 12.8): the details a person needs to create the tenant by hand, and the tenant id.

It goes to OPS_EMAIL, a mailbox ops read. It is the one place the admin contact is spelled out together with the tenant; the LOG line for the same
event carries none of it (app/approved_details.py). It never includes ops' private decision note, and never a password or a secret: the portal holds
none, and the person creating the tenant must not be sent a link that acts on an account.

It also says plainly what the portal has NOT done, so nobody assumes a tenant exists: in v1 this email IS the hand-off.
"""
from email.message import EmailMessage
from html import escape
from typing import Optional

from .approved_details import ops_handoff
from .config import Settings
from .domain import Tenant
from .engine_sync import SyncResult


def _subject(text: str, limit: int = 120) -> str:
    one = " ".join(text.split())
    return one if len(one) <= limit else one[: limit - 3].rstrip() + "..."


def _real_engine_line(t: Tenant) -> Optional[str]:
    """What the REAL engine has been asked and has said, in one honest sentence, or None when the real engine is not in use."""
    prov = t.provisioning
    if prov is None or prov.state == "not_started":
        return None
    if prov.state == "ready":
        return "The engine answered that the tenant is created, every job done. The tenant exists."
    return (f"The portal asked the engine to create it and that did not finish ({prov.error or 'no reason given'}). The operator who pressed Approve saw this "
            "and can press Approve again: the engine continues from where it stopped.")


def _engine_line(sync: Optional[SyncResult]) -> tuple[str, str]:
    """What happened with the local engine hand-off, in one honest sentence (text, html). None = the portal was not set up to try."""
    if sync is None or sync.state == "disabled":
        return ("The portal is not connected to an engine, so NOTHING has been created. Create the tenant by hand.",) * 2
    if sync.state == "synced":
        return ("The tenant and its login were created in the engine this portal is connected to (a development engine). "
                "That is not the production platform: create the real tenant by hand.",) * 2
    return (f"The portal tried to send this to its engine and it failed ({sync.detail}). Nothing has been created. Create the tenant by hand.",) * 2


def build_approved_ops_email(s: Settings, t: Tenant, sync: Optional[SyncResult] = None) -> EmailMessage:
    d = ops_handoff(t)
    review = f"{s.app_base_url.rstrip('/')}/admin/requests"
    quota = f"{d['db_quota_gb']} GB" if d["db_quota_gb"] is not None else "not set (approved before quotas existed; the engine's default is 10 GB)"
    confirmed = "yes" if d["email_confirmed"] else "NOT YET: the applicant has not pressed the confirm link"
    real = _real_engine_line(t)
    engine_text, engine_html = (real, real) if real else _engine_line(sync)
    rows = [
        ("Tenant ID", d["tenant_id"]), ("Request reference", d["request_ref"]), ("Company", d["company_name"]),
        ("Official domain", d["official_domain"] or "not given"), ("Data residency", d["data_residency"]),
        ("First admin: name", d["admin_name"]), ("First admin: email", d["admin_email"]), ("Email confirmed by the applicant", confirmed),
        ("First admin: role", d["admin_role"]), ("First admin: phone", d["admin_phone"]),
        ("Plan", d["plan"]), ("Sign-in method", d["sso_provider"]), ("Database quota", quota), ("Approved by", d["approved_by"]),
    ]
    steps = ["Create the tenant with the tenant ID above (this becomes the realm, the tenant-<id> group and <id>.t.relucloud.in).",
             "Create the first admin with the email above, and set the database quota.",
             "Tell the applicant when it is ready. They have been told the request is approved and that their account is being set up; "
             "they have not been given a password or a date."]
    text = "\n".join([f"Approved: tenant {d['tenant_id']} ({d['request_ref']})", "",
                      *[f"{k}: {v}" for k, v in rows], "",
                      "What the portal did", engine_text, "",
                      "What to do", *[f"  {i}. {x}" for i, x in enumerate(steps, 1)], "",
                      f"Review page: {review}", "",
                      "No password or secret is in this message: the portal holds none. Ops' private decision note is not included."])
    table = "".join(f"<tr><td style='padding:3px 14px 3px 0;color:#666;white-space:nowrap'>{escape(k)}</td><td>{escape(str(v))}</td></tr>" for k, v in rows)
    todo = "".join(f"<li style='margin-bottom:4px'>{escape(x)}</li>" for x in steps)
    html = ("<div style='font-family:Arial,sans-serif;font-size:14px;line-height:1.5;color:#111'>"
            f"<h3 style='margin:0 0 12px'>Approved: tenant <code>{escape(d['tenant_id'])}</code> ({escape(d['request_ref'])})</h3>"
            f"<table role='presentation'>{table}</table>"
            f"<p style='margin:16px 0 4px'><b>What the portal did</b></p><p style='margin:0'>{escape(engine_html)}</p>"
            f"<p style='margin:16px 0 4px'><b>What to do</b></p><ol style='margin:0;padding-left:20px'>{todo}</ol>"
            f"<p style='margin:16px 0 0'><a href='{escape(review, quote=True)}'>Open the review page</a></p>"
            "<p style='margin:12px 0 0;font-size:12px;color:#666'>No password or secret is in this message: the portal holds none. "
            "Ops' private decision note is not included.</p></div>")
    m = EmailMessage()
    m["Subject"] = _subject(f"[ReLU] Approved: create tenant {d['tenant_id']} ({d['request_ref']})")
    m["From"], m["To"] = s.mail_from, s.ops_email or "ops@localhost"
    m["Auto-Submitted"] = "auto-generated"
    m.set_content(text)
    m.add_alternative(html, subtype="html")
    return m
