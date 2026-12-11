# Copyright (c) 2026 ReLU Technologies Private Limited. All rights reserved.
"""Task B9: the application cannot start with a missing or guessable credential, in any environment, and no default exists to fall back to."""
import time
import uuid

import jwt
import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.repository import JsonFileTenantRepository
from tests.creds import ACTION_SECRET, ADMIN_PASSWORD, SESSION_SECRET, STRONG

OLD_ADMIN_PASSWORD = "admin123"
OLD_SESSION_DEFAULT = "dev-only-session-secret-change-me-0123456789"
OLD_ACTION_DEFAULT = "dev-only-insecure-secret-change-me-0123456789"
ENV = ("ADMIN_USERNAME", "ADMIN_PASSWORD", "SESSION_SECRET", "ACTION_TOKEN_SECRET", "APP_ENV")


def clean(monkeypatch, **env):
    for k in ENV:
        monkeypatch.delenv(k, raising=False)
    for k, v in env.items():
        monkeypatch.setenv(k, v)


def refuse(**kw) -> str:
    with pytest.raises(RuntimeError) as e:
        Settings(**kw).validate()
    return str(e.value)


# ---------------------------------------------------------------- there is no default
@pytest.mark.parametrize("env", ["development", "production", "staging", ""])
def test_nothing_set_is_refused_in_every_environment_and_all_three_are_named(env, monkeypatch):
    clean(monkeypatch, APP_ENV=env or "development")
    with pytest.raises(RuntimeError) as e:
        Settings.from_env()
    msg = str(e.value)
    assert "ADMIN_PASSWORD is not set" in msg and "SESSION_SECRET is not set" in msg and "ACTION_TOKEN_SECRET is not set" in msg
    assert "no default" in msg and "secrets.token_urlsafe" in msg                     # it tells the operator how to fix it
    assert ("Keycloak sign-in is required in production" in msg) == (env == "production")


def test_each_missing_value_is_reported_on_its_own(monkeypatch):
    for omit, name in (("admin_password", "ADMIN_PASSWORD"), ("session_secret", "SESSION_SECRET"), ("action_token_secret", "ACTION_TOKEN_SECRET")):
        kw = {k: v for k, v in STRONG.items() if k != omit}
        msg = refuse(**kw)
        assert f"{name} is not set" in msg and msg.count("is not set") == 1


def test_the_app_will_not_even_be_built_from_unvalidated_settings():
    with pytest.raises(RuntimeError, match="Refusing to start"):
        create_app(Settings(), JsonFileTenantRepository("/tmp/never-created-b9"))


def test_nothing_in_the_code_supplies_a_default(monkeypatch, tmp_path):
    clean(monkeypatch)
    s = Settings(data_dir=str(tmp_path))
    assert (s.admin_password, s.session_secret, s.action_token_secret) == ("", "", "")        # the dataclass defaults are empty, and validate() no longer fills them
    with pytest.raises(RuntimeError):
        s.validate()
    assert (s.admin_password, s.session_secret, s.action_token_secret) == ("", "", "")        # still empty afterwards: validate() never invents one


# ---------------------------------------------------------------- the old defaults are dead
def test_the_old_default_password_no_longer_logs_in_when_a_real_one_is_set(tmp_path):
    s = Settings(data_dir=str(tmp_path), **STRONG)
    s.validate()
    c = TestClient(create_app(s, JsonFileTenantRepository(str(tmp_path))))
    assert c.post("/api/admin/login", json={"username": "admin", "password": OLD_ADMIN_PASSWORD}).status_code == 401
    assert c.post("/api/admin/login", json={"username": "admin", "password": ADMIN_PASSWORD}).status_code == 200


def test_a_session_forged_from_the_old_default_secret_is_refused(tmp_path):
    s = Settings(data_dir=str(tmp_path), **STRONG)
    s.validate()
    c = TestClient(create_app(s, JsonFileTenantRepository(str(tmp_path))))
    forged = jwt.encode({"sub": "attacker", "typ": "admin", "exp": int(time.time()) + 600}, OLD_SESSION_DEFAULT, algorithm="HS256")
    assert c.get("/api/admin/requests", headers={"authorization": f"Bearer {forged}"}).status_code == 401


