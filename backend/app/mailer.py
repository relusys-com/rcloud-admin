# Copyright (c) 2026 ReLU Technologies Private Limited. All rights reserved.
"""Email: SMTP when configured, otherwise log the message (dev fallback)."""
import logging
import smtplib
import ssl
from email.message import EmailMessage
from html import escape
from typing import Optional

from .config import Settings
from .domain import Tenant

log = logging.getLogger("mailer")


def build_ops_email(s: Settings, t: Tenant, approve_tok: str, reject_tok: str) -> EmailMessage:
    base = s.app_base_url.rstrip("/")
    a = f"{base}/admin/decision?token={approve_tok}"
    r = f"{base}/admin/decision?token={reject_tok}"
    o, c = t.organization, t.contact
    domain = o.official_domain or "not given"
    text = (f"New tenant onboarding request {t.request_ref}\n\n"
            f"Company: {o.company_name}\nDomain: {domain}\nResidency: {o.data_residency.value}\n"
            f"Contact: {c.name} <{c.work_email}>, {c.role}, {c.phone}\n\n"
            f"Review (approve): {a}\nReview (reject): {r}\n")
    rows = "".join(f"<tr><td style='padding:4px 12px 4px 0;color:#666'>{k}</td><td>{escape(v)}</td></tr>" for k, v in [
        ("Company", o.company_name), ("Domain", domain), ("Residency", o.data_residency.value),
        ("Contact", f"{c.name} <{c.work_email}>"), ("Role", c.role), ("Phone", c.phone)])
    btn = "display:inline-block;padding:10px 18px;color:#fff;text-decoration:none;border-radius:6px;margin-right:8px;background:"
    html = (f"<table role='presentation' style='font-family:Arial,sans-serif;font-size:14px'>"
            f"<tr><td><h3>New onboarding request {t.request_ref}</h3></td></tr><tr><td><table>{rows}</table></td></tr>"
            f"<tr><td style='padding-top:16px'><a href='{a}' style='{btn}#4f46e5'>Review &amp; approve</a>"
            f"<a href='{r}' style='{btn}#b45309'>Review &amp; reject</a></td></tr></table>")
    m = EmailMessage()
    name = o.company_name if len(o.company_name) <= 60 else o.company_name[:57].rstrip() + "..."     # an applicant picks this text: keep the subject readable
    m["Subject"] = f"[ReLU] Tenant onboarding request: {name} ({t.request_ref})"
    m["From"], m["To"] = s.mail_from, s.ops_email or "ops@localhost"
    m.set_content(text)
    m.add_alternative(html, subtype="html")
    return m


class MailError(Exception):
    """The message could not be handed to the mail server. The text never includes the SMTP password."""


def _masked(addr) -> str:
    """An address for the log: the first letter and the domain, never the whole address (an applicant's address is contact detail, task B7)."""
    a = str(addr or "")
    local, _, domain = a.rpartition("@")
    return f"{local[:1]}***@{domain}" if local else "***"


def send(s: Settings, m: EmailMessage, tls_context: Optional[ssl.SSLContext] = None) -> None:
    """Hand one message to the SMTP server. With no SMTP_HOST it only logs (development). TLS is verified: the server's certificate must be valid
    for its host name (the standard library's default does NOT check this), so credentials and mail cannot be read or altered on the way.
    Raises MailError on any failure; callers decide whether that matters (ops mail and applicant mail never roll back a request)."""
    if not s.smtp_host:
        log.info("SMTP not configured; email not sent. To=%s Subject=%s", _masked(m["To"]), m["Subject"])
        return
    ctx = tls_context or ssl.create_default_context()
    try:
        if s.smtp_tls == "ssl":
            smtp = smtplib.SMTP_SSL(s.smtp_host, s.smtp_port, timeout=15, context=ctx)
        else:
            smtp = smtplib.SMTP(s.smtp_host, s.smtp_port, timeout=15)
        with smtp:
            if s.smtp_tls == "starttls":
                smtp.starttls(context=ctx)           # raises if the server does not offer it: mail is never sent in clear by accident
            if s.smtp_user:
                smtp.login(s.smtp_user, s.smtp_pass)
            refused = smtp.send_message(m)
            if refused:
                raise MailError(f"the server refused {len(refused)} recipient(s)")
    except MailError:
        raise
    except (smtplib.SMTPException, ssl.SSLError, OSError) as e:
        # type and a short reason only: never the exception text of an auth failure's reply, and never the password
        raise MailError(f"{type(e).__name__}: {str(e)[:120].replace(s.smtp_pass, '***') if s.smtp_pass else str(e)[:120]}") from e
