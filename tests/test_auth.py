import os
from decimal import Decimal

import pytest

from app import create_app
from app.repositories.base import DuplicateEmailError, ValidationError
from tests.conftest import extract_csrf_token


def test_register_customer_and_login_logout(client, app):
    reg_page = client.get("/auth/register")
    assert reg_page.status_code == 200
    csrf_token = extract_csrf_token(reg_page.data)

    resp = client.post(
        "/auth/register",
        data={
            "csrf_token": csrf_token,
            "name": "Asha Nair",
            "email": "asha@example.com",
            "role": "customer",
            "password": "StrongPassword123!",
            "confirm_password": "StrongPassword123!",
        },
        follow_redirects=True,
    )
    assert resp.status_code == 200
    assert b"Account is ready" in resp.data or b"Welcome to CaptureMoments" in resp.data

    # Password must be hashed, never plaintext
    repos = app.extensions["repos"]
    stored = repos.users.get_by_email("asha@example.com")
    assert stored is not None
    assert stored.password_hash != "StrongPassword123!"
    assert stored.role == "customer"

    # Login
    login_page = client.get("/auth/login")
    login_csrf = extract_csrf_token(login_page.data)
    login_resp = client.post(
        "/auth/login",
        data={
            "csrf_token": login_csrf,
            "email": "asha@example.com",
            "password": "StrongPassword123!",
        },
        follow_redirects=True,
    )
    assert login_resp.status_code == 200
    assert b"Signed in as Asha Nair" in login_resp.data

    # Logout (POST with CSRF)
    logout_csrf = extract_csrf_token(login_resp.data)
    logout_resp = client.post(
        "/auth/logout",
        data={"csrf_token": logout_csrf},
        follow_redirects=True,
    )
    assert logout_resp.status_code == 200
    assert b"You have been signed out" in logout_resp.data


def test_register_photographer_starts_pending(client, app):
    reg_page = client.get("/auth/register")
    csrf_token = extract_csrf_token(reg_page.data)

    resp = client.post(
        "/auth/register",
        data={
            "csrf_token": csrf_token,
            "name": "Vikram Das",
            "email": "vikram@example.com",
            "role": "photographer",
            "password": "PhotoPass123!",
            "confirm_password": "PhotoPass123!",
            "primary_category": "Wedding",
            "location": "Jaipur",
            "experience_years": 4,
            "price_per_hour": "3500.00",
            "bio": "Heritage wedding photographer.",
        },
        follow_redirects=True,
    )
    assert resp.status_code == 200
    assert b"Pending admin approval" in resp.data

    repos = app.extensions["repos"]
    user = repos.users.get_by_email("vikram@example.com")
    assert user is not None and user.role == "photographer"
    profile = repos.photographers.get_by_id(user.user_id)
    assert profile is not None
    assert profile.approval_status == "pending"
    assert profile.price_per_hour == Decimal("3500.00")


def test_public_registration_rejects_admin_role(client, app):
    reg_page = client.get("/auth/register")
    csrf_token = extract_csrf_token(reg_page.data)

    # Attempt privilege escalation via forged role="admin" on web form
    resp = client.post(
        "/auth/register",
        data={
            "csrf_token": csrf_token,
            "name": "Evil Admin",
            "email": "evil@example.com",
            "role": "admin",
            "password": "AdminPass123!",
            "confirm_password": "AdminPass123!",
        },
    )
    assert resp.status_code == 200 or resp.status_code == 400
    assert app.extensions["repos"].users.get_by_email("evil@example.com") is None

    # Service layer also blocks role="admin" directly
    auth_service = app.extensions["services"]["auth"]
    with pytest.raises(ValidationError):
        auth_service.register_user(
            name="Evil Admin",
            email="evil2@example.com",
            password="AdminPass123!",
            role="admin",
        )


def test_duplicate_email_rejected(app):
    auth_service = app.extensions["services"]["auth"]
    auth_service.register_user(
        name="First User",
        email="dup@example.com",
        password="Password123!",
        role="customer",
    )
    with pytest.raises(DuplicateEmailError):
        auth_service.register_user(
            name="Second User",
            email="DUP@example.com",
            password="Password123!",
            role="customer",
        )


def test_csrf_protection_rejects_missing_token(client):
    resp = client.post(
        "/auth/login",
        data={"email": "nobody@example.com", "password": "Password123!"},
    )
    assert resp.status_code == 400


def test_admin_created_only_via_seed_and_auth_works(app):
    auth_service = app.extensions["services"]["auth"]
    admin = auth_service.seed_admin("admin@example.com", "AdminSecret123!")
    assert admin.role == "admin"

    verified = auth_service.authenticate("admin@example.com", "AdminSecret123!")
    assert verified is not None
    assert verified.role == "admin"


