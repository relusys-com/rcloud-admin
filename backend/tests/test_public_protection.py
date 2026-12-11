# Copyright (c) 2026 ReLU Technologies Private Limited. All rights reserved.
"""Task G: CAPTCHA (G1), the embed allow-list (G2), the rate limits and body cap (G3), on the public form."""
import json
import logging

import httpx
import pytest
from fastapi.testclient import TestClient

from app.captcha import CaptchaVerifier
from app.config import Settings
from app.main import MAX_BODY, create_app
from app.repository import JsonFileTenantRepository
from tests.creds import ACTION_SECRET, ADMIN_PASSWORD, SESSION_SECRET

SUB = {"organization": {"company_name": "Acme", "official_domain": "acme.com", "data_residency": "IN_AP_SOUTH_1"},
       "contact": {"name": "Jo Doe", "work_email": "jo@acme.com", "role": "CTO", "phone": "9999911111"}}
SITE, SECRET = "0x4AAAAAAA-public-site-key", "0x4AAAAAAA-private-secret-key"


class Provider:
    """A mock of the CAPTCHA provider's check. Records what it was sent."""
    def __init__(self):
        self.calls, self.mode, self.good = [], "ok", {"good-token"}

    def client(self):
        return httpx.Client(transport=httpx.MockTransport(self._h))

    def _h(self, req):
        form = dict(x.split("=", 1) for x in req.content.decode().split("&"))
        self.calls.append({"url": str(req.url), **form})
        if self.mode == "down":
            raise httpx.ConnectError("refused")
        if self.mode == "500":
            return httpx.Response(500, text="oops")
        if self.mode == "html":
            return httpx.Response(200, text="<html>")
        if self.mode == "truthy":
            return httpx.Response(200, json={"success": "true"})
        return httpx.Response(200, json={"success": form.get("response") in self.good})


def build(tmp_path, prov=None, **over):
    kw = dict(data_dir=str(tmp_path), action_token_secret=ACTION_SECRET, admin_password=ADMIN_PASSWORD, session_secret=SESSION_SECRET,
              rate_limit_per_minute=1000, per_address_per_hour=1000)
    kw.update(over)
    s = Settings(**kw)
    s.validate()
    app = create_app(s, JsonFileTenantRepository(str(tmp_path)), captcha_http=prov.client() if prov else None)
    return TestClient(app), s


def with_captcha(tmp_path, **over):
    p = Provider()
    c, s = build(tmp_path, p, captcha_site_key=SITE, captcha_secret=SECRET, **over)
    return c, p


def n_requests(tmp_path):
    return len(JsonFileTenantRepository(str(tmp_path)).list())


# ================================================================ G1 CAPTCHA
def test_a_good_token_lets_the_submission_through(tmp_path):
    c, p = with_captcha(tmp_path)
    r = c.post("/api/tenants/onboard", json={**SUB, "captcha_token": "good-token"})
    assert r.status_code == 201 and n_requests(tmp_path) == 1
    assert p.calls[0]["secret"] == SECRET and p.calls[0]["response"] == "good-token" and "challenges.cloudflare.com" in p.calls[0]["url"]


@pytest.mark.parametrize("tok", ["", "bad-token", "x" * 5000, None])
def test_a_missing_or_wrong_token_stores_and_mails_nothing(tmp_path, tok):
    c, p = with_captcha(tmp_path)
    body = {**SUB} if tok is None else {**SUB, "captcha_token": tok}
    r = c.post("/api/tenants/onboard", json=body)
    assert r.status_code in (400, 422) and n_requests(tmp_path) == 0


@pytest.mark.parametrize("mode", ["down", "500", "html", "truthy"])
def test_if_the_provider_cannot_confirm_the_submission_is_refused_not_waved_through(tmp_path, mode, caplog):
    c, p = with_captcha(tmp_path)
    p.mode = mode
    with caplog.at_level(logging.DEBUG):
        r = c.post("/api/tenants/onboard", json={**SUB, "captcha_token": "good-token"})
    assert r.status_code == 400 and n_requests(tmp_path) == 0
    assert SECRET not in " ".join(x.getMessage() for x in caplog.records) and SECRET not in r.text


def test_the_secret_is_never_sent_to_the_browser(tmp_path):
    c, _ = with_captcha(tmp_path)
    r = c.get("/api/public/config")
    assert r.status_code == 200 and r.json()["captcha"]["enabled"] and r.json()["captcha"]["site_key"] == SITE
    assert SECRET not in r.text and "secret" not in r.text.lower()
    assert r.json()["captcha"]["script"].startswith("https://")


def test_the_token_is_not_stored_anywhere(tmp_path):
    c, _ = with_captcha(tmp_path)
    c.post("/api/tenants/onboard", json={**SUB, "captcha_token": "good-token"})
    for f in tmp_path.rglob("*"):
        if f.is_file():
            assert "good-token" not in f.read_text(errors="ignore")


