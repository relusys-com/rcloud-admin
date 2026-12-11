# Copyright (c) 2026 ReLU Technologies Private Limited. All rights reserved.
"""Admin authentication (task C). Two modes, chosen by the settings:

  Keycloak (KEYCLOAK_URL, KEYCLOAK_REALM, KEYCLOAK_CLIENT_ID all set) - the production mode. The browser signs the operator in with the OIDC
      authorization code flow and PKCE; this API receives the resulting ACCESS TOKEN and checks it: signature against the realm's published keys,
      issuer, audience, expiry, the client it was issued to, and a role that grants admin. The operator's own Keycloak name is recorded in
      decided_by. There is no shared password and no session key of our own.

  Built-in (no Keycloak settings) - DEVELOPMENT ONLY. One shared username and password from the environment, and an HS256 session token. Production
      refuses to start in this mode (app/config.py).

Whichever mode is on, the other is OFF: in Keycloak mode a session token of the built-in kind is not accepted and /api/admin/login does not exist,
and in built-in mode a Keycloak token is not accepted. So switching on Keycloak can never leave the old door open.
"""
import hmac
import logging
from datetime import timedelta
from typing import Any, Callable, Optional

import jwt
from fastapi import HTTPException, Request
from jwt import PyJWKClient

from .config import Settings
from .domain import utcnow

log = logging.getLogger("auth")

# ----------------------------------------------------------------------------------------------- built-in (development)


def check_credentials(s: Settings, username: str, password: str) -> bool:
    ok_u = hmac.compare_digest(username.encode(), s.admin_username.encode())
    ok_p = hmac.compare_digest(password.encode(), s.admin_password.encode())
    return ok_u and ok_p


def issue_session(s: Settings, username: str) -> str:
    now = utcnow()
    return jwt.encode({"sub": username, "typ": "admin", "iat": int(now.timestamp()),
                       "exp": int((now + timedelta(hours=s.session_ttl_hours)).timestamp())},
                      s.session_secret, algorithm="HS256")


def _verify_builtin(s: Settings, token: str) -> str:
    try:
        c = jwt.decode(token, s.session_secret, algorithms=["HS256"], options={"require": ["exp", "sub"]})
    except jwt.PyJWTError as e:
        raise HTTPException(401, "invalid or expired session") from e
    if c.get("typ") != "admin":
        raise HTTPException(401, "invalid session")
    return c["sub"]


# ----------------------------------------------------------------------------------------------------------- Keycloak
class KeyProvider:
    """The realm's public signing keys, fetched from the CONFIGURED address only (never from anything a token says) and cached for an hour.

    Key rotation is handled by the library: a token naming a key id we do not have makes it refetch the set once, and it refuses to refetch more
    than once per `cooldown_duration`, so a flood of forged tokens with made-up key ids cannot make this service hammer Keycloak. Requests are
    bounded by a timeout, so an unreachable Keycloak fails closed (401) quickly instead of hanging the admin API.
    Kept behind one method so tests can supply a local key instead of a network call."""

    def __init__(self, jwks_url: str):
        self._client = PyJWKClient(jwks_url, cache_keys=True, cache_jwk_set=True, lifespan=3600, timeout=5, cooldown_duration=30)

    def key_for(self, token: str) -> Any:
        return self._client.get_signing_key_from_jwt(token).key


def _names(claim: Any) -> set[str]:
    """Group and role claims as plain names. A group arrives as a path ("/platform-ops"), a role as a name; the SDK strips the slash the same way."""
    if not isinstance(claim, list):
        return set()
    return {x.strip("/") for x in claim if isinstance(x, str)}


def operator_roles(claims: dict, client_id: str) -> set[str]:
    """Every name that could grant admin, from the places Keycloak puts them: the groups claim, realm roles, and the roles of THIS client only.
    Another client's roles are deliberately not read: holding a role on some other application must not open this one."""
    ra = claims.get("realm_access")
    rs = claims.get("resource_access")
    realm = _names(ra.get("roles")) if isinstance(ra, dict) else set()
    mine = rs.get(client_id) if isinstance(rs, dict) else None
    client = _names(mine.get("roles")) if isinstance(mine, dict) else set()
    return _names(claims.get("groups")) | realm | client


def _audiences(claims: dict) -> set[str]:
    aud = claims.get("aud")
    return {aud} if isinstance(aud, str) else {a for a in aud if isinstance(a, str)} if isinstance(aud, list) else set()


def _display_name(claims: dict) -> str:
    """The name recorded in decided_by: what a person would recognise. Never empty, never the raw token."""
    name = claims.get("preferred_username") or claims.get("email") or claims.get("sub") or "unknown"
    name = str(name).strip()
    return name[:120] if name else "unknown"


def verify_keycloak_token(s: Settings, keys: KeyProvider, token: str) -> str:
    """Check an access token and return the operator's name, or raise HTTPException (401 for any token problem, 403 for a valid one without the role).

    Everything is checked; nothing is taken on trust from the token itself:
      signature   RS256 only (never 'none', never a symmetric algorithm), against the realm's published keys
      issuer      must equal the configured realm exactly; a token from any other realm is refused
      expiry      required
      audience    must contain this application (the client carries an audience mapper), so a token meant for another application is refused
      azp         must be this client: the token was issued TO this application
      role        one of ADMIN_ROLES, from groups, realm roles or this client's roles
    """
    try:
        key = keys.key_for(token)
        claims = jwt.decode(token, key, algorithms=["RS256"], issuer=s.keycloak_issuer, audience=s.audience,
                            options={"require": ["exp", "iss", "aud", "sub"], "verify_signature": True, "verify_exp": True, "verify_iss": True, "verify_aud": True})
    except jwt.ExpiredSignatureError as e:
        raise HTTPException(401, "your session has expired, sign in again") from e
    except jwt.PyJWTError as e:                      # bad signature, wrong issuer or audience, malformed, unknown key id, keys unreachable
        # Name the missing claim (a claim NAME such as "aud" is not a secret) so a misconfigured Keycloak client can be diagnosed from the log.
        log.info("token refused: %s%s", type(e).__name__, f" (claim: {e.claim})" if isinstance(e, jwt.MissingRequiredClaimError) else "")
        raise HTTPException(401, "invalid token") from e
    if claims.get("azp") != s.keycloak_client_id:
        log.info("token refused: issued to a different client")
        raise HTTPException(401, "token was not issued for this application")
    if not operator_roles(claims, s.keycloak_client_id) & set(s.admin_roles):
        log.info("token refused: no admin role (user %s)", _display_name(claims))
        raise HTTPException(403, "this account is not allowed to use the admin pages")
    return _display_name(claims)


def make_operator_dependency(s: Settings, keys: Optional[KeyProvider] = None) -> Callable[[Request], str]:
    """The FastAPI dependency behind every admin route: returns the operator's name. `keys` is injectable for tests."""
    provider = keys or (KeyProvider(s.keycloak_jwks_url) if s.keycloak_enabled else None)

    def current_operator(request: Request) -> str:
        h = request.headers.get("authorization", "")
        if not h.lower().startswith("bearer "):
            raise HTTPException(401, "authentication required")
        token = h[7:].strip()
        if not token:
            raise HTTPException(401, "authentication required")
        if s.keycloak_enabled:
            return verify_keycloak_token(s, provider, token)
        return _verify_builtin(s, token)
    return current_operator
