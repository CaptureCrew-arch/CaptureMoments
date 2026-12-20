from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from decimal import Decimal

import pytest

from app import create_app
from app.aws.sns import NotificationPublisher
from app.models.domain import AvailabilitySlot, BookingRecord
from app.repositories.base import (
    AuthorizationError,
    InvalidTransitionError,
    SlotConflictError,
    ValidationError,
)
from app.repositories.local_repo import create_local_repositories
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
    assert b"Signed in as" in resp.data
    return resp


def test_booking_flow_and_price_tampering_ignored(client, app):
    seed_all(app, include_sample_data=True)
    _login(client, "customer@example.com", "CustomerPass123!")

    photographer_id = "11111111-1111-4111-8111-111111111101"  # Ananya Rao, 4500.00/hr
    tomorrow = (date.today() + timedelta(days=1)).isoformat()

    new_page = client.get(f"/bookings/new/{photographer_id}")
    assert new_page.status_code == 200
    csrf_new = extract_csrf_token(new_page.data)

    review_resp = client.post(
        f"/bookings/review/{photographer_id}",
        data={
            "csrf_token": csrf_new,
            "category": "Wedding",
            "session_date": tomorrow,
            "time_slot": "10:00-12:00",
            "event_location": "Taj Lands End, Mumbai",
            "requirements": "Candid coverage",
        },
    )
    assert review_resp.status_code == 200
    assert b"4500.00" in review_resp.data

    csrf_review = extract_csrf_token(review_resp.data)
    # Tamper with price in POST body — server must ignore it and use 4500.00
    submit_resp = client.post(
        f"/bookings/submit/{photographer_id}",
        data={
            "csrf_token": csrf_review,
            "category": "Wedding",
            "session_date": tomorrow,
            "time_slot": "10:00-12:00",
            "event_location": "Taj Lands End, Mumbai",
            "requirements": "Candid coverage",
            "price": "1.00",
        },
        follow_redirects=True,
    )
    assert submit_resp.status_code == 200
    assert b"Request Submitted" in submit_resp.data
    assert b"4500.00" in submit_resp.data

    bookings = app.extensions["repos"].bookings.list_by_customer(
        "22222222-2222-4222-8222-222222222201"
    )
    assert len(bookings) == 1
    assert bookings[0].price == Decimal("4500.00")
    assert bookings[0].status == "Pending"

    # SNS local stub recorded post-commit notifications
    notifier = app.extensions["notifier"]
    assert len(notifier.sent_events) == 2


def test_booking_validation_rejects_past_date_and_invalid_slot(app):
    seed_all(app, include_sample_data=True)
    booking_service = app.extensions["services"]["bookings"]
    yesterday = (date.today() - timedelta(days=1)).isoformat()
    tomorrow = (date.today() + timedelta(days=1)).isoformat()

    with pytest.raises(ValidationError):
        booking_service.create_booking(
            customer_id="22222222-2222-4222-8222-222222222201",
            photographer_id="11111111-1111-4111-8111-111111111101",
            category="Wedding",
            session_date=yesterday,
            time_slot="10:00-12:00",
            event_location="Mumbai",
        )

    with pytest.raises(ValidationError):
        booking_service.create_booking(
            customer_id="22222222-2222-4222-8222-222222222201",
            photographer_id="11111111-1111-4111-8111-111111111101",
            category="Wedding",
            session_date=tomorrow,
            time_slot="23:00-23:59",
            event_location="Mumbai",
        )


