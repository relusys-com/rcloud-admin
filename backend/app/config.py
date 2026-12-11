# Copyright (c) 2026 ReLU Technologies Private Limited. All rights reserved.
"""Environment-driven settings, validated at start-up (spec section 8)."""
import os
import re
from dataclasses import dataclass, field
from typing import Optional
from urllib.parse import urlsplit


def _csv(v: str) -> list[str]:
    return [x.strip() for x in v.split(",") if x.strip()]


@dataclass
class Settings:
    env: str = "development"
    app_base_url: str = "http://localhost:5173"
    action_token_secret: str = ""
    action_token_ttl_hours: int = 168
    confirm_token_ttl_hours: int = 72   # how long the applicant's confirm-email link works
    ops_email: str = ""
    mail_from: str = "onboarding@localhost"
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_pass: str = ""
    smtp_tls: str = "starttls"      # starttls (port 587, the default) | ssl (implicit TLS, port 465) | none (local test servers only)
    reply_to: str = ""              # where an applicant's reply should go; empty = no Reply-To header
    applicant_mail: bool = True     # set APPLICANT_MAIL=false to stop all messages to applicants (ops mail is unaffected)
    data_dir: str = "./data"
    cors_origins: list[str] = field(default_factory=lambda: ["http://localhost:5173"])
    rate_limit_per_minute: int = 5
    # Public-form protection (task G). CAPTCHA: the browser solves a challenge from the provider, and the portal checks the answer with the provider (server side)
    # before storing anything. Turnstile and hCaptcha use the same check, so the provider is a setting. Required in production unless CAPTCHA_REQUIRED=false.
    captcha_provider: str = "turnstile"
    captcha_site_key: str = ""      # public: the page needs it to show the challenge
    captcha_secret: str = ""        # private: only the portal's check uses it. Never logged, never sent to the browser.
    captcha_required: Optional[bool] = None    # None = required exactly when APP_ENV=production
    embed_origins: list[str] = field(default_factory=list)   # other sites allowed to post the public form from a browser: exact origins, no wildcard
    per_address_per_hour: int = 3   # how many requests one applicant email address may start per hour (stops using the form to mail someone else)
    database_url: str = ""          # postgresql://user:pass@host:port/tenant_onboarding ; empty = JSON file in data_dir
    engine_api_url: str = ""        # the REAL engine's base address (task D). Empty = the portal does not call it.
    hub_features_secret: str = ""   # shared with the hub backend: lets it read which hub entries are switched on (GET /api/internal/hub-features). Empty = the route does not exist.
    console_url: str = ""           # where a new tenant signs in (the hub console, e.g. https://web.p.relucloud.in). Put in the "ready" email. Empty = no link.
    engine_create_timeout_seconds: int = 2100   # how long one Approve waits for the engine to finish making the tenant (the gateway must allow at least this)
    engine_url: str = ""            # local rcloud-engine, e.g. http://127.0.0.1:8100 ; empty = approvals are not sent anywhere
    engine_service_secret: str = ""
    engine_permissions: list[str] = field(default_factory=lambda: ["deploy.apps", "view.databases", "view.functions"])
    # Keycloak sign-in for the admin pages (task C). All three of url/realm/client_id set = Keycloak mode; none set = the built-in login (development only).
    keycloak_url: str = ""          # the Keycloak base INCLUDING its path, e.g. https://keycloak.p.relucloud.in/auth
    keycloak_realm: str = ""        # the realm that holds the operator accounts (plan Q14: relucloud)
    keycloak_client_id: str = ""    # the portal's own PUBLIC client (authorization code + PKCE)
    keycloak_audience: str = ""     # what the token's aud must contain; defaults to the client id (the client carries an audience mapper)
    admin_roles: list[str] = field(default_factory=lambda: ["platform-admins", "platform-ops"])   # either one grants the same access (plan A6)
    admin_username: str = "admin"
    admin_password: str = ""
    session_secret: str = ""
    session_ttl_hours: int = 8

    @property
    def keycloak_enabled(self) -> bool:
        return bool(self.keycloak_url and self.keycloak_realm and self.keycloak_client_id)

    @property
    def keycloak_issuer(self) -> str:
        """The ONLY issuer accepted. Built from settings, never from a token, so a token from any other realm is refused."""
        return f"{self.keycloak_url.rstrip('/')}/realms/{self.keycloak_realm}"

    @property
    def keycloak_jwks_url(self) -> str:
        return f"{self.keycloak_issuer}/protocol/openid-connect/certs"

    @property
    def audience(self) -> str:
        return self.keycloak_audience or self.keycloak_client_id

    @property
    def is_prod(self) -> bool:
        return self.env == "production"

    @classmethod
    def from_env(cls) -> "Settings":
        e = os.environ.get
        s = cls(
            env=e("APP_ENV", "development"),
            app_base_url=e("APP_BASE_URL", "http://localhost:5173"),
            action_token_secret=e("ACTION_TOKEN_SECRET", ""),
            action_token_ttl_hours=int(e("ACTION_TOKEN_TTL_HOURS", "168")),
            confirm_token_ttl_hours=int(e("CONFIRM_TOKEN_TTL_HOURS", "72")),
            ops_email=e("OPS_EMAIL", ""),
            mail_from=e("MAIL_FROM") or e("SMTP_FROM", "onboarding@localhost"),
            smtp_host=e("SMTP_HOST", ""),
            smtp_port=int(e("SMTP_PORT") or 587),
            smtp_user=e("SMTP_USER", ""),
            smtp_pass=e("SMTP_PASS") or e("SMTP_PASSWORD", ""),
            smtp_tls=e("SMTP_TLS", "starttls").strip().lower(),
            reply_to=e("MAIL_REPLY_TO", "").strip(),
            applicant_mail=e("APPLICANT_MAIL", "true").strip().lower() not in ("0", "false", "no", "off"),
            data_dir=e("DATA_DIR", "./data"),
            cors_origins=_csv(e("CORS_ORIGINS", "http://localhost:5173")),
            rate_limit_per_minute=int(e("RATE_LIMIT_PER_MINUTE", "5")),
            captcha_provider=e("CAPTCHA_PROVIDER", "turnstile").strip().lower(),
            captcha_site_key=e("CAPTCHA_SITE_KEY", "").strip(),
            captcha_secret=e("CAPTCHA_SECRET", "").strip(),
            captcha_required=(None if not e("CAPTCHA_REQUIRED", "").strip() else e("CAPTCHA_REQUIRED").strip().lower() not in ("0", "false", "no", "off")),
            embed_origins=_csv(e("EMBED_ORIGINS", "")),
            per_address_per_hour=int(e("PER_ADDRESS_PER_HOUR") or 3),
            database_url=e("DATABASE_URL", ""),
            engine_api_url=e("ENGINE_API_URL", "").strip().rstrip("/"),
            hub_features_secret=e("HUB_FEATURES_SECRET", "").strip(),
            console_url=e("CONSOLE_URL", "").strip().rstrip("/"),
            engine_create_timeout_seconds=int(e("ENGINE_CREATE_TIMEOUT_SECONDS") or 2100),
            engine_url=e("ENGINE_URL", "").rstrip("/"),
            engine_service_secret=e("ENGINE_SERVICE_SECRET", ""),
            engine_permissions=_csv(e("ENGINE_PERMISSIONS", "deploy.apps,view.databases,view.functions")),
            keycloak_url=e("KEYCLOAK_URL", "").strip().rstrip("/"),
            keycloak_realm=e("KEYCLOAK_REALM", "").strip(),
            keycloak_client_id=e("KEYCLOAK_CLIENT_ID", "").strip(),
            keycloak_audience=e("KEYCLOAK_AUDIENCE", "").strip(),
            admin_roles=_csv(e("ADMIN_ROLES", "platform-admins,platform-ops")),
            admin_username=e("ADMIN_USERNAME", "admin"),
            admin_password=e("ADMIN_PASSWORD", ""),
            session_secret=e("SESSION_SECRET", ""),
            session_ttl_hours=int(e("SESSION_TTL_HOURS", "8")),
        )
        s.validate()
        return s

    def validate(self) -> None:
        """Refuse to run with a missing or guessable credential, in EVERY environment (task B9). There are no development defaults: a default is a
        password everyone who has read this repository knows. All problems are reported together, and no message ever contains a secret's value.

        Three values protect the application and each is checked: the admin password, the key that signs admin sessions (anyone holding it can
        write their own admin session, with no password at all) and the key that signs the approve/reject links (anyone holding it can approve
        or reject any request). Generate each with:  python3 -c "import secrets; print(secrets.token_urlsafe(32))"
        """
        problems: list[str] = []
        problems += _check_keycloak(self)
        problems += _check_secret("ACTION_TOKEN_SECRET", self.action_token_secret)
        named = {"ACTION_TOKEN_SECRET": self.action_token_secret}
        if not self.keycloak_enabled:
            # the built-in login: a shared password and the key that signs its sessions. In Keycloak mode neither exists, so neither is demanded.
            problems += _check_password("ADMIN_PASSWORD", self.admin_password, self.admin_username)
            problems += _check_secret("SESSION_SECRET", self.session_secret)
            if not self.admin_username.strip():
                problems.append("ADMIN_USERNAME must not be empty")
            named.update({"ADMIN_PASSWORD": self.admin_password, "SESSION_SECRET": self.session_secret})
        names = list(named)
        for i, a_ in enumerate(names):
            for b_ in names[i + 1:]:
                if named[a_] and named[a_] == named[b_]:
                    problems.append(f"{a_} and {b_} must be different values")
        if not 1 <= self.confirm_token_ttl_hours <= 24 * 30:
            problems.append("CONFIRM_TOKEN_TTL_HOURS must be between 1 and 720")
        problems += _check_engine_api(self)
        problems += _check_console_url(self)
        problems += _check_public_protection(self)
        if self.smtp_tls not in ("starttls", "ssl", "none"):
            problems.append("SMTP_TLS must be starttls, ssl or none")
        if self.is_prod and self.smtp_host and self.smtp_tls == "none":
            problems.append("SMTP_TLS=none is for local test servers only and is refused in production")
        if self.is_prod and self.smtp_host and not self.mail_from.strip():
            problems.append("MAIL_FROM is required in production when SMTP is configured")
        if problems:
            raise RuntimeError("Refusing to start:\n  - " + "\n  - ".join(problems) +
                               '\nGenerate a value with: python3 -c "import secrets; print(secrets.token_urlsafe(32))"')