def test_production_config_fails_loudly_without_env(monkeypatch):
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.delenv("SNS_TOPIC_ARN", raising=False)
    monkeypatch.setenv("SECRET_KEY", "dev-local-only-change-in-production")
    with pytest.raises(RuntimeError):
        create_app(app_env="production")


def test_login_rate_limiting(rate_limited_app):
    client = rate_limited_app.test_client()
    login_page = client.get("/auth/login")
    csrf_token = extract_csrf_token(login_page.data)

    statuses = []
    for _ in range(12):
        r = client.post(
            "/auth/login",
            data={
                "csrf_token": csrf_token,
                "email": "noone@example.com",
                "password": "wrongpassword",
            },
        )
        statuses.append(r.status_code)
    assert 429 in statuses


def test_register_login_incorrect_password_and_email_whitespace(client):
    reg_page = client.get("/auth/register")
    reg_csrf = extract_csrf_token(reg_page.data)
    reg_resp = client.post(
        "/auth/register",
        data={
            "csrf_token": reg_csrf,
            "name": "  Maya Verma  ",
            "email": "  Maya.Verma@Example.com  ",
            "role": "customer",
            "password": "MySecretPassword1!",
            "confirm_password": "MySecretPassword1!",
        },
        follow_redirects=True,
    )
    assert reg_resp.status_code == 200
    assert b"Welcome to CaptureMoments" in reg_resp.data

    # Incorrect password must fail with 401
    login_page = client.get("/auth/login")
    login_csrf = extract_csrf_token(login_page.data)
    bad_resp = client.post(
        "/auth/login",
        data={
            "csrf_token": login_csrf,
            "email": "maya.verma@example.com",
            "password": "WrongPassword999!",
        },
    )
    assert bad_resp.status_code == 401
    assert b"Invalid email or password" in bad_resp.data

    # Correct password with whitespace/mixed case must succeed
    good_resp = client.post(
        "/auth/login",
        data={
            "csrf_token": login_csrf,
            "email": "  MAYA.VERMA@example.com ",
            "password": "MySecretPassword1!",
        },
        follow_redirects=True,
    )
    assert good_resp.status_code == 200
    assert b"Signed in as Maya Verma" in good_resp.data


def test_local_mode_persists_users_across_restarts_and_external_seed(tmp_path, monkeypatch):
    data_file = tmp_path / "local_data.json"
    monkeypatch.setenv("APP_ENV", "local")
    monkeypatch.setenv("LOCAL_DATA_FILE", str(data_file))

    # Server instance 1: register user via HTTP
    app1 = create_app(app_env="local")
    app1.config["RATELIMIT_ENABLED"] = False
    c1 = app1.test_client()
    csrf1 = extract_csrf_token(c1.get("/auth/register").data)
    reg_resp = c1.post(
        "/auth/register",
        data={
            "csrf_token": csrf1,
            "name": "Persistent User",
            "email": "persist@example.com",
            "role": "customer",
            "password": "PersistPass123!",
            "confirm_password": "PersistPass123!",
        },
    )
    assert reg_resp.status_code == 302
    assert data_file.exists()

    # Server instance 2 (after restart): login must still succeed
    app2 = create_app(app_env="local")
    app2.config["RATELIMIT_ENABLED"] = False
    c2 = app2.test_client()
    csrf2 = extract_csrf_token(c2.get("/auth/login").data)
    login_resp = c2.post(
        "/auth/login",
        data={
            "csrf_token": csrf2,
            "email": "persist@example.com",
            "password": "PersistPass123!",
        },
        follow_redirects=True,
    )
    assert login_resp.status_code == 200
    assert b"Signed in as Persistent User" in login_resp.data

    # External process (e.g. scripts/seed_data.py) adds Admin to same file while app2 is running
    import time

    time.sleep(0.02)
    app_seed = create_app(app_env="local")
    app_seed.extensions["services"]["auth"].seed_admin(
        "admin@example.com", "AdminSecret123!"
    )

    # Already-running app2 syncs from disk and authenticates the newly seeded Admin
    c2_logout_csrf = extract_csrf_token(login_resp.data)
    c2.post("/auth/logout", data={"csrf_token": c2_logout_csrf})
    csrf3 = extract_csrf_token(c2.get("/auth/login").data)
    admin_resp = c2.post(
        "/auth/login",
        data={
            "csrf_token": csrf3,
            "email": "admin@example.com",
            "password": "AdminSecret123!",
        },
        follow_redirects=True,
    )
    assert admin_resp.status_code == 200
    assert b"Signed in as Platform Admin" in admin_resp.data
