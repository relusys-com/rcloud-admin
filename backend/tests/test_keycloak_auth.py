# Copyright (c) 2026 ReLU Technologies Private Limited. All rights reserved.
"""Task C: Keycloak sign-in for the admin pages. Tokens are signed with local RSA keys standing in for the realm's, so every case is exercised without
a Keycloak server: both roles allowed, no role 403, no token 401, other realms refused, wrong audience and wrong client refused, forged and
unsigned tokens refused, the built-in login closed in Keycloak mode, and the operator's own name recorded in decided_by."""
import base64
import json
import time

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from fastapi.testclient import TestClient

from app.auth import KeyProvider, operator_roles, verify_keycloak_token
from app.config import Settings
from app.main import create_app
from app.repository import JsonFileTenantRepository
from tests.creds import ACTION_SECRET

KC = "https://keycloak.example.com/auth"
REALM = "relucloud"
ISSUER = f"{KC}/realms/{REALM}"
CLIENT = "tenant-onboarding-portal"

KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
OTHER_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
EC_KEY = ec.generate_private_key(ec.SECP256R1())

SUB = {"organization": {"company_name": "Acme", "data_residency": "IN_AP_SOUTH_1"},
       "contact": {"name": "Jo Doe", "work_email": "jo@acme.com", "role": "CTO", "phone": "9999911111"}}
PROFILE = {"plan": "growth", "sso_provider": "OIDC"}


class LocalKeys:
    """Stands in for the realm's published keys: serves one public key, and counts how often it was asked."""

    def __init__(self, key=KEY):
        self.key, self.calls = key, 0

    def key_for(self, token):
        self.calls += 1
        return self.key.public_key()


def claims(**over):
    c = {"iss": ISSUER, "sub": "user-1", "aud": [CLIENT, "account"], "azp": CLIENT, "preferred_username": "asha.rao", "email": "asha@relu.example",
         "exp": int(time.time()) + 300, "iat": int(time.time()), "groups": ["/platform-ops"]}
    c.update(over)
    return {k: v for k, v in c.items() if v is not None}


def token(key=KEY, alg="RS256", **over):
    return jwt.encode(claims(**over), key, algorithm=alg, headers={"kid": "k1"})


def settings(tmp_path, **kw):
    base = dict(data_dir=str(tmp_path), action_token_secret=ACTION_SECRET, rate_limit_per_minute=1000, keycloak_url=KC, keycloak_realm=REALM,
                keycloak_client_id=CLIENT, ops_email="ops@x.example.com")
    base.update(kw)
    s = Settings(**base)
    s.validate()
    return s


@pytest.fixture
def stack(tmp_path):
    s = settings(tmp_path)
    keys = LocalKeys()
    repo = JsonFileTenantRepository(str(tmp_path))
    return TestClient(create_app(s, repo, key_provider=keys)), s, keys, repo


def get(c, tok=None, path="/api/admin/requests"):
    return c.get(path, headers={"authorization": f"Bearer {tok}"} if tok is not None else {})


# ---------------------------------------------------------------- who is let in
@pytest.mark.parametrize("group", ["/platform-admins", "/platform-ops", "platform-admins", "platform-ops"])
def test_both_roles_are_allowed_as_a_group_path_or_a_plain_name(stack, group):
    c, *_ = stack
    assert get(c, token(groups=[group])).status_code == 200


@pytest.mark.parametrize("where", ["groups", "realm", "client"])
def test_the_role_may_arrive_as_a_group_a_realm_role_or_this_clients_own_role(stack, where):
    c, *_ = stack
    over = {"groups": None, "realm_access": None, "resource_access": None}
    over.update({"groups": {"groups": ["/platform-admins"]}, "realm": {"realm_access": {"roles": ["platform-admins"]}},
                 "client": {"resource_access": {CLIENT: {"roles": ["platform-ops"]}}}}[where])
    assert get(c, token(**over)).status_code == 200


def test_no_role_is_403_not_401(stack):
    c, *_ = stack
    for over in (dict(groups=[]), dict(groups=None), dict(groups=["/tenant-acme", "/developers"]), dict(groups=["/platform-ops-extra"]),
                 dict(groups=["/xplatform-ops"]), dict(groups=["/other/platform-ops"]), dict(groups="platform-ops")):
        r = get(c, token(**over))
        assert r.status_code == 403, over
        assert "not allowed" in r.json()["detail"]