# Known defaults and classic passwords that are LONG ENOUGH to pass the length rule, so only this list refuses them (shorter ones, such as the old
# default "admin123", are already refused by the 12-character minimum, and the old dev-only secrets by the placeholder rule below, so listing
# them would be dead weight). Matched after lower-casing.
_KNOWN_BAD = frozenset({
    "administrator", "administrator1", "administrator123", "password1234", "password12345", "passwordpassword", "123456789012", "1234567890123",
    "qwertyuiop12", "qwerty123456", "iloveyou1234", "welcome12345", "changeme1234", "letmein12345", "admin12345678", "adminadminadmin",
    "reluadmin1234", "relucloud1234", "relusys123456", "reluclouddemo",
})
_PLACEHOLDERS = ("change-me", "changeme", "change_me", "replace-me", "replace_me", "your-secret", "yoursecret", "placeholder", "example")


def _weak_value(v: str) -> str:
    """Why a value is guessable, or '' if it is not obviously so. Shared by the password and the two secrets."""
    low = v.strip().lower()
    if low in _KNOWN_BAD:
        return "is a known default or common value"
    if any(p in low for p in _PLACEHOLDERS):
        return "looks like a placeholder"
    if len(set(low)) < 5:
        return "uses too few different characters"
    if _is_repeated(low):
        return "is a short pattern repeated"
    return ""


