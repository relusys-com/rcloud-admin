# Copyright (c) 2026 ReLU Technologies Private Limited. All rights reserved.
"""The review page's trust line (plan 12.7): how far the applicant's email can be trusted to belong to the company.

    company_email   the email's domain is the official domain, or a subdomain of it
    mismatch        a domain was given but the email is on a different one: warn ops, never block the request
    free_mail       a well-known public mailbox provider, so the address says nothing about the company
    no_domain       no official domain was given and the address is not a free-mail one

It is advice for the person reviewing. It decides nothing, blocks nothing and is never shown to the applicant. The check on the confirm-email
link (task B6) is separate: that proves the applicant reads the inbox, not that it belongs to the company.
"""
from typing import Optional

# Public mailbox providers. There is no standard list and none exists elsewhere in the platform's repos, so this is a short, conservative one:
# a missing provider shows as "No domain given" (the same manual check applies), never as a false "Company email".
FREE_MAIL_DOMAINS = frozenset({
    "gmail.com", "googlemail.com", "yahoo.com", "yahoo.in", "yahoo.co.in", "ymail.com", "rocketmail.com", "outlook.com", "outlook.in",
    "hotmail.com", "hotmail.co.in", "live.com", "live.in", "msn.com", "icloud.com", "me.com", "mac.com", "aol.com", "proton.me",
    "protonmail.com", "pm.me", "zoho.com", "zohomail.in", "gmx.com", "gmx.net", "mail.com", "yandex.com", "rediffmail.com",
    "fastmail.com", "tutanota.com", "tuta.io", "hey.com",
})


def _domain_of(email: str) -> str:
    return email.rsplit("@", 1)[-1].strip().lower()


def trust_level(work_email: str, official_domain: Optional[str]) -> str:
    """One of company_email, mismatch, free_mail, no_domain. A free-mail address is never a company email, even if the applicant typed that
    provider as their 'official domain'."""
    mail = _domain_of(work_email)
    if mail in FREE_MAIL_DOMAINS:
        return "free_mail"
    if not official_domain:
        return "no_domain"
    official = official_domain.strip().lower()
    if mail == official or mail.endswith("." + official):
        return "company_email"
    return "mismatch"


TRUST_TEXT = {
    "company_email": "Company email: the address is on the official domain.",
    "mismatch": "Domain mismatch: the email is on a different domain from the official domain given. Check before approving.",
    "free_mail": "Free-mail address: it says nothing about the company. Check the company another way before approving.",
    "no_domain": "No domain given. Check the company another way before approving.",
}
