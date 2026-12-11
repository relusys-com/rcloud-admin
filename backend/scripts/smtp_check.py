# Copyright (c) 2026 ReLU Technologies Private Limited. All rights reserved.
"""Task E5: send ONE real test message through the portal's own mailer, using the SMTP_* settings in the environment, to an address you give.

    python scripts/smtp_check.py you@your-own-address.example

Run it with the same environment as the portal (it refuses to run without the portal's required secrets, like the portal itself).
Uses app.mailer.send, so it exercises exactly what the portal does: verified TLS for SMTP_HOST, the same From / Reply-To rules. It sends a fixed
harmless message (no applicant data, no link) and prints only the outcome, never the password. Send it to a mailbox you can read, outside the
sending domain, then check: it arrived (not in spam), From is right, and the TLS line below says verified."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from email.message import EmailMessage  # noqa: E402

from app.config import Settings
from app.mailer import MailError, send


def main(to: str) -> int:
    s = Settings.from_env()
    if not s.smtp_host:
        print("SMTP_HOST is empty: nothing would be sent. Set SMTP_HOST, SMTP_PORT, SMTP_USER, SMTP_PASSWORD, SMTP_TLS, MAIL_FROM.")
        return 2
    m = EmailMessage()
    m["From"], m["To"], m["Subject"] = s.mail_from, to, "[ReLU] Tenant onboarding portal: SMTP test"
    m.set_content("This is a test message from the tenant onboarding portal. It contains no request data. You can delete it.")
    print(f"Sending via {s.smtp_host}:{s.smtp_port} tls={s.smtp_tls} as {s.mail_from} ...")
    try:
        send(s, m)
    except MailError as e:
        print(f"FAILED: {e}")
        return 1
    print("Accepted by the server. Now check the mailbox (and spam), the From address, and that you did not get a certificate warning.")
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 2 or "@" not in sys.argv[1]:
        sys.exit("usage: python scripts/smtp_check.py recipient@example.com")
    sys.exit(main(sys.argv[1]))