def _is_repeated(v: str) -> bool:
    """True if the value is one block repeated at least twice, possibly cut off at the end ("AdministratorAdministratorAdmin"). A random value is
    never periodic, so this refuses guessable ones and nothing a person would honestly generate."""
    n = len(v)
    return any(v[k:] == v[:-k] for k in range(1, n // 2 + 1))


def _check_password(name: str, value: str, username: str) -> list[str]:
    if not value:
        return [f"{name} is not set (there is no default)"]
    if len(value) < 12:
        return [f"{name} must be at least 12 characters"]
    why = _weak_value(value)
    if not why and username.strip() and username.strip().lower() in value.lower():
        why = "contains the username"
    return [f"{name} {why}"] if why else []


def _check_secret(name: str, value: str) -> list[str]:
    if not value:
        return [f"{name} is not set (there is no default)"]
    if len(value) < 32:
        return [f"{name} must be at least 32 characters"]
    why = _weak_value(value)
    return [f"{name} {why}"] if why else []


_HOSTS_FOR_PLAIN_HTTP = ("localhost", "127.0.0.1", "::1")
_REALM_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_CLIENT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,99}$")
_ROLE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,63}$")


def _check_keycloak(s: "Settings") -> list[str]:
    """The Keycloak settings: all or none, well formed, and required in production (the built-in shared password is for development only)."""
    given = {"KEYCLOAK_URL": s.keycloak_url, "KEYCLOAK_REALM": s.keycloak_realm, "KEYCLOAK_CLIENT_ID": s.keycloak_client_id}
    problems: list[str] = []
    if not s.keycloak_enabled:
        if any(given.values()):
            problems.append("Keycloak is half configured: also set " + ", ".join(k for k, v in given.items() if not v))
        elif s.is_prod:
            problems.append("Keycloak sign-in is required in production: set KEYCLOAK_URL, KEYCLOAK_REALM and KEYCLOAK_CLIENT_ID "
                            "(the built-in shared password login is for development only)")
        return problems
    u = urlsplit(s.keycloak_url)
    host = (u.hostname or "").lower()
    if u.scheme not in ("http", "https") or not host or u.query or u.fragment or u.username or u.password:
        problems.append("KEYCLOAK_URL must be a plain http(s) address such as https://keycloak.example/auth")
    elif u.scheme == "http" and (s.is_prod or host not in _HOSTS_FOR_PLAIN_HTTP):
        # the signing keys are fetched from this address: over plain http anyone on the path could supply their own and sign any admin token
        problems.append("KEYCLOAK_URL must be https (plain http is allowed only for localhost in development)")
    if not _REALM_RE.fullmatch(s.keycloak_realm):
        problems.append("KEYCLOAK_REALM has characters a realm name cannot have")
    if not _CLIENT_RE.fullmatch(s.keycloak_client_id):
        problems.append("KEYCLOAK_CLIENT_ID has characters a client id cannot have")
    if s.keycloak_audience and not _CLIENT_RE.fullmatch(s.keycloak_audience):
        problems.append("KEYCLOAK_AUDIENCE has characters an audience cannot have")
    if not s.admin_roles or not all(_ROLE_RE.fullmatch(r) for r in s.admin_roles):
        problems.append("ADMIN_ROLES must be a comma-separated list of one or more role or group names")
    return problems


