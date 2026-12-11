# Copyright (c) 2026 ReLU Technologies Private Limited. All rights reserved.
"""Test-only credentials. The application has NO default credentials (task B9), so every test that builds Settings passes these explicitly.

They are long, varied and unrelated to each other so they satisfy the same checks as real ones; they are not secrets and are used nowhere
outside the tests."""
ADMIN_USER = "admin"
ADMIN_PASSWORD = "Tq4#vN8!pLw2-Zc7Xe9Rb"
SESSION_SECRET = "s3ss10n-Kq8Wm2Ve5Ty7Ux1Oi4Pa6Nb9Hc3Gd0Fj"
ACTION_SECRET = "act10n-Ld5Zr8Bn2Mk6Qv1Wt4Yx7Hs3Je9Cu0Pf"          # tests that sign their own links use this same value

# what a test spreads into Settings(...)
STRONG = dict(admin_password=ADMIN_PASSWORD, session_secret=SESSION_SECRET, action_token_secret=ACTION_SECRET)


def login(client):
    """Sign the test client in as the admin and return the Authorization header value."""
    tok = client.post("/api/admin/login", json={"username": ADMIN_USER, "password": ADMIN_PASSWORD}).json()["token"]
    return f"Bearer {tok}"
