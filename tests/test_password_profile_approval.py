import re
import time
from decimal import Decimal

import boto3
from moto import mock_aws

from app.aws.cloudwatch import StructuredEventLogger
from app.models.domain import PhotographerRecord, UserRecord
from app.repositories.dynamodb_repo import (
    DynamoTableNames,
    create_dynamodb_repositories,
    create_dynamodb_tables,
)
from scripts.seed_data import seed_all
from tests.conftest import extract_csrf_token


def _login(client, email: str, password: str, expect_success: bool = True):
    page = client.get("/auth/login")
    csrf = extract_csrf_token(page.data)
    resp = client.post(
        "/auth/login",
        data={"csrf_token": csrf, "email": email, "password": password},
        follow_redirects=True,
    )
    if expect_success:
        assert resp.status_code == 200
        assert b"Signed in as" in resp.data
    return resp


def _logout(client, page_data: bytes):
    match = re.search(
        rb'action="/auth/logout"[^>]*>\s*<input[^>]*value="([^"]+)"',
        page_data,
    )
    csrf = match.group(1).decode("utf-8") if match else extract_csrf_token(page_data)
    return client.post("/auth/logout", data={"csrf_token": csrf}, follow_redirects=True)


def test_customer_and_photographer_change_password_and_validation(client, app):
    seed_all(app, include_sample_data=True)

    # 1. Customer change password flow
    _login(client, "customer@example.com", "CustomerPass123!")
    settings_page = client.get("/customer/settings")
    assert settings_page.status_code == 200
    csrf = extract_csrf_token(settings_page.data)

    # Incorrect current password rejected
    bad_cur = client.post(
        "/customer/settings",
        data={
            "csrf_token": csrf,
            "current_password": "WrongCurrentPassword!",
            "new_password": "NewCustomerPass123!",
            "confirm_new_password": "NewCustomerPass123!",
        },
    )
    assert bad_cur.status_code == 400
    assert b"Current password is incorrect" in bad_cur.data

    # Mismatched new passwords rejected
    mismatch = client.post(
        "/customer/settings",
        data={
            "csrf_token": csrf,
            "current_password": "CustomerPass123!",
            "new_password": "NewCustomerPass123!",
            "confirm_new_password": "DifferentPass123!",
        },
    )
    assert mismatch.status_code == 400
    assert b"New passwords must match" in mismatch.data

    # Valid change succeeds
    ok = client.post(
        "/customer/settings",
        data={
            "csrf_token": csrf,
            "current_password": "CustomerPass123!",
            "new_password": "NewCustomerPass123!",
            "confirm_new_password": "NewCustomerPass123!",
        },
        follow_redirects=True,
    )
    assert ok.status_code == 200
    assert b"Your password has been updated successfully" in ok.data

    # Verify old password fails & new password succeeds after logout
    _logout(client, ok.data)
    old_fail = _login(client, "customer@example.com", "CustomerPass123!", expect_success=False)
    assert old_fail.status_code == 401
    cust_ok = _login(client, "customer@example.com", "NewCustomerPass123!")
    _logout(client, cust_ok.data)

    # 2. Photographer change password flow
    _login(client, "ananya.rao@example.com", "DemoPass123!")
    p_settings = client.get("/photographer/settings")
    p_csrf = extract_csrf_token(p_settings.data)
    p_ok = client.post(
        "/photographer/settings",
        data={
            "csrf_token": p_csrf,
            "current_password": "DemoPass123!",
            "new_password": "NewPhotoPass123!",
            "confirm_new_password": "NewPhotoPass123!",
        },
        follow_redirects=True,
    )
    assert p_ok.status_code == 200
    assert b"Your password has been updated successfully" in p_ok.data
    _logout(client, p_ok.data)
    _login(client, "ananya.rao@example.com", "NewPhotoPass123!")