def _check_engine_api(s: "Settings") -> list[str]:
    """The real engine's address. Empty = not used. The operator's sign-in travels in a header, so it must never go over plain http outside a
    developer's own machine."""
    if not s.engine_api_url:
        return []
    problems: list[str] = []
    u = urlsplit(s.engine_api_url)
    host = (u.hostname or "").lower()
    if u.scheme not in ("http", "https") or not host or u.query or u.fragment or u.username or u.password:
        problems.append("ENGINE_API_URL must be a plain http(s) address such as https://engine.example")
    elif u.scheme == "http" and (s.is_prod or host not in _HOSTS_FOR_PLAIN_HTTP):
        problems.append("ENGINE_API_URL must be https (the operator's sign-in is sent in a header; plain http only for localhost in development)")
    if not 60 <= s.engine_create_timeout_seconds <= 7200:
        problems.append("ENGINE_CREATE_TIMEOUT_SECONDS must be between 60 and 7200")
    return problems


def _check_console_url(s: "Settings") -> list[str]:
    """Where a new tenant signs in, shown in the ready email. Empty = no link. Only a plain address of a site: it goes into an email as a link."""
    problems: list[str] = []
    if s.hub_features_secret and len(s.hub_features_secret) < 20:
        problems.append("HUB_FEATURES_SECRET must be at least 20 characters")
    if s.console_url:
        cu = urlsplit(s.console_url)
        chost = (cu.hostname or "").lower()
        if cu.scheme not in ("http", "https") or not chost or cu.query or cu.fragment or cu.username or cu.password or cu.path not in ("", "/"):
            problems.append("CONSOLE_URL must be a plain address such as https://web.p.relucloud.in")
        elif cu.scheme == "http" and (s.is_prod or chost not in _HOSTS_FOR_PLAIN_HTTP):
            problems.append("CONSOLE_URL must be https (plain http only for localhost in development)")
    return problems