def test_a_bot_that_fills_the_honeypot_is_not_sent_to_the_provider(tmp_path):
    c, p = with_captcha(tmp_path)
    r = c.post("/api/tenants/onboard", json={**SUB, "website": "spam", "captcha_token": "good-token"})
    assert r.status_code == 201 and p.calls == [] and n_requests(tmp_path) == 0


def test_the_hcaptcha_provider_uses_its_own_address(tmp_path):
    p = Provider()
    c, _ = build(tmp_path, p, captcha_site_key=SITE, captcha_secret=SECRET, captcha_provider="hcaptcha")
    c.post("/api/tenants/onboard", json={**SUB, "captcha_token": "good-token"})
    assert "hcaptcha.com" in p.calls[0]["url"] and c.get("/api/public/config").json()["captcha"]["global"] == "hcaptcha"


def test_without_a_captcha_in_development_the_form_still_works(tmp_path):
    c, _ = build(tmp_path)
    assert c.get("/api/public/config").json() == {"captcha": {"enabled": False}}
    assert c.post("/api/tenants/onboard", json=SUB).status_code == 201


def test_captcha_required_but_not_configured_refuses_every_submission_defence_in_depth(tmp_path):
    v = CaptchaVerifier(Settings(data_dir=str(tmp_path), captcha_required=True))
    assert v.check("anything") is False and v.check(None) is False
    assert CaptchaVerifier(Settings(data_dir=str(tmp_path), captcha_required=False)).check(None) is True


# ---- configuration
GOOD_PROD = dict(env="production", action_token_secret=ACTION_SECRET, keycloak_url="https://kc.example.com/auth", keycloak_realm="r", keycloak_client_id="c")


def refuse(**kw):
    with pytest.raises(RuntimeError) as e:
        Settings(**kw).validate()
    return str(e.value)


def test_production_will_not_start_without_a_captcha():
    assert "CAPTCHA is required" in refuse(**GOOD_PROD) or "a CAPTCHA is required" in refuse(**GOOD_PROD)
    Settings(**GOOD_PROD, captcha_site_key=SITE, captcha_secret=SECRET).validate()
    Settings(**GOOD_PROD, captcha_required=False).validate()                     # on purpose, in the open


def test_a_half_configured_captcha_is_refused_everywhere():
    assert "half configured" in refuse(env="development", action_token_secret=ACTION_SECRET, admin_password=ADMIN_PASSWORD, session_secret=SESSION_SECRET, captcha_secret=SECRET)


def test_bad_captcha_settings_are_refused_without_echoing_the_secret():
    msg = refuse(**GOOD_PROD, captcha_site_key="short", captcha_secret="has white space in it")
    assert "at least 8" in msg and "has white space" not in msg
    assert "CAPTCHA_PROVIDER" in refuse(**GOOD_PROD, captcha_provider="nope", captcha_site_key=SITE, captcha_secret=SECRET)


def test_the_captcha_settings_are_read_from_the_environment(monkeypatch):
    for k, v in {"APP_ENV": "development", "ACTION_TOKEN_SECRET": ACTION_SECRET, "ADMIN_PASSWORD": ADMIN_PASSWORD, "SESSION_SECRET": SESSION_SECRET,
                 "CAPTCHA_PROVIDER": "HCaptcha", "CAPTCHA_SITE_KEY": SITE, "CAPTCHA_SECRET": SECRET, "CAPTCHA_REQUIRED": "false",
                 "EMBED_ORIGINS": "https://a.example.com, https://b.example.com", "PER_ADDRESS_PER_HOUR": "7"}.items():
        monkeypatch.setenv(k, v)
    s = Settings.from_env()
    assert (s.captcha_provider, s.captcha_site_key, s.captcha_secret, s.captcha_required) == ("hcaptcha", SITE, SECRET, False)
    assert s.embed_origins == ["https://a.example.com", "https://b.example.com"] and s.per_address_per_hour == 7


# ================================================================ G2 embed allow-list
EMBED = "https://www.partner.example.com"
EVIL = "https://evil.example.net"


def embed_client(tmp_path, **over):
    c, _ = build(tmp_path, embed_origins=[EMBED], **over)
    return c


def preflight(c, origin, path="/api/tenants/onboard"):
    return c.options(path, headers={"Origin": origin, "Access-Control-Request-Method": "POST", "Access-Control-Request-Headers": "content-type"})


def test_a_listed_site_gets_a_preflight_answer_naming_only_itself(tmp_path):
    r = preflight(embed_client(tmp_path), EMBED)
    assert r.status_code == 204 and r.headers["access-control-allow-origin"] == EMBED and "*" not in r.headers["access-control-allow-origin"]
    assert "POST" in r.headers["access-control-allow-methods"] and "content-type" in r.headers["access-control-allow-headers"].lower()
    assert r.headers["vary"] == "Origin"