def test_forgot_password_token_expiry_single_use_and_non_enumeration(client, app):
    seed_all(app, include_sample_data=True)

    login_page = client.get("/auth/login")
    assert b"Forgot Password?" in login_page.data

    forgot_page = client.get("/auth/forgot-password")
    assert forgot_page.status_code == 200
    csrf = extract_csrf_token(forgot_page.data)

    # Unregistered email gives generic message and NO reset URL
    unreg = client.post(
        "/auth/forgot-password",
        data={"csrf_token": csrf, "email": "nobody@example.com"},
    )
    assert unreg.status_code == 200
    assert b"If an active account exists" in unreg.data
    assert b"/auth/reset-password/" not in unreg.data

    # Registered email in local mode prepares single-use dev link
    reg = client.post(
        "/auth/forgot-password",
        data={"csrf_token": csrf, "email": "customer@example.com"},
    )
    assert reg.status_code == 200
    assert b"If an active account exists" in reg.data
    assert b"Development Mode Notice (No Email Sent)" in reg.data

    match = re.search(rb"/auth/reset-password/([A-Za-z0-9_.-]+)", reg.data)
    assert match is not None
    token = match.group(1).decode("utf-8")

    # Tampered / invalid token is rejected
    bad_tok = client.get("/auth/reset-password/invalid.token.value")
    assert bad_tok.status_code == 400

    # Expired token is rejected at service layer
    auth_service = app.extensions["services"]["auth"]
    time.sleep(1.1)
    assert (
        auth_service.verify_password_reset_token(
            token, app.config["SECRET_KEY"], max_age=0
        )
        is None
    )

    # Valid token resets password
    reset_get = client.get(f"/auth/reset-password/{token}")
    assert reset_get.status_code == 200
    r_csrf = extract_csrf_token(reset_get.data)
    reset_post = client.post(
        f"/auth/reset-password/{token}",
        data={
            "csrf_token": r_csrf,
            "new_password": "RecoveredPass123!",
            "confirm_new_password": "RecoveredPass123!",
        },
        follow_redirects=True,
    )
    assert reset_post.status_code == 200
    assert b"Your password has been reset" in reset_post.data

    # Reusing the exact same token a second time MUST fail
    reuse = client.get(f"/auth/reset-password/{token}")
    assert reuse.status_code == 400

    # Login succeeds with the new password
    _login(client, "customer@example.com", "RecoveredPass123!")


def test_customer_and_photographer_profile_editing_and_persistence(client, app):
    seed_all(app, include_sample_data=True)

    # 1. Customer edits profile, logs out, logs back in -> persists
    _login(client, "customer@example.com", "CustomerPass123!")
    edit_page = client.get("/customer/profile?edit=1")
    assert edit_page.status_code == 200
    assert b"Cancel" in edit_page.data
    csrf = extract_csrf_token(edit_page.data)

    save = client.post(
        "/customer/profile",
        data={"csrf_token": csrf, "name": "Priya Sharma-Kapoor"},
        follow_redirects=True,
    )
    assert save.status_code == 200
    assert b"Your profile has been updated" in save.data
    assert b"Priya Sharma-Kapoor" in save.data

    _logout(client, save.data)
    relogin = _login(client, "customer@example.com", "CustomerPass123!")
    assert b"Priya Sharma-Kapoor" in relogin.data

    # Customer cannot edit photographer profile (403)
    assert (
        client.post(
            "/photographer/profile",
            data={"csrf_token": extract_csrf_token(relogin.data), "name": "Hack"},
        ).status_code
        == 403
    )
    _logout(client, relogin.data)

    # 2. Photographer edits profile from /photographer/profile-view -> UserRecord.name also syncs
    _login(client, "ananya.rao@example.com", "DemoPass123!")
    p_edit = client.get("/photographer/profile-view?edit=1")
    assert p_edit.status_code == 200
    p_csrf = extract_csrf_token(p_edit.data)

    p_save = client.post(
        "/photographer/profile",
        data={
            "csrf_token": p_csrf,
            "next": "profile_view",
            "name": "Ananya Rao Studio",
            "primary_category": "Wedding",
            "extra_categories": "Wedding, Pre-Wedding, Portrait",
            "location": "Udaipur",
            "timezone": "Asia/Kolkata",
            "experience_years": 9,
            "price_per_hour": "4800.00",
            "profile_image": "/static/images/photographer-1.jpg",
            "portfolio_images": "/static/images/portfolio-wedding-1.jpg\n/static/images/cat-prewedding.jpg",
            "bio": "Destination wedding and pre-wedding storyteller across Udaipur and Mumbai.",
        },
        follow_redirects=True,
    )
    assert p_save.status_code == 200
    assert b"Studio profile updated successfully" in p_save.data
    assert b"Ananya Rao Studio" in p_save.data
    assert b"Udaipur" in p_save.data

    _logout(client, p_save.data)
    p_relogin = _login(client, "ananya.rao@example.com", "DemoPass123!")
    assert b"Signed in as Ananya Rao Studio" in p_relogin.data
    assert b"<span>Ananya Rao Studio</span>" in p_relogin.data


