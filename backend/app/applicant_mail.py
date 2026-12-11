# Copyright (c) 2026 ReLU Technologies Private Limited. All rights reserved.
"""The messages to the APPLICANT (plan 12.6): received, approved, rejected.

    1  on submit      "Request received" and the request reference                       (the confirm-email link is task B6)
    2  on approval    "Approved", the reference and the tenant id; the account is being set up
    -  on rejection   one message in place of 2; ops' note only if it was marked shareable

Every fact in a message comes from applicant_view() and nowhere else (see app/applicant_view.py), so a private note, who decided, the trust
line or the profile cannot reach an applicant by someone forgetting a check here. The applicant's own name is used to greet them; their email
is the recipient. There is never a password, a secret or a link that acts on the account in any of these: the portal does not hold one.

All text is plain: every value is a single line of text (the models refuse line breaks), and the HTML part escapes everything it prints.
"""
from email.message import EmailMessage
from html import escape
from typing import Optional

from .applicant_view import applicant_view
from .config import Settings
from .domain import APPROVED_STATUSES, Status, Tenant

SUBJECT_MAX = 120


def _subject(text: str) -> str:
    """One line, bounded. Values reaching here are already single-line; this is the last guard before a header."""
    one = " ".join(text.split())
    return one if len(one) <= SUBJECT_MAX else one[: SUBJECT_MAX - 3].rstrip() + "..."


def _message(s: Settings, t: Tenant, subject: str, text_lines: list[str], html_lines: list[str]) -> EmailMessage:
    m = EmailMessage()
    m["Subject"] = _subject(subject)
    m["From"], m["To"] = s.mail_from, t.contact.work_email
    if s.reply_to:
        m["Reply-To"] = s.reply_to
    m["Auto-Submitted"] = "auto-generated"            # RFC 3834: an automatic reply, so autoresponders do not answer it
    m["X-Auto-Response-Suppress"] = "All"
    sign = "The ReLU Cloud team"
    m.set_content("\n".join(text_lines + ["", sign, "", "This is an automatic message about your request. Please do not forward it."]))
    body = "".join(f"<p style='margin:0 0 12px'>{h}</p>" for h in html_lines)
    m.add_alternative(
        "<div style='font-family:Arial,sans-serif;font-size:14px;line-height:1.5;color:#111'>" + body +
        f"<p style='margin:16px 0 0'>{escape(sign)}</p>"
        "<p style='margin:12px 0 0;font-size:12px;color:#666'>This is an automatic message about your request. Please do not forward it.</p></div>",
        subtype="html")
    return m


def build_received(s: Settings, t: Tenant, confirm_url: Optional[str] = None) -> EmailMessage:
    """Message 1. With confirm_url it carries the link that opens the confirm page (task B6). The link only OPENS a page: nothing happens until
    the applicant presses the button there, so a mail scanner that fetches it verifies nothing (plan 12.6)."""
    v = applicant_view(t)
    ref, name, company = v["request_ref"], t.contact.name, v["company_name"]
    text = [f"Hello {name},", "", f"Thank you. We have received the onboarding request for {company}.", "",
            f"Your reference: {ref}", "Please quote it if you contact us about this request."]
    html = [f"Hello {escape(name)},", f"Thank you. We have received the onboarding request for <b>{escape(company)}</b>.",
            f"Your reference: <b>{escape(ref)}</b><br>Please quote it if you contact us about this request."]
    if confirm_url:
        text += ["", "Please confirm that this is your email address. Open this link and press the confirm button on the page:", confirm_url,
                 "If you did not make this request, ignore this message and no action is needed."]
        html += ["Please confirm that this is your email address. Open the link below and press the confirm button on the page:",
                 f"<a href='{escape(confirm_url, quote=True)}' style='display:inline-block;padding:10px 18px;background:#4f46e5;color:#fff;"
                 "text-decoration:none;border-radius:6px'>Confirm my email address</a>",
                 f"<span style='font-size:12px;color:#666'>Or copy this address into your browser:<br>{escape(confirm_url)}</span>",
                 "If you did not make this request, ignore this message and no action is needed."]
    text += ["", "Our team will review the request and write to you with the outcome."]
    html += ["Our team will review the request and write to you with the outcome."]
    return _message(s, t, f"We received your request ({ref})", text, html)