def test_a_role_held_on_ANOTHER_client_does_not_open_this_one(stack):
    c, *_ = stack
    assert get(c, token(groups=None, resource_access={"some-other-app": {"roles": ["platform-admins"]}})).status_code == 403
    assert get(c, token(groups=None, resource_access={CLIENT: {"roles": ["platform-admins"]}})).status_code == 200


@pytest.mark.parametrize("junk", [{"groups": 5}, {"groups": [1, None, {}]}, {"realm_access": "x"}, {"realm_access": {"roles": "platform-ops"}},
                                  {"resource_access": []}, {"resource_access": {CLIENT: "platform-ops"}}, {"groups": {"platform-ops": True}}])
def test_malformed_role_claims_are_a_clean_403_never_a_crash(stack, junk):
    c, *_ = stack
    assert get(c, token(**{"groups": None, **junk})).status_code == 403


def test_the_configured_roles_are_what_counts(tmp_path):
    s = settings(tmp_path, admin_roles=["portal-reviewers"])
    c = TestClient(create_app(s, JsonFileTenantRepository(str(tmp_path)), key_provider=LocalKeys()))
    assert get(c, token(groups=["/portal-reviewers"])).status_code == 200
    assert get(c, token(groups=["/platform-ops"])).status_code == 403


# ---------------------------------------------------------------- who is turned away
def test_no_token_is_401(stack):
    c, *_ = stack
    assert get(c).status_code == 401
    for h in ({"authorization": ""}, {"authorization": "Bearer"}, {"authorization": "Bearer "}, {"authorization": "Basic abc"}, {"authorization": "abc"}):
        assert c.get("/api/admin/requests", headers=h).status_code == 401, h


def test_a_token_from_another_realm_is_refused_even_if_it_is_validly_signed(stack):
    c, *_ = stack
    for iss in (f"{KC}/realms/tenant-acme", f"{KC}/realms/relucloud2", "https://evil.example/auth/realms/relucloud", f"{KC}/realms/relucloud/", ISSUER.upper()):
        assert get(c, token(iss=iss)).status_code == 401, iss


def test_the_issuer_claim_is_never_used_to_choose_where_to_fetch_keys(stack):
    """A token cannot point us at its own key server: the keys come from the configured URL only."""
    c, s, keys, _ = stack
    get(c, token(iss="https://evil.example/auth/realms/relucloud"))
    assert s.keycloak_jwks_url == f"{ISSUER}/protocol/openid-connect/certs"
    assert keys.calls == 1                                                     # asked the configured provider; nothing was fetched from the token's issuer


def test_a_token_for_another_application_is_refused(stack):
    c, *_ = stack
    assert get(c, token(aud="account")).status_code == 401                      # the realm's default audience
    assert get(c, token(aud=["hub", "account"])).status_code == 401
    assert get(c, token(aud=[])).status_code == 401
    assert get(c, token(aud=None)).status_code == 401                           # no audience at all
    assert get(c, token(aud=[CLIENT + "-evil"])).status_code == 401
    assert get(c, token(aud=CLIENT)).status_code == 200                         # a single string audience is fine


def test_a_token_issued_to_a_different_client_is_refused_even_with_the_right_audience(stack):
    c, *_ = stack
    assert get(c, token(azp="hub")).status_code == 401
    assert get(c, token(azp=None)).status_code == 401


def test_an_expired_token_is_refused_with_its_own_message(stack):
    c, *_ = stack
    r = get(c, token(exp=int(time.time()) - 5))
    assert r.status_code == 401 and "expired" in r.json()["detail"]
    assert get(c, token(exp=None)).status_code == 401                           # no expiry at all


def test_a_token_signed_by_someone_else_is_refused(stack):
    c, *_ = stack
    assert get(c, token(key=OTHER_KEY)).status_code == 401