def test_photographer_admin_approval_pending_rejected_and_approved_workflow(client, app):
    seed_all(app, include_sample_data=True)
    auth_service = app.extensions["services"]["auth"]
    auth_service.seed_admin("admin@example.com", "AdminSecret123!")

    # Register new photographer -> starts pending
    p_user = auth_service.register_user(
        name="Siddharth Bose",
        email="sid.bose@example.com",
        password="PhotoPass123!",
        role="photographer",
        location="Kolkata",
        primary_category="Birthday",
        price_per_hour=Decimal("2200.00"),
    )

    # Not visible in public search while pending
    assert b"Siddharth Bose" not in client.get("/photographers/?category=Birthday").data

    # Pending photographer can edit own profile and add availability, cannot self-approve
    _login(client, "sid.bose@example.com", "PhotoPass123!")
    dash = client.get("/photographer/dashboard")
    assert b"Pending Admin Approval" in dash.data
    p_csrf = extract_csrf_token(dash.data)

    self_approve = client.post(
        f"/admin/photographers/{p_user.user_id}/status",
        data={"csrf_token": p_csrf, "approval_status": "approved"},
    )
    assert self_approve.status_code == 403
    _logout(client, dash.data)

    # Admin rejects photographer -> photographer sees Rejected banner, still hidden publicly
    _login(client, "admin@example.com", "AdminSecret123!")
    admin_dash = client.get("/admin/dashboard")
    assert b"Review" in admin_dash.data
    assert b"Reject" in admin_dash.data
    a_csrf = extract_csrf_token(admin_dash.data)

    rej = client.post(
        f"/admin/photographers/{p_user.user_id}/status",
        data={"csrf_token": a_csrf, "approval_status": "rejected"},
        follow_redirects=True,
    )
    assert rej.status_code == 200
    assert b"status updated to rejected" in rej.data
    assert b"Siddharth Bose" not in client.get("/photographers/?category=Birthday").data
    _logout(client, rej.data)

    _login(client, "sid.bose@example.com", "PhotoPass123!")
    rej_dash = client.get("/photographer/dashboard")
    assert b"Rejected" in rej_dash.data
    _logout(client, rej_dash.data)

    # Admin approves photographer -> appears in public Birthday search and dashboard matches
    _login(client, "admin@example.com", "AdminSecret123!")
    a_dash2 = client.get("/admin/dashboard")
    a_csrf2 = extract_csrf_token(a_dash2.data)
    app_resp = client.post(
        f"/admin/photographers/{p_user.user_id}/status",
        data={"csrf_token": a_csrf2, "approval_status": "approved"},
        follow_redirects=True,
    )
    assert app_resp.status_code == 200
    assert b"Siddharth Bose" in client.get("/photographers/?category=Birthday").data
    _logout(client, app_resp.data)

    _login(client, "sid.bose@example.com", "PhotoPass123!")
    app_dash = client.get("/photographer/dashboard")
    assert b"Status: Approved" in app_dash.data


@mock_aws
def test_dynamodb_password_name_and_rejection_updates():
    tables = DynamoTableNames(
        users="capturemoments_users",
        photographers="capturemoments_photographers",
        availability="capturemoments_availability",
        bookings="capturemoments_bookings",
        slot_locks="capturemoments_slot_locks",
    )
    ddb = boto3.client("dynamodb", region_name="ap-south-1")
    create_dynamodb_tables(ddb, tables)
    logger = StructuredEventLogger(app_env="production")
    repos = create_dynamodb_repositories("ap-south-1", tables, logger, client=ddb)

    repos.users.create_user(
        UserRecord(
            user_id="u-1",
            email="u1@example.com",
            password_hash="old_hash",
            name="Old Name",
            role="photographer",
        )
    )
    repos.users.update_password_hash("u-1", "new_hash")
    repos.users.update_name("u-1", "New Name")
    fetched = repos.users.get_by_id("u-1")
    assert fetched.password_hash == "new_hash"
    assert fetched.name == "New Name"

    repos.photographers.create_or_update(
        PhotographerRecord(
            photographer_id="u-1",
            name="New Name",
            primary_category="Birthday",
            categories=["Birthday"],
            location="Mumbai",
            bio="Photographer bio text here.",
            experience_years=3,
            price_per_hour=Decimal("2500.00"),
            approval_status="pending",
        )
    )
    updated_p = repos.photographers.update_approval_status("u-1", "rejected")
    assert updated_p.approval_status == "rejected"
