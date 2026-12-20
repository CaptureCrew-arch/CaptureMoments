from datetime import date, timedelta
from pathlib import Path

from scripts.seed_data import seed_all
from tests.conftest import extract_csrf_token


def _login(client, email: str, password: str):
    page = client.get("/auth/login")
    csrf = extract_csrf_token(page.data)
    resp = client.post(
        "/auth/login",
        data={"csrf_token": csrf, "email": email, "password": password},
        follow_redirects=True,
    )
    assert resp.status_code == 200
    assert b"profileDropdownBtn" in resp.data
    return resp


def test_homepage_branding_categories_and_logged_out_visibility(client, app):
    seed_all(app, include_sample_data=True)
    resp = client.get("/")
    assert resp.status_code == 200

    # Branding & sections
    assert b"Capture Your Moments, Preserve Your Memories." in resp.data
    assert b"Explore Photographers" in resp.data
    assert b"Developed by Capture C Crew" in resp.data
    assert b"Why Choose CaptureMoments?" in resp.data
    assert b"How CaptureMoments Works" in resp.data

    # All 8 showcase categories present
    for title in (
        b"Birthday Photography",
        b"Wedding Photography",
        b"Pre-Wedding Photography",
        b"Maternity Photography",
        b"Graduation Photography",
        b"Event Photography",
        b"Portrait Photography",
        b"Family Photography",
    ):
        assert title in resp.data

    # Logged-out visitor MUST NOT see sidebar or profile dropdown
    assert b"cm-sidebar" not in resp.data
    assert b"profileDropdownBtn" not in resp.data

    # Protected routes redirect logged-out visitors to login
    for path in (
        "/customer/dashboard",
        "/customer/bookings",
        "/customer/favorites",
        "/customer/notifications",
        "/customer/profile",
        "/customer/settings",
        "/photographer/dashboard",
        "/photographer/bookings",
        "/photographer/notifications",
        "/photographer/profile-view",
        "/photographer/settings",
    ):
        r = client.get(path, follow_redirects=False)
        assert r.status_code == 302
        assert "/auth/login" in r.headers["Location"]


def test_category_filtering_multi_category_and_empty_state(client, app):
    seed_all(app, include_sample_data=True)

    # Ananya Rao has categories ["Wedding", "Portrait"]
    r_wed = client.get("/photographers/?category=Wedding")
    assert r_wed.status_code == 200
    assert b"Ananya Rao" in r_wed.data
    assert b"Rohan Kapoor" not in r_wed.data

    r_por = client.get("/photographers/?category=Portrait")
    assert r_por.status_code == 200
    assert b"Ananya Rao" in r_por.data
    assert b"Kabir Sen" in r_por.data

    # Empty category (no Birthday photographers seeded) shows clean empty state, no fake profiles
    r_bday = client.get("/photographers/?category=Birthday")
    assert r_bday.status_code == 200
    assert b"No matching photographers found" in r_bday.data
    assert b"Ananya Rao" not in r_bday.data


def test_profile_shows_packages_and_sample_labels(client, app):
    seed_all(app, include_sample_data=True)
    resp = client.get("/photographers/11111111-1111-4111-8111-111111111101")
    assert resp.status_code == 200
    assert b"Photography Packages" in resp.data
    assert b"Essential Session (Sample)" in resp.data
    assert b"Sample Estimates from Hourly Rate" in resp.data
    assert b"4500" in resp.data


def test_customer_sidebar_dropdown_favorites_notifications_and_rbac(client, app):
    seed_all(app, include_sample_data=True)
    login_resp = _login(client, "customer@example.com", "CustomerPass123!")

    # Customer initials avatar ("PS" for Priya Sharma), Customer sidebar links, no Photographer links
    assert b">PS<" in login_resp.data
    assert b"Customer Menu" in login_resp.data
    assert b"Favorites" in login_resp.data
    assert b"Photographer Menu" not in login_resp.data

    # Toggle session favorite
    pid = "11111111-1111-4111-8111-111111111101"
    fav_csrf = extract_csrf_token(login_resp.data)
    toggle_resp = client.post(
        f"/customer/favorites/{pid}/toggle",
        data={"csrf_token": fav_csrf},
        follow_redirects=True,
    )
    assert toggle_resp.status_code == 200
    assert b"Ananya Rao" in toggle_resp.data

    # Book photographer -> verify in My Bookings & Notifications
    tomorrow = (date.today() + timedelta(days=1)).isoformat()
    b_new = client.get(f"/bookings/new/{pid}")
    sub = client.post(
        f"/bookings/submit/{pid}",
        data={
            "csrf_token": extract_csrf_token(b_new.data),
            "category": "Wedding",
            "session_date": tomorrow,
            "time_slot": "10:00-12:00",
            "event_location": "Bandra, Mumbai",
            "requirements": "Candid shots",
        },
        follow_redirects=True,
    )
    assert sub.status_code == 200

    for ok_path, expected in (
        ("/customer/bookings", b"Ananya Rao"),
        ("/customer/notifications", b"Booking with Ananya Rao is Pending"),
        ("/customer/profile", b"customer@example.com"),
        ("/customer/settings", b"Account Settings"),
    ):
        r = client.get(ok_path)
        assert r.status_code == 200
        assert expected in r.data

    # Customer must be blocked (403) from Photographer routes
    for forbidden in (
        "/photographer/dashboard",
        "/photographer/bookings",
        "/photographer/notifications",
        "/photographer/profile-view",
        "/photographer/settings",
    ):
        assert client.get(forbidden).status_code == 403


def test_photographer_sidebar_dropdown_pages_and_rbac(client, app):
    seed_all(app, include_sample_data=True)
    login_resp = _login(client, "ananya.rao@example.com", "DemoPass123!")

    # Photographer profile picture in dropdown + Photographer sidebar only
    assert b"/static/images/photographer-1.jpg" in login_resp.data
    assert b"Photographer Menu" in login_resp.data
    assert b"Customer Menu" not in login_resp.data

    for ok_path, expected in (
        ("/photographer/bookings", b"Booking Requests &amp; Sessions"),
        ("/photographer/notifications", b"Notifications"),
        ("/photographer/profile-view", b"My Photographer Profile"),
        ("/photographer/settings", b"Studio Timezone"),
    ):
        r = client.get(ok_path)
        assert r.status_code == 200
        assert expected in r.data

    # Photographer must be blocked (403) from Customer routes
    for forbidden in (
        "/customer/dashboard",
        "/customer/bookings",
        "/customer/favorites",
        "/customer/notifications",
        "/customer/profile",
        "/customer/settings",
    ):
        assert client.get(forbidden).status_code == 403


def test_all_showcase_category_images_exist_locally():
    from app.models.domain import SHOWCASE_CATEGORIES

    for cat in SHOWCASE_CATEGORIES:
        rel = cat["image"].lstrip("/")
        path = Path(rel.replace("static/", "app/static/", 1))
        assert path.is_file(), f"Missing image file: {path}"
        assert path.stat().st_size > 10000