def test_an_approve_or_reject_link_forged_from_the_old_default_secret_is_refused(tmp_path):
    s = Settings(data_dir=str(tmp_path), **STRONG)
    s.validate()
    c = TestClient(create_app(s, JsonFileTenantRepository(str(tmp_path))))
    ref = c.post("/api/tenants/onboard", json={"organization": {"company_name": "Acme", "data_residency": "IN_AP_SOUTH_1"},
                                              "contact": {"name": "Jo Doe", "work_email": "jo@acme.com", "role": "CTO", "phone": "9999911111"}}).json()["request_ref"]
    now = int(time.time())
    forged = jwt.encode({"tenant_id": ref, "action": "REJECT", "jti": uuid.uuid4().hex, "iat": now, "exp": now + 600}, OLD_ACTION_DEFAULT, algorithm="HS256")
    assert c.get("/api/tenants/decision", params={"token": forged}).status_code == 400


# ---------------------------------------------------------------- weak values are refused
@pytest.mark.parametrize("pw", ["", "short", "elevenchars", "x" * 11])
def test_a_short_or_empty_password_is_refused(pw):
    assert "ADMIN_PASSWORD" in refuse(**{**STRONG, "admin_password": pw})


@pytest.mark.parametrize("bad", ["admin123", "Admin123", "ADMIN123", "password123", "changeme", "letmein", "relucloud", "RELUSYS", OLD_SESSION_DEFAULT, OLD_ACTION_DEFAULT])
def test_the_old_default_and_other_short_common_values_are_refused_whatever_the_case(bad):
    assert "ADMIN_PASSWORD" in refuse(**{**STRONG, "admin_password": bad})


@pytest.mark.parametrize("bad", ["Administrator", "ADMINISTRATOR123", "Password12345", "PasswordPassword", "123456789012", "Qwertyuiop12", "AdminAdminAdmin", "RELUADMIN1234"])
def test_long_common_passwords_are_refused_only_by_the_list_whatever_the_case(bad):
    """These are long enough to pass the length rule and varied enough to pass the variety rule, so the known-bad list is what refuses them."""
    assert len(bad) >= 12 and "known default" in refuse(**{**STRONG, "admin_password": bad})


@pytest.mark.parametrize("bad", ["Administrator" * 3, "correct-horse-" * 4, "Zq7mXv3Lp9Rt2wKe" * 2, "Zq7mXv3Lp9Rt2wKe" * 2 + "Zq7mX"])
def test_a_repeated_pattern_is_refused_even_when_long_and_varied(bad):
    """Long enough for every field and with plenty of different characters, yet the same block over and over: not random, so guessable."""
    assert len(bad) >= 32 and len(set(bad.lower())) >= 5
    assert "short pattern repeated" in refuse(**{**STRONG, "session_secret": bad})
    assert "short pattern repeated" in refuse(**{**STRONG, "action_token_secret": bad})
    assert "short pattern repeated" in refuse(**{**STRONG, "admin_password": bad})


@pytest.mark.parametrize("bad", ["AdminAdminAdminAdmin", "Qw3rty!9Qw3rty!9", "Hunter2!Hunter2!Hunter2!"])
def test_a_repeated_pattern_is_refused_as_a_password_even_when_shorter(bad):
    assert len(bad) >= 12 and "short pattern repeated" in refuse(**{**STRONG, "admin_password": bad})


def test_a_genuinely_random_value_is_never_mistaken_for_a_pattern():
    import secrets
    for _ in range(300):
        Settings(**{**STRONG, "session_secret": secrets.token_urlsafe(32), "action_token_secret": secrets.token_urlsafe(32),
                    "admin_password": secrets.token_urlsafe(16)}).validate()


@pytest.mark.parametrize("bad", ["change-me-to-a-long-random-secret-value", "your-secret-goes-here-0123456789abcdef", "REPLACE_ME_REPLACE_ME_REPLACE_ME_12",
                                 "this-is-just-an-example-secret-value-1", "placeholder-placeholder-placeholder-1"])
def test_placeholder_secrets_are_refused(bad):
    assert "looks like a placeholder" in refuse(**{**STRONG, "session_secret": bad})
    assert "looks like a placeholder" in refuse(**{**STRONG, "action_token_secret": bad})


@pytest.mark.parametrize("bad", ["a" * 40, "ab" * 20, "abab" * 10, "0" * 64, "1234" * 10])
def test_low_variety_secrets_are_refused(bad):
    assert "too few different characters" in refuse(**{**STRONG, "session_secret": bad})


@pytest.mark.parametrize("short", ["x" * 31, "tooShortSecret", ""])
def test_a_short_secret_is_refused(short):
    assert "SESSION_SECRET" in refuse(**{**STRONG, "session_secret": short})
    assert "ACTION_TOKEN_SECRET" in refuse(**{**STRONG, "action_token_secret": short})