def test_a_listed_site_can_post_and_read_the_answer(tmp_path):
    c = embed_client(tmp_path)
    r = c.post("/api/tenants/onboard", json=SUB, headers={"Origin": EMBED})
    assert r.status_code == 201 and r.headers["access-control-allow-origin"] == EMBED


@pytest.mark.parametrize("origin", [EVIL, "https://www.partner.example.com.evil.example.net", "http://www.partner.example.com", "https://partner.example.com",
                                    "https://www.partner.example.com:8443", "null", "https://WWW.EVIL.COM", "file://"])
def test_any_other_site_is_refused_and_nothing_is_stored(tmp_path, origin):
    c = embed_client(tmp_path)
    assert c.post("/api/tenants/onboard", json=SUB, headers={"Origin": origin}).status_code == 403
    assert preflight(c, origin).status_code in (403, 204) and "access-control-allow-origin" not in preflight(c, origin).headers
    assert n_requests(tmp_path) == 0


def test_with_no_list_no_other_site_can_post_and_the_portals_own_page_still_can(tmp_path):
    c, _ = build(tmp_path)
    assert c.post("/api/tenants/onboard", json=SUB, headers={"Origin": EMBED}).status_code == 403
    assert c.post("/api/tenants/onboard", json=SUB, headers={"Origin": "http://testserver"}).status_code == 201       # same host as the request
    assert c.post("/api/tenants/onboard", json={**SUB, "contact": {**SUB["contact"], "work_email": "b@acme.com"}}).status_code == 201   # no Origin: not a cross-site browser call


def test_the_dev_origin_still_works(tmp_path):
    c, _ = build(tmp_path)
    assert c.post("/api/tenants/onboard", json=SUB, headers={"Origin": "http://localhost:5173"}).status_code == 201


def test_an_embed_origin_never_opens_the_admin_routes(tmp_path):
    c = embed_client(tmp_path)
    for path in ("/api/admin/requests", "/api/admin/login"):
        r = preflight(c, EMBED, path)
        assert r.headers.get("access-control-allow-origin") != EMBED, path
    r = c.get("/api/admin/requests", headers={"Origin": EMBED})
    assert r.status_code == 401 and r.headers.get("access-control-allow-origin") != EMBED
    assert c.get("/api/tenants/decision", params={"token": "x"}, headers={"Origin": EMBED}).headers.get("access-control-allow-origin") != EMBED


def test_the_confirm_page_calls_work_from_the_portal_but_not_from_an_unlisted_site(tmp_path):
    c = embed_client(tmp_path)
    assert c.get("/api/tenants/confirm", params={"token": "x"}, headers={"Origin": EVIL}).status_code == 403
    assert c.get("/api/tenants/confirm", params={"token": "x"}).status_code == 400


@pytest.mark.parametrize("bad", ["*", "https://*.example.com", "www.example.com", "https://example.com/", "https://example.com/path", "http://example.com", "javascript:alert(1)", "https://"])
def test_a_wildcard_or_malformed_embed_origin_is_refused_at_start(bad):
    assert "EMBED_ORIGINS" in refuse(env="development", action_token_secret=ACTION_SECRET, admin_password=ADMIN_PASSWORD, session_secret=SESSION_SECRET, embed_origins=[bad])


def test_localhost_http_is_allowed_for_development_only_in_the_list():
    Settings(env="development", action_token_secret=ACTION_SECRET, admin_password=ADMIN_PASSWORD, session_secret=SESSION_SECRET, embed_origins=["http://localhost:3000"]).validate()


# ================================================================ G3 rate limit and body cap
def test_the_body_cap_refuses_an_oversized_post_before_anything_else(tmp_path):
    c, _ = build(tmp_path)
    big = json.dumps({**SUB, "organization": {**SUB["organization"], "company_name": "A" * (MAX_BODY + 10)}})
    assert c.post("/api/tenants/onboard", content=big, headers={"content-type": "application/json"}).status_code == 413
    assert c.post("/api/tenants/onboard", content=b"x" * (MAX_BODY + 1), headers={"content-type": "application/json"}).status_code == 413
    assert n_requests(tmp_path) == 0
    ok = json.dumps(SUB)
    assert len(ok) < MAX_BODY and c.post("/api/tenants/onboard", content=ok, headers={"content-type": "application/json"}).status_code == 201