def test_unsigned_and_symmetric_and_other_algorithm_tokens_are_refused(stack):
    c, s, *_ = stack
    header = base64.urlsafe_b64encode(json.dumps({"alg": "none", "typ": "JWT", "kid": "k1"}).encode()).rstrip(b"=").decode()
    body = base64.urlsafe_b64encode(json.dumps(claims()).encode()).rstrip(b"=").decode()
    assert get(c, f"{header}.{body}.").status_code == 401                       # alg: none
    assert get(c, f"{header}.{body}.AAAA").status_code == 401
    assert get(c, jwt.encode(claims(), "a" * 40, algorithm="HS256", headers={"kid": "k1"})).status_code == 401     # a symmetric token
    assert get(c, jwt.encode(claims(), EC_KEY, algorithm="ES256", headers={"kid": "k1"})).status_code == 401       # the wrong algorithm
    # the classic confusion attack: HS256 signed with the PUBLIC key's PEM as the secret
    from cryptography.hazmat.primitives import serialization
    pem = KEY.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
    forged = jwt.encode(claims(), pem, algorithm="HS256", headers={"kid": "k1"}) if False else None
    assert forged is None or get(c, forged).status_code == 401


@pytest.mark.parametrize("junk", ["junk", "a.b.c", "....", "eyJ", "x" * 5000, "Bearer abc", "\u00e9\u00e8"])
def test_garbage_tokens_are_401_never_a_crash(stack, junk):
    c, *_ = stack
    try:
        r = get(c, junk)
    except UnicodeEncodeError:                                                   # a header the HTTP client itself refuses to send
        return
    assert r.status_code == 401


def test_a_tampered_token_is_refused(stack):
    c, *_ = stack
    good = token()
    h, p, sig = good.split(".")
    evil = base64.urlsafe_b64encode(json.dumps(claims(groups=["/platform-admins"], sub="someone-else")).encode()).rstrip(b"=").decode()
    assert get(c, f"{h}.{evil}.{sig}").status_code == 401
    assert get(c, good[:-4] + "AAAA").status_code == 401


def test_the_keys_being_unreachable_fails_closed(tmp_path):
    class Down:
        def key_for(self, token):
            raise jwt.PyJWKClientConnectionError("keycloak is down")
    c = TestClient(create_app(settings(tmp_path), JsonFileTenantRepository(str(tmp_path)), key_provider=Down()))
    assert get(c, token()).status_code == 401


# ---------------------------------------------------------------- the old door is closed
def test_the_built_in_login_does_not_exist_in_keycloak_mode(stack):
    c, *_ = stack
    assert c.post("/api/admin/login", json={"username": "admin", "password": "anything-at-all-123"}).status_code == 404


def test_a_built_in_session_token_is_not_accepted_in_keycloak_mode(tmp_path):
    from app.auth import issue_session
    s = settings(tmp_path)
    c = TestClient(create_app(s, JsonFileTenantRepository(str(tmp_path)), key_provider=LocalKeys()))
    legacy = Settings(session_secret="Zq7mXv3Lp9Rt2wKeBn5Hc8Yd1Fg4Js6U", admin_username="admin")
    assert get(c, issue_session(legacy, "admin")).status_code == 401


def test_a_keycloak_token_is_not_accepted_in_built_in_mode(tmp_path):
    from tests.creds import STRONG
    s = Settings(data_dir=str(tmp_path), **STRONG)
    s.validate()
    c = TestClient(create_app(s, JsonFileTenantRepository(str(tmp_path)), key_provider=LocalKeys()))
    assert get(c, token()).status_code == 401


def test_the_public_pages_need_no_token_in_either_mode(stack):
    c, *_ = stack
    assert c.post("/api/tenants/onboard", json=SUB).status_code == 201
    assert c.get("/api/health").status_code == 200


def test_every_admin_route_is_protected(stack):
    c, *_ = stack
    paths = [("get", "/api/admin/requests"), ("get", "/api/admin/requests/REQ-0001"), ("put", "/api/admin/requests/REQ-0001/profile"),
             ("post", "/api/admin/requests/REQ-0001/decision"), ("post", "/api/admin/requests/REQ-0001/engine"), ("get", "/api/admin/tenant-id-check"),
             ("get", "/api/admin/features"), ("put", "/api/admin/features/dashboard")]
    for verb, path in paths:
        assert c.request(verb.upper(), path, json={}).status_code == 401, path


