# Copyright (c) 2026 ReLU Technologies Private Limited. All rights reserved.
"""CAPTCHA check for the public form (task G1). The browser solves a challenge shown by the provider and sends the resulting token; this module asks the
provider (server to server) whether the token is good. The secret never leaves the server, is never logged, and is never in an error message.

Fails CLOSED: if the provider cannot be reached or answers anything unexpected, the submission is refused (the applicant is asked to try again) rather
than let through, so taking the provider's check offline cannot be used to get past it. A token is good for one check only (the provider enforces that)."""
import logging
from typing import Callable, Optional

import httpx

from .config import CAPTCHA_PROVIDERS, Settings, captcha_needed

log = logging.getLogger("captcha")
TOKEN_MAX = 4096


class CaptchaVerifier:
    def __init__(self, s: Settings, http: Optional[httpx.Client] = None):
        self._provider = s.captcha_provider
        self._secret = s.captcha_secret
        self.required = captcha_needed(s)
        self.site_key = s.captcha_site_key
        self._http = http or httpx.Client(timeout=5.0)

    @property
    def enabled(self) -> bool:
        return bool(self._secret and self.site_key)

    def public(self) -> dict:
        """What the page may know: whether to show a challenge, which provider, and the PUBLIC site key. Never the secret."""
        if not self.enabled:
            return {"enabled": False}
        return {"enabled": True, "provider": self._provider, "site_key": self.site_key, "script": CAPTCHA_PROVIDERS[self._provider][1],
                "global": CAPTCHA_PROVIDERS[self._provider][2]}

    def check(self, token: Optional[str], remote_ip: Optional[str] = None) -> bool:
        """True when the submission may go on. Not enabled and not required: True. Required or enabled and no good token: False."""
        if not self.enabled:
            return not self.required
        if not isinstance(token, str) or not token or len(token) > TOKEN_MAX:
            return False
        data = {"secret": self._secret, "response": token}
        if remote_ip and remote_ip != "unknown":
            data["remoteip"] = remote_ip
        try:
            r = self._http.post(CAPTCHA_PROVIDERS[self._provider][0], data=data)
            ok = r.status_code == 200 and r.json().get("success") is True
        except Exception as e:  # noqa: BLE001 - any failure to ask is a refusal; log the kind of failure only (the exception text can carry the request body)
            log.warning("captcha check could not be completed (%s); refusing the submission", type(e).__name__)
            return False
        return bool(ok)