def test_the_body_cap_counts_bytes_not_characters(tmp_path):
    c, _ = build(tmp_path)
    body = json.dumps({**SUB, "organization": {**SUB["organization"], "company_name": "\u00e9" * (MAX_BODY // 2 + 100)}}, ensure_ascii=False).encode()
    assert len(body) > MAX_BODY and c.post("/api/tenants/onboard", content=body, headers={"content-type": "application/json"}).status_code == 413


def test_the_per_caller_limit_stops_a_flood(tmp_path):
    c, _ = build(tmp_path, rate_limit_per_minute=3)
    codes = [c.post("/api/tenants/onboard", json={**SUB, "contact": {**SUB["contact"], "work_email": f"u{i}@acme.com"}}).status_code for i in range(6)]
    assert codes == [201, 201, 201, 429, 429, 429]


def test_a_refused_captcha_still_counts_against_the_caller_limit(tmp_path):
    c, p = with_captcha(tmp_path, rate_limit_per_minute=2)
    codes = [c.post("/api/tenants/onboard", json={**SUB, "captcha_token": "bad"}).status_code for _ in range(4)]
    assert codes[:2] == [400, 400] and codes[2:] == [429, 429] and len(p.calls) == 2      # the provider is not asked once the caller is over the limit


def test_one_email_address_cannot_be_used_to_start_many_requests(tmp_path):
    c, _ = build(tmp_path, per_address_per_hour=2)
    codes = [c.post("/api/tenants/onboard", json=SUB).status_code for _ in range(4)]
    assert codes == [201, 201, 429, 429] and n_requests(tmp_path) == 2
    assert c.post("/api/tenants/onboard", json={**SUB, "contact": {**SUB["contact"], "work_email": "other@acme.com"}}).status_code == 201


def test_the_address_limit_ignores_case_and_spaces(tmp_path):
    c, _ = build(tmp_path, per_address_per_hour=1)
    assert c.post("/api/tenants/onboard", json=SUB).status_code == 201
    assert c.post("/api/tenants/onboard", json={**SUB, "contact": {**SUB["contact"], "work_email": "JO@Acme.com"}}).status_code == 429


def test_the_limiter_window_is_a_real_sliding_window(monkeypatch):
    from app import ratelimit
    t = [1000.0]
    monkeypatch.setattr(ratelimit.time, "monotonic", lambda: t[0])
    rl = ratelimit.RateLimiter(2, window=3600)
    assert rl.allow("k") and rl.allow("k") and not rl.allow("k")
    t[0] += 3599
    assert not rl.allow("k")
    t[0] += 2
    assert rl.allow("k") and rl.allow("other")


def test_the_forwarded_address_is_the_one_the_limit_uses(tmp_path):
    """Behind the gateway the caller is the single address the gateway wrote (uvicorn --proxy-headers); two callers do not share a bucket."""
    c, _ = build(tmp_path, rate_limit_per_minute=1)
    from starlette.testclient import TestClient as TC
    a = TC(c.app, client=("10.0.0.1", 5000))
    b = TC(c.app, client=("10.0.0.2", 5000))
    assert a.post("/api/tenants/onboard", json=SUB).status_code == 201
    assert a.post("/api/tenants/onboard", json={**SUB, "contact": {**SUB["contact"], "work_email": "x@acme.com"}}).status_code == 429
    assert b.post("/api/tenants/onboard", json={**SUB, "contact": {**SUB["contact"], "work_email": "y@acme.com"}}).status_code == 201


def test_the_limits_apply_to_the_confirm_and_login_routes_too(tmp_path):
    c, _ = build(tmp_path)
    codes = [c.post("/api/tenants/confirm", json={"token": "x"}).status_code for _ in range(25)]
    assert codes.count(429) >= 4 and set(codes) <= {400, 429}
    assert [c.post("/api/admin/login", json={"username": "a", "password": "b"}).status_code for _ in range(12)].count(429) >= 2


def test_the_verifier_itself_refuses_a_missing_or_oversized_token_without_asking_the_provider(tmp_path):
    p = Provider()
    p.good = {"x" * 5000}                                                 # even a token the provider would accept is not sent when it is absurdly long
    v = CaptchaVerifier(Settings(data_dir=str(tmp_path), captcha_site_key=SITE, captcha_secret=SECRET), p.client())
    assert v.check("x" * 5000) is False and v.check("") is False and v.check(None) is False and v.check(12345) is False and p.calls == []


def test_the_email_address_is_normalised_by_the_model_so_the_limit_sees_one_key():
    from app.domain import TenantSubmission
    a = TenantSubmission.model_validate({**SUB, "contact": {**SUB["contact"], "work_email": "  JO@Acme.COM "}})
    assert a.contact.work_email == "jo@acme.com"


def test_the_decision_links_routes_are_not_public_routes_for_embedding():
    from app.embed import is_public_path
    assert not is_public_path("/api/tenants/decision") and not is_public_path("/api/admin/requests") and not is_public_path("/api/health")
    assert is_public_path("/api/tenants/onboard") and is_public_path("/api/tenants/confirm") and is_public_path("/api/public/config")