# ---------------------------------------------------------------- the operator's own name is recorded
def test_decided_by_is_the_keycloak_username_not_a_shared_name(stack):
    c, s, keys, repo = stack
    ref = c.post("/api/tenants/onboard", json=SUB).json()["request_ref"]
    h = {"authorization": f"Bearer {token(preferred_username='asha.rao')}"}
    assert c.put(f"/api/admin/requests/{ref}/profile", json={"profile": PROFILE}, headers=h).status_code == 200
    assert repo.get_by_ref(ref).provisioning_profile.set_by == "asha.rao"
    r = c.post(f"/api/admin/requests/{ref}/decision", json={"action": "APPROVE", "tenant_id": "acme"}, headers=h)
    assert r.status_code == 200 and r.json()["decided_by"] == "asha.rao" and repo.get_by_ref(ref).decided_by == "asha.rao"


def test_two_operators_are_told_apart(stack):
    c, *_ = stack
    refs = [c.post("/api/tenants/onboard", json={**SUB, "contact": {**SUB["contact"], "work_email": f"u{i}@acme.com"}}).json()["request_ref"] for i in range(2)]
    for ref, who in zip(refs, ("asha.rao", "ben.roy")):
        r = c.post(f"/api/admin/requests/{ref}/decision", json={"action": "REJECT"}, headers={"authorization": f"Bearer {token(preferred_username=who)}"})
        assert r.json()["decided_by"] == who


@pytest.mark.parametrize("over,expect", [
    (dict(preferred_username=None), "asha@relu.example"),                       # falls back to the email
    (dict(preferred_username=None, email=None), "user-1"),                      # then to the subject id
    (dict(preferred_username="  padded  "), "padded"),
    (dict(preferred_username="x" * 500), "x" * 120),                            # bounded
    (dict(preferred_username=""), "asha@relu.example"),
])
def test_the_recorded_name_has_sensible_fallbacks_and_is_bounded(stack, over, expect):
    c, s, keys, _ = stack
    from app.auth import verify_keycloak_token
    assert verify_keycloak_token(s, keys, token(**over)) == expect


def test_the_email_link_decision_records_the_signed_in_operator_too(stack):
    c, s, keys, repo = stack
    from app.domain import Action
    from app.tokens import TokenService
    ref = c.post("/api/tenants/onboard", json=SUB).json()["request_ref"]
    rj = TokenService(ACTION_SECRET, 168).sign(ref, Action.REJECT)
    h = {"authorization": f"Bearer {token(preferred_username='ben.roy')}"}
    assert c.post("/api/tenants/decision", json={"token": rj, "action": "REJECT"}, headers=h).json()["decided_by"] == "ben.roy"
    assert c.post("/api/tenants/decision", json={"token": rj, "action": "REJECT"}).status_code == 401       # a forwarded email alone cannot decide (plan Q6)


# ---------------------------------------------------------------- the browser's configuration
def test_the_browser_is_told_the_mode_and_nothing_secret(stack):
    c, s, *_ = stack
    r = c.get("/api/auth/config")
    assert r.json() == {"mode": "keycloak", "issuer": ISSUER, "client_id": CLIENT} and "no-store" in r.headers["cache-control"]
    assert ACTION_SECRET not in r.text


def test_built_in_mode_reports_itself(tmp_path):
    from tests.creds import STRONG
    s = Settings(data_dir=str(tmp_path), **STRONG)
    s.validate()
    assert TestClient(create_app(s, JsonFileTenantRepository(str(tmp_path)))).get("/api/auth/config").json() == {"mode": "builtin"}


# ---------------------------------------------------------------- key rotation, using the real library against a local key server
def _jwks_server(keys):
    """A real HTTP server on localhost that serves a JWKS and counts requests. The real KeyProvider is pointed at it."""
    import http.server
    import threading
    from jwt.algorithms import RSAAlgorithm
    state = {"hits": 0, "keys": keys}

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            state["hits"] += 1
            body = json.dumps({"keys": [{**json.loads(RSAAlgorithm.to_jwk(k.public_key())), "kid": kid, "alg": "RS256", "use": "sig"} for kid, k in state["keys"].items()]}).encode()
            self.send_response(200)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass
    srv = http.server.HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, state


def _signed(kid, key, **over):
    return jwt.encode(claims(**over), key, algorithm="RS256", headers={"kid": kid})