def test_concurrent_double_booking_allows_only_one(app):
    seed_all(app, include_sample_data=True)
    auth_service = app.extensions["services"]["auth"]
    second_customer = auth_service.register_user(
        name="Second Customer",
        email="second@example.com",
        password="Password123!",
        role="customer",
    )
    booking_service = app.extensions["services"]["bookings"]
    tomorrow = (date.today() + timedelta(days=1)).isoformat()
    photographer_id = "11111111-1111-4111-8111-111111111101"

    def attempt(cid: str):
        return booking_service.create_booking(
            customer_id=cid,
            photographer_id=photographer_id,
            category="Wedding",
            session_date=tomorrow,
            time_slot="13:00-15:00",
            event_location="Bandra Fort, Mumbai",
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(attempt, "22222222-2222-4222-8222-222222222201")
        f2 = pool.submit(attempt, second_customer.user_id)

        outcomes = []
        for fut in (f1, f2):
            try:
                outcomes.append(("ok", fut.result()))
            except SlotConflictError:
                outcomes.append(("conflict", None))

    assert sorted(o[0] for o in outcomes) == ["conflict", "ok"]


def test_booking_state_machine_and_lock_release(app):
    seed_all(app, include_sample_data=True)
    booking_service = app.extensions["services"]["bookings"]
    repos = app.extensions["repos"]
    tomorrow = (date.today() + timedelta(days=1)).isoformat()
    customer_id = "22222222-2222-4222-8222-222222222201"
    photographer_id = "11111111-1111-4111-8111-111111111101"

    # 1. Create -> Pending, then Reject -> lock released so slot can be booked again
    b1, _ = booking_service.create_booking(
        customer_id=customer_id,
        photographer_id=photographer_id,
        category="Wedding",
        session_date=tomorrow,
        time_slot="17:00-19:00",
        event_location="Colaba",
    )
    b1_rej, _ = booking_service.transition_booking(
        b1.booking_id, "Rejected", photographer_id, "photographer"
    )
    assert b1_rej.status == "Rejected"
    assert not repos.bookings.is_slot_locked(photographer_id, tomorrow, "17:00-19:00")

    # Cannot transition Rejected -> Confirmed
    with pytest.raises(InvalidTransitionError):
        booking_service.transition_booking(
            b1.booking_id, "Confirmed", photographer_id, "photographer"
        )

    # 2. Rebook released slot, Confirm, then Customer Cancels before session -> lock released
    b2, _ = booking_service.create_booking(
        customer_id=customer_id,
        photographer_id=photographer_id,
        category="Wedding",
        session_date=tomorrow,
        time_slot="17:00-19:00",
        event_location="Colaba",
    )
    b2_conf, _ = booking_service.transition_booking(
        b2.booking_id, "Confirmed", photographer_id, "photographer"
    )
    assert b2_conf.status == "Confirmed"

    # Cannot mark Completed before session date passes
    with pytest.raises(InvalidTransitionError):
        booking_service.transition_booking(
            b2.booking_id, "Completed", photographer_id, "photographer"
        )

    b2_canc, _ = booking_service.transition_booking(
        b2.booking_id, "Cancelled", customer_id, "customer"
    )
    assert b2_canc.status == "Cancelled"
    assert not repos.bookings.is_slot_locked(photographer_id, tomorrow, "17:00-19:00")

    # 3. Past-date Confirmed booking can be marked Completed
    past_date = (date.today() - timedelta(days=2)).isoformat()
    past_booking = BookingRecord(
        booking_id="past-booking-1",
        customer_id=customer_id,
        photographer_id=photographer_id,
        category="Wedding",
        session_date=past_date,
        time_slot="10:00-12:00",
        photographer_timezone="Asia/Kolkata",
        event_location="Worli",
        requirements="",
        price=Decimal("4500.00"),
        status="Confirmed",
    )
    repos.bookings.create_booking_with_lock(past_booking)
    completed, _ = booking_service.transition_booking(
        "past-booking-1", "Completed", photographer_id, "photographer"
    )
    assert completed.status == "Completed"


def test_ownership_and_role_permissions_on_bookings_and_dashboards(client, app):
    seed_all(app, include_sample_data=True)
    auth_service = app.extensions["services"]["auth"]
    other_customer = auth_service.register_user(
        name="Other Customer",
        email="other@example.com",
        password="Password123!",
        role="customer",
    )
    booking_service = app.extensions["services"]["bookings"]
    tomorrow = (date.today() + timedelta(days=1)).isoformat()
    booking, _ = booking_service.create_booking(
        customer_id="22222222-2222-4222-8222-222222222201",
        photographer_id="11111111-1111-4111-8111-111111111101",
        category="Wedding",
        session_date=tomorrow,
        time_slot="10:00-12:00",
        event_location="Mumbai",
    )

    # Log in as second customer: cannot view confirmation or cancel first customer's booking
    _login(client, "other@example.com", "Password123!")
    assert client.get(f"/bookings/{booking.booking_id}/confirmation").status_code == 403
    assert client.get("/photographer/dashboard").status_code == 403
    assert client.get("/admin/dashboard").status_code == 403

    dash_html = client.get("/customer/dashboard").data
    csrf = extract_csrf_token(dash_html)
    cancel_resp = client.post(
        f"/bookings/{booking.booking_id}/status",
        data={"csrf_token": csrf, "target_status": "Cancelled"},
    )
    assert cancel_resp.status_code == 403


def test_admin_approves_photographer_and_toggles_visibility(client, app):
    seed_all(app, include_sample_data=True)
    auth_service = app.extensions["services"]["auth"]
    auth_service.seed_admin("admin@example.com", "AdminSecret123!")
    new_p = auth_service.register_user(
        name="Divya Menon",
        email="divya@example.com",
        password="PhotoPass123!",
        role="photographer",
        location="Kochi",
        primary_category="Travel",
        price_per_hour=Decimal("2600.00"),
    )

    assert b"Divya Menon" not in client.get("/photographers/").data

    _login(client, "admin@example.com", "AdminSecret123!")
    admin_page = client.get("/admin/dashboard")
    assert admin_page.status_code == 200
    csrf = extract_csrf_token(admin_page.data)

    approve_resp = client.post(
        f"/admin/photographers/{new_p.user_id}/status",
        data={"csrf_token": csrf, "approval_status": "approved"},
        follow_redirects=True,
    )
    assert approve_resp.status_code == 200
    assert b"Divya Menon" in client.get("/photographers/").data


def test_sns_failure_keeps_booking_valid_and_shows_gentle_warning():
    class FailingNotifier(NotificationPublisher):
        def notify_booking_event(
            self, event_type, recipient_id, recipient_role, booking_id, summary_message
        ):
            raise RuntimeError("Simulated SNS outage")

    repos = create_local_repositories()
    flask_app = create_app(
        app_env="testing",
        repos_override=repos,
        notifier_override=FailingNotifier(),
    )
    flask_app.config["RATELIMIT_ENABLED"] = False
    seed_all(flask_app, include_sample_data=True)

    client = flask_app.test_client()
    _login(client, "customer@example.com", "CustomerPass123!")

    photographer_id = "11111111-1111-4111-8111-111111111101"
    tomorrow = (date.today() + timedelta(days=1)).isoformat()
    new_page = client.get(f"/bookings/new/{photographer_id}")
    csrf = extract_csrf_token(new_page.data)

    submit_resp = client.post(
        f"/bookings/submit/{photographer_id}",
        data={
            "csrf_token": csrf,
            "category": "Wedding",
            "session_date": tomorrow,
            "time_slot": "10:00-12:00",
            "event_location": "Juhu Beach, Mumbai",
            "requirements": "Sunset shoot",
        },
        follow_redirects=True,
    )
    assert submit_resp.status_code == 200
    assert b"Request Submitted" in submit_resp.data
    assert b"notification could not be sent" in submit_resp.data

    saved = repos.bookings.list_by_customer("22222222-2222-4222-8222-222222222201")
    assert len(saved) == 1
    assert saved[0].status == "Pending"


def test_photographer_dashboard_profile_and_availability_management(client, app):
    seed_all(app, include_sample_data=True)
    _login(client, "ananya.rao@example.com", "DemoPass123!")

    dash = client.get("/photographer/dashboard")
    assert dash.status_code == 200
    csrf = extract_csrf_token(dash.data)

    # Update profile
    upd = client.post(
        "/photographer/profile",
        data={
            "csrf_token": csrf,
            "name": "Ananya Rao Studio",
            "primary_category": "Wedding",
            "extra_categories": "Wedding, Portrait, Travel",
            "location": "Goa",
            "timezone": "Asia/Kolkata",
            "experience_years": 8,
            "price_per_hour": "5000.00",
            "profile_image": "/static/images/photographer-1.jpg",
            "portfolio_images": "/static/images/portfolio-wedding-1.jpg",
            "bio": "Destination wedding storyteller based in Goa and Mumbai.",
        },
        follow_redirects=True,
    )
    assert upd.status_code == 200
    assert b"Studio profile updated successfully" in upd.data
    profile = app.extensions["repos"].photographers.get_by_id(
        "11111111-1111-4111-8111-111111111101"
    )
    assert profile.location == "Goa"
    assert profile.price_per_hour == Decimal("5000.00")

    # Add & delete availability slot
    future_day = (date.today() + timedelta(days=12)).isoformat()
    add_resp = client.post(
        "/photographer/availability/add",
        data={"csrf_token": csrf, "date": future_day, "time_slot": "08:00-10:00"},
        follow_redirects=True,
    )
    assert add_resp.status_code == 200
    assert b"Availability slot added" in add_resp.data

    del_resp = client.post(
        "/photographer/availability/delete",
        data={"csrf_token": csrf, "date": future_day, "time_slot": "08:00-10:00"},
        follow_redirects=True,
    )
    assert del_resp.status_code == 200
    assert b"Availability slot removed" in del_resp.data


def test_admin_can_toggle_customer_active_status(client, app):
    seed_all(app, include_sample_data=True)
    app.extensions["services"]["auth"].seed_admin("admin@example.com", "AdminSecret123!")
    _login(client, "admin@example.com", "AdminSecret123!")

    dash = client.get("/admin/dashboard")
    assert dash.status_code == 200
    csrf = extract_csrf_token(dash.data)

    cust_id = "22222222-2222-4222-8222-222222222201"
    resp = client.post(
        f"/admin/customers/{cust_id}/toggle",
        data={"csrf_token": csrf},
        follow_redirects=True,
    )
    assert resp.status_code == 200
    assert b"deactivated" in resp.data
    assert app.extensions["repos"].users.get_by_id(cust_id).is_active is False


def test_review_edit_details_preserves_inputs(client, app):
    seed_all(app, include_sample_data=True)
    _login(client, "customer@example.com", "CustomerPass123!")

    pid = "11111111-1111-4111-8111-111111111101"
    tomorrow = (date.today() + timedelta(days=1)).isoformat()
    new_page = client.get(f"/bookings/new/{pid}")
    rev_resp = client.post(
        f"/bookings/review/{pid}",
        data={
            "csrf_token": extract_csrf_token(new_page.data),
            "category": "Portrait",
            "session_date": tomorrow,
            "time_slot": "13:00-15:00",
            "event_location": "Marine Drive, Mumbai",
            "requirements": "Golden hour shots",
        },
    )
    assert rev_resp.status_code == 200
    assert b"Marine+Drive" in rev_resp.data or b"Marine%20Drive" in rev_resp.data

    edit_page = client.get(
        f"/bookings/new/{pid}?category=Portrait&date={tomorrow}&time_slot=13:00-15:00&event_location=Marine+Drive,+Mumbai&requirements=Golden+hour+shots"
    )
    assert edit_page.status_code == 200
    assert b"Marine Drive, Mumbai" in edit_page.data
    assert b"Golden hour shots" in edit_page.data


def test_bookings_persist_across_restarts_and_appear_in_dashboards(tmp_path, monkeypatch):
    data_file = tmp_path / "local_data.json"
    monkeypatch.setenv("APP_ENV", "local")
    monkeypatch.setenv("LOCAL_DATA_FILE", str(data_file))

    app1 = create_app(app_env="local")
    app1.config["RATELIMIT_ENABLED"] = False
    seed_all(app1, include_sample_data=True)

    c1 = app1.test_client()
    _login(c1, "customer@example.com", "CustomerPass123!")
    pid = "11111111-1111-4111-8111-111111111101"
    tomorrow = (date.today() + timedelta(days=1)).isoformat()
    new_page = c1.get(f"/bookings/new/{pid}")
    sub = c1.post(
        f"/bookings/submit/{pid}",
        data={
            "csrf_token": extract_csrf_token(new_page.data),
            "category": "Wedding",
            "session_date": tomorrow,
            "time_slot": "10:00-12:00",
            "event_location": "Colaba, Mumbai",
            "requirements": "Persist test",
        },
        follow_redirects=True,
    )
    assert sub.status_code == 200
    assert b"Request Submitted" in sub.data

    # Simulate restart in app2
    app2 = create_app(app_env="local")
    app2.config["RATELIMIT_ENABLED"] = False

    c_cust = app2.test_client()
    _login(c_cust, "customer@example.com", "CustomerPass123!")
    cust_dash = c_cust.get("/customer/dashboard")
    assert cust_dash.status_code == 200
    assert b"Ananya Rao" in cust_dash.data
    assert b"Colaba, Mumbai" in cust_dash.data

    c_photo = app2.test_client()
    _login(c_photo, "ananya.rao@example.com", "DemoPass123!")
    photo_dash = c_photo.get("/photographer/dashboard")
    assert photo_dash.status_code == 200
    assert b"Priya Sharma" in photo_dash.data
    assert b"Colaba, Mumbai" in photo_dash.data