def build_approved(s: Settings, t: Tenant) -> EmailMessage:
    v = applicant_view(t)
    if v["status"] != Status.APPROVED.value or not v.get("tenant_id"):
        raise ValueError("an approval message needs an approved request that has a tenant id")
    ref, tid, name, company = v["request_ref"], v["tenant_id"], t.contact.name, v["company_name"]
    return _message(
        s, t, f"Your request is approved ({ref})",
        [f"Hello {name},", "", f"Good news: the onboarding request for {company} has been approved.", "",
         f"Your reference: {ref}", f"Your tenant ID: {tid}", "",
         "We are now setting up your account. We will contact you with the next steps. This message does not contain a password."],
        [f"Hello {escape(name)},", f"Good news: the onboarding request for <b>{escape(company)}</b> has been approved.",
         f"Your reference: <b>{escape(ref)}</b><br>Your tenant ID: <b>{escape(tid)}</b>",
         "We are now setting up your account. We will contact you with the next steps. This message does not contain a password."])


def build_rejected(s: Settings, t: Tenant) -> EmailMessage:
    v = applicant_view(t)
    if v["status"] != Status.REJECTED.value:
        raise ValueError("a rejection message needs a rejected request")
    ref, name, company = v["request_ref"], t.contact.name, v["company_name"]
    note: Optional[str] = v.get("note")          # present only when ops marked it shareable; nothing else may add one
    text = [f"Hello {name},", "", f"Thank you for your interest. We are unable to approve the onboarding request for {company} at this time.", "",
            f"Your reference: {ref}"]
    html = [f"Hello {escape(name)},",
            f"Thank you for your interest. We are unable to approve the onboarding request for <b>{escape(company)}</b> at this time.",
            f"Your reference: <b>{escape(ref)}</b>"]
    if note:
        text += ["", "A note from our team:", note]
        html += ["A note from our team:", f"<span style='white-space:pre-wrap'>{escape(note)}</span>"]
    return _message(s, t, f"About your request ({ref})", text, html)


def build_ready(s: Settings, t: Tenant) -> EmailMessage:
    """Message 3 (plan 12.6, task D5): the tenant has been created. A PLAIN notice. It contains no password and no username: the portal never holds the
    first admin's one-time password and must never relay one. The engine mails that itself, to the new admin. What this message does carry is the tenant id
    and, when CONSOLE_URL is set, the address of the console to sign in at. That address is the same for everyone and is not a secret, and it is a plain
    page address with nothing in it that identifies or signs in the person."""
    v = applicant_view(t)
    if v["status"] != Status.READY.value or not v.get("tenant_id"):
        raise ValueError("a ready message needs a READY request that has a tenant id")
    ref, tid, name, company = v["request_ref"], v["tenant_id"], t.contact.name, v["company_name"]
    console = s.console_url
    if console:
        how = ["Sign in here: " + console, "Your tenant ID is the one above. Your username and first password are in a separate message from the platform, sent to this address.",
               "This message does not contain a password."]
        how_html = [f"Sign in here: <a href='{escape(console, quote=True)}'>{escape(console)}</a>",
                    "Your tenant ID is the one above. Your username and first password are in a separate message from the platform, sent to this address.",
                    "This message does not contain a password."]
    else:
        how = ["We will send you, separately, what you need to sign in for the first time. This message does not contain a password or a sign-in link."]
        how_html = list(how)
    return _message(
        s, t, f"Your account is ready ({ref})",
        [f"Hello {name},", "", f"Your account for {company} has been created.", "",
         f"Your reference: {ref}", f"Your tenant ID: {tid}", "",
         *how],
        [f"Hello {escape(name)},", f"Your account for <b>{escape(company)}</b> has been created.",
         f"Your reference: <b>{escape(ref)}</b><br>Your tenant ID: <b>{escape(tid)}</b>",
         *how_html])