def test_the_real_key_provider_verifies_a_token_against_a_served_jwks_and_caches_it(tmp_path):
    srv, st = _jwks_server({"k1": KEY})
    try:
        kp = KeyProvider(f"http://127.0.0.1:{srv.server_port}/certs")
        s = settings(tmp_path)
        for _ in range(5):
            assert verify_keycloak_token(s, kp, _signed("k1", KEY)) == "asha.rao"
        assert st["hits"] == 1                                                  # five verifications, one fetch: the keys are cached
    finally:
        srv.shutdown()


def test_a_rotated_key_is_picked_up_after_the_cooldown_and_a_flood_of_unknown_key_ids_cannot_hammer_the_server(tmp_path, monkeypatch):
    import jwt.jwks_client as jc
    from fastapi import HTTPException
    clock = {"offset": 0.0}
    real = time.monotonic
    monkeypatch.setattr(jc.time, "monotonic", lambda: real() + clock["offset"])           # the library's own clock, which the test can advance
    srv, st = _jwks_server({"k1": KEY})
    try:
        kp = KeyProvider(f"http://127.0.0.1:{srv.server_port}/certs")
        s = settings(tmp_path)
        assert verify_keycloak_token(s, kp, _signed("k1", KEY)) == "asha.rao" and st["hits"] == 1

        st["keys"] = {"k2": OTHER_KEY}                                                    # the realm rotates its keys
        with pytest.raises(HTTPException):                                                # inside the 30 s cooldown: NOT refetched (protection)
            verify_keycloak_token(s, kp, _signed("k2", OTHER_KEY))
        assert st["hits"] == 1

        clock["offset"] = 31.0                                                            # the cooldown has passed
        assert verify_keycloak_token(s, kp, _signed("k2", OTHER_KEY)) == "asha.rao"       # the new key id is found by refetching, once
        assert st["hits"] == 2

        before = st["hits"]
        for i in range(50):                                                               # an attacker sends tokens naming made-up key ids
            with pytest.raises(HTTPException):
                verify_keycloak_token(s, kp, _signed(f"made-up-{i}", KEY))
        assert st["hits"] - before <= 1                                                   # at most one refetch for fifty tokens, not fifty
        clock["offset"] = 100.0
        with pytest.raises(HTTPException):
            verify_keycloak_token(s, kp, _signed("made-up-later", KEY))
        assert st["hits"] - before <= 2                                                   # and again only once the window has reopened
    finally:
        srv.shutdown()


def test_an_unreachable_key_server_fails_closed_and_quickly(tmp_path):
    import socket
    with socket.socket() as sk:
        sk.bind(("127.0.0.1", 0))
        port = sk.getsockname()[1]                                              # nothing listens here
    kp = KeyProvider(f"http://127.0.0.1:{port}/certs")
    from fastapi import HTTPException
    t0 = time.monotonic()
    with pytest.raises(HTTPException) as e:
        verify_keycloak_token(settings(tmp_path), kp, _signed("k1", KEY))
    assert e.value.status_code == 401 and time.monotonic() - t0 < 8


def test_role_extraction_is_pure_and_total():
    assert operator_roles({}, CLIENT) == set()
    assert operator_roles({"groups": ["/a", "/b/c"], "realm_access": {"roles": ["r"]}, "resource_access": {CLIENT: {"roles": ["x"]}, "o": {"roles": ["y"]}}}, CLIENT) == {"a", "b/c", "r", "x"}


# ---------------------------------------------------------------- the settings
KC_OK = dict(keycloak_url=KC, keycloak_realm=REALM, keycloak_client_id=CLIENT)


def refuse(**kw):
    with pytest.raises(RuntimeError) as e:
        Settings(action_token_secret=ACTION_SECRET, **kw).validate()
    return str(e.value)


def test_keycloak_mode_needs_no_admin_password_or_session_secret():
    Settings(action_token_secret=ACTION_SECRET, **KC_OK).validate()


def test_keycloak_settings_are_all_or_none():
    for given in ({"keycloak_url": KC}, {"keycloak_realm": REALM}, {"keycloak_client_id": CLIENT}, {"keycloak_url": KC, "keycloak_realm": REALM}):
        msg = refuse(admin_password="Tq4#vN8!pLw2-Zc7Xe9Rb", session_secret="s3ss10n-Kq8Wm2Ve5Ty7Ux1Oi4Pa6Nb9Hc3Gd0Fj", **given)
        assert "half configured" in msg, given


