# Copyright (c) 2026 ReLU Technologies Private Limited. All rights reserved.
"""Signed single-use action links (spec 5.3)."""
import hashlib
import hmac
import uuid
from datetime import timedelta

import jwt

from .domain import Action, utcnow


class TokenError(Exception):
    pass


def email_fingerprint(email: str) -> str:
    """A short, non-reversible tag of an address. A confirm link carries it, so a link only ever verifies the address it was sent to: if the
    address on a request ever changed, the old link would stop working instead of verifying the new one."""
    return hashlib.sha256(email.strip().lower().encode()).hexdigest()[:16]


class TokenService:
    def __init__(self, secret: str, ttl_hours: int, confirm_ttl_hours: int = 72):
        self._secret = secret
        self._ttl = timedelta(hours=ttl_hours)
        self._confirm_ttl = timedelta(hours=confirm_ttl_hours)
        # Confirm links are signed with a key DERIVED from the secret for that one purpose. A decision (approve/reject) link therefore can not be
        # presented as a confirm link, and a confirm link can not be presented as a decision link, at the signature level and not only by a claim.
        self._confirm_key = hmac.new(secret.encode(), b"tenant-onboarding-portal/confirm-email/v1", hashlib.sha256).hexdigest()

    def sign(self, tenant_id: str, action: Action) -> str:
        now = utcnow()
        return jwt.encode(
            {"tenant_id": tenant_id, "action": action.value, "jti": uuid.uuid4().hex,
             "iat": int(now.timestamp()), "exp": int((now + self._ttl).timestamp())},
            self._secret, algorithm="HS256")

    def verify(self, token: str) -> dict:
        try:
            c = jwt.decode(token, self._secret, algorithms=["HS256"],
                           options={"require": ["exp", "jti", "tenant_id", "action"]})
        except jwt.ExpiredSignatureError as e:
            raise TokenError("link expired") from e
        except jwt.PyJWTError as e:
            raise TokenError("invalid link") from e
        if c["action"] not in (a.value for a in Action):
            raise TokenError("invalid link")
        return c

    # ---- confirm-email links (task B6) ----
    def sign_confirm(self, request_ref: str, email: str) -> str:
        now = utcnow()
        return jwt.encode(
            {"purpose": "confirm-email", "ref": request_ref, "eh": email_fingerprint(email), "jti": uuid.uuid4().hex,
             "iat": int(now.timestamp()), "exp": int((now + self._confirm_ttl).timestamp())},
            self._confirm_key, algorithm="HS256")

    def verify_confirm(self, token: str) -> dict:
        """The claims of a valid, unexpired confirm link. TokenError("expired") only for a link that WAS genuine; anything else is "invalid"."""
        try:
            c = jwt.decode(token, self._confirm_key, algorithms=["HS256"], options={"require": ["exp", "purpose", "ref", "eh"]})
        except jwt.ExpiredSignatureError as e:
            raise TokenError("expired") from e
        except jwt.PyJWTError as e:
            raise TokenError("invalid") from e
        if c.get("purpose") != "confirm-email" or not isinstance(c.get("ref"), str) or not isinstance(c.get("eh"), str):
            raise TokenError("invalid")
        return c