def test_the_password_may_not_contain_the_username():
    assert "contains the username" in refuse(**{**STRONG, "admin_username": "relu", "admin_password": "my-relu-Strong-Passw0rd"})
    Settings(**{**STRONG, "admin_username": "relu", "admin_password": "Tq4#vN8!pLw2-Zc7Xe9Rb"}).validate()


def test_the_three_values_must_all_be_different():
    same = "Zr8#Kd2!Wm5-Bq7Ty3Lc9Hn4Vx6Pe1Js0"
    msg = refuse(admin_password=same, session_secret=same, action_token_secret=same)
    pairs = {frozenset(line.split(" must be different")[0].replace("  - ", "").split(" and ")) for line in msg.splitlines() if "must be different" in line}
    assert pairs == {frozenset({"ADMIN_PASSWORD", "SESSION_SECRET"}), frozenset({"ADMIN_PASSWORD", "ACTION_TOKEN_SECRET"}), frozenset({"SESSION_SECRET", "ACTION_TOKEN_SECRET"})}
    assert "different" in refuse(**{**STRONG, "session_secret": STRONG["action_token_secret"]})
    kc = dict(keycloak_url="https://keycloak.example.com/auth", keycloak_realm="relucloud", keycloak_client_id="portal")
    Settings(action_token_secret=same, **kc).validate()                              # in Keycloak mode there is only one secret, so nothing to compare


def test_an_empty_username_is_refused():
    assert "ADMIN_USERNAME must not be empty" in refuse(**{**STRONG, "admin_username": "  "})


# ---------------------------------------------------------------- reporting
def test_every_problem_is_reported_at_once_so_the_operator_fixes_them_in_one_go():
    msg = refuse(admin_password="short", session_secret="x" * 5, action_token_secret="", confirm_token_ttl_hours=0, smtp_tls="maybe")
    for part in ("ADMIN_PASSWORD must be at least 12", "SESSION_SECRET must be at least 32", "ACTION_TOKEN_SECRET is not set", "CONFIRM_TOKEN_TTL_HOURS", "SMTP_TLS"):
        assert part in msg, part


@pytest.mark.parametrize("name,kw", [
    ("ADMIN_PASSWORD", {"admin_password": "changeme-changeme"}), ("ADMIN_PASSWORD", {"admin_password": "admin123"}),
    ("ADMIN_PASSWORD", {"admin_password": "short-pw"}),
    ("SESSION_SECRET", {"session_secret": "change-me-change-me-change-me-12345"}), ("SESSION_SECRET", {"session_secret": "q" * 40}),
    ("ACTION_TOKEN_SECRET", {"action_token_secret": "example-example-example-example-1"}),
])
def test_an_error_message_never_contains_a_secrets_value(name, kw):
    msg = refuse(**{**STRONG, **kw})
    for value in list(kw.values()) + list(STRONG.values()):
        assert value not in msg, "the message printed a credential"
    assert name in msg


# ---------------------------------------------------------------- strong values work
def test_strong_built_in_credentials_are_accepted_in_development():
    Settings(env="development", **STRONG).validate()


def test_strong_credentials_with_keycloak_are_accepted_in_production():
    kc = dict(keycloak_url="https://keycloak.example.com/auth", keycloak_realm="relucloud", keycloak_client_id="tenant-onboarding-portal",
              captcha_site_key="0x4AAAAAAA-site-key", captcha_secret="0x4AAAAAAA-secret-key")
    Settings(env="production", action_token_secret=STRONG["action_token_secret"], **kc).validate()          # Keycloak mode needs no admin password
    Settings(env="production", **STRONG, **kc).validate()


def test_values_come_from_the_environment_and_are_used(monkeypatch, tmp_path):
    clean(monkeypatch, ADMIN_PASSWORD=ADMIN_PASSWORD, SESSION_SECRET=SESSION_SECRET, ACTION_TOKEN_SECRET=ACTION_SECRET, ADMIN_USERNAME="ops-lead")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    s = Settings.from_env()
    c = TestClient(create_app(s, JsonFileTenantRepository(str(tmp_path))))
    assert c.post("/api/admin/login", json={"username": "ops-lead", "password": ADMIN_PASSWORD}).status_code == 200
    assert c.post("/api/admin/login", json={"username": "admin", "password": ADMIN_PASSWORD}).status_code == 401


def test_a_long_random_password_with_spaces_and_symbols_is_fine():
    Settings(**{**STRONG, "admin_password": "correct horse battery staple 7!"}).validate()


def test_validate_is_idempotent():
    s = Settings(**STRONG)
    s.validate()
    s.validate()
    create_app(s, JsonFileTenantRepository("/tmp/b9-idem")).router        # building the app validates a third time