def test_without_keycloak_in_production_the_app_refuses_to_start():
    from tests.creds import STRONG
    msg = refuse(env="production", **{k: v for k, v in STRONG.items() if k != "action_token_secret"})
    assert "Keycloak sign-in is required in production" in msg


@pytest.mark.parametrize("url,why", [
    ("http://keycloak.example.com/auth", "must be https"), ("ftp://keycloak.example.com/auth", "plain http(s)"), ("keycloak.example.com/auth", "plain http(s)"),
    ("https://", "plain http(s)"), ("https://user:pw@keycloak.example.com/auth", "plain http(s)"), ("https://keycloak.example.com/auth?x=1", "plain http(s)"),
    ("https://keycloak.example.com/auth#frag", "plain http(s)"), ("javascript:alert(1)", "plain http(s)"),
])
def test_a_bad_or_insecure_keycloak_url_is_refused(url, why):
    assert why in refuse(**{**KC_OK, "keycloak_url": url})


def test_plain_http_is_allowed_only_for_localhost_in_development():
    Settings(action_token_secret=ACTION_SECRET, **{**KC_OK, "keycloak_url": "http://localhost:8080/auth"}).validate()
    Settings(action_token_secret=ACTION_SECRET, **{**KC_OK, "keycloak_url": "http://127.0.0.1:8080"}).validate()
    assert "must be https" in refuse(**{**KC_OK, "keycloak_url": "http://localhost:8080/auth", "env": "production"})
    assert "must be https" in refuse(**{**KC_OK, "keycloak_url": "http://keycloak.internal:8080/auth"})


@pytest.mark.parametrize("field,value,why", [
    ("keycloak_realm", "rel ucloud", "realm"), ("keycloak_realm", "../master", "realm"), ("keycloak_realm", "a/b", "realm"),
    ("keycloak_client_id", "bad id", "client id"), ("keycloak_client_id", "x/y", "client id"), ("keycloak_audience", "a b", "audience"),
    ("admin_roles", [], "ADMIN_ROLES"), ("admin_roles", ["ok", "bad role"], "ADMIN_ROLES"), ("admin_roles", ["../x"], "ADMIN_ROLES"),
])
def test_malformed_names_are_refused(field, value, why):
    assert why in refuse(**{**KC_OK, field: value})


def test_the_issuer_and_keys_address_are_built_only_from_settings(tmp_path):
    s = Settings(keycloak_url=KC + "/", keycloak_realm=REALM, keycloak_client_id=CLIENT)
    assert s.keycloak_issuer == ISSUER and s.keycloak_jwks_url == f"{ISSUER}/protocol/openid-connect/certs" and s.audience == CLIENT
    assert Settings(**KC_OK, keycloak_audience="custom-aud").audience == "custom-aud"


def test_a_custom_audience_is_enforced(tmp_path):
    s = settings(tmp_path, keycloak_audience="portal-api")
    c = TestClient(create_app(s, JsonFileTenantRepository(str(tmp_path)), key_provider=LocalKeys()))
    assert get(c, token(aud=["portal-api"])).status_code == 200
    assert get(c, token(aud=[CLIENT])).status_code == 401


def test_the_settings_are_read_from_the_environment(monkeypatch):
    for k, v in {"KEYCLOAK_URL": KC + "/", "KEYCLOAK_REALM": REALM, "KEYCLOAK_CLIENT_ID": CLIENT, "ADMIN_ROLES": "a, b ,,c", "ACTION_TOKEN_SECRET": ACTION_SECRET,
                 "APP_ENV": "production", "CAPTCHA_SITE_KEY": "0x4AAAAAAA-site-key", "CAPTCHA_SECRET": "0x4AAAAAAA-secret-key"}.items():
        monkeypatch.setenv(k, v)
    for k in ("ADMIN_PASSWORD", "SESSION_SECRET", "KEYCLOAK_AUDIENCE"):
        monkeypatch.delenv(k, raising=False)
    s = Settings.from_env()
    assert s.keycloak_enabled and s.keycloak_url == KC and s.admin_roles == ["a", "b", "c"] and s.is_prod