CAPTCHA_PROVIDERS = {
    # provider: (the check's address, the script that shows the challenge, the global object that script defines)
    "turnstile": ("https://challenges.cloudflare.com/turnstile/v0/siteverify", "https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit", "turnstile"),
    "hcaptcha": ("https://api.hcaptcha.com/siteverify", "https://js.hcaptcha.com/1/api.js?render=explicit", "hcaptcha"),
}
_ORIGIN_RE = re.compile(r"^(https?)://([A-Za-z0-9]([A-Za-z0-9-]*[A-Za-z0-9])?)(\.[A-Za-z0-9]([A-Za-z0-9-]*[A-Za-z0-9])?)*(:[0-9]{1,5})?$")


def captcha_needed(s: "Settings") -> bool:
    return s.is_prod if s.captcha_required is None else s.captcha_required


def _check_public_protection(s: "Settings") -> list[str]:
    """CAPTCHA, the embed allow-list and the per-address limit (task G). Never echoes a secret."""
    problems: list[str] = []
    if s.captcha_provider not in CAPTCHA_PROVIDERS:
        problems.append("CAPTCHA_PROVIDER must be one of: " + ", ".join(CAPTCHA_PROVIDERS))
    if captcha_needed(s):
        if not s.captcha_secret or not s.captcha_site_key:
            problems.append("a CAPTCHA is required here: set CAPTCHA_SITE_KEY and CAPTCHA_SECRET (CAPTCHA_REQUIRED=false turns it off on purpose)")
    elif bool(s.captcha_secret) != bool(s.captcha_site_key):
        problems.append("CAPTCHA is half configured: set both CAPTCHA_SITE_KEY and CAPTCHA_SECRET, or neither")
    for v in (s.captcha_secret, s.captcha_site_key):
        if v and (len(v) < 8 or re.search(r"\s", v)):
            problems.append("CAPTCHA_SITE_KEY and CAPTCHA_SECRET must be at least 8 characters with no whitespace")
            break
    for o in s.embed_origins:
        if o == "*" or "*" in o or not _ORIGIN_RE.match(o):
            problems.append("EMBED_ORIGINS must be exact origins like https://www.example.com (no wildcard, no path, no trailing slash)")
            break
        if o.startswith("http://") and not re.match(r"^http://(localhost|127\.0\.0\.1)(:[0-9]+)?$", o):
            problems.append("EMBED_ORIGINS must be https except for localhost during development")
            break
    if not 1 <= s.per_address_per_hour <= 1000:
        problems.append("PER_ADDRESS_PER_HOUR must be between 1 and 1000")
    if not 1 <= s.rate_limit_per_minute <= 10000:
        problems.append("RATE_LIMIT_PER_MINUTE must be between 1 and 10000")
    return problems
