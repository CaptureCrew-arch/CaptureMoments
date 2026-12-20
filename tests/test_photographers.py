from datetime import date, timedelta
from decimal import Decimal

from app.models.domain import AvailabilitySlot, BookingRecord
from scripts.seed_data import seed_all


def test_home_page_sections_and_sample_labels(client, app):
    seed_all(app, include_sample_data=True)
    resp = client.get("/")
    assert resp.status_code == 200
    assert b"Capture Your Moments, Preserve Your Memories." in resp.data
    assert b"Explore Photographers" in resp.data
    assert b"Developed by Capture C Crew" in resp.data
    assert b"How CaptureMoments Works" in resp.data
    assert b"Sample" in resp.data
    assert b"Ananya Rao" in resp.data


def test_public_listing_hides_pending_and_deactivated_photographers(client, app):
    seed_all(app, include_sample_data=True)
    auth_service = app.extensions["services"]["auth"]
    pending_user = auth_service.register_user(
        name="Pending Studio",
        email="pending@example.com",
        password="Password123!",
        role="photographer",
        location="Chennai",
        primary_category="Travel",
        price_per_hour=Decimal("2200.00"),
    )

    resp = client.get("/photographers/")
    assert resp.status_code == 200
    assert b"Ananya Rao" in resp.data
    assert b"Pending Studio" not in resp.data

    # Pending photographer detail is 404 publicly
    detail_resp = client.get(f"/photographers/{pending_user.user_id}")
    assert detail_resp.status_code == 404


def test_photographer_filters_category_location_price_and_date(client, app):
    seed_all(app, include_sample_data=True)

    # Category filter
    r_cat = client.get("/photographers/?category=Wedding")
    assert r_cat.status_code == 200
    assert b"Ananya Rao" in r_cat.data
    assert b"Rohan Kapoor" not in r_cat.data

    # Location filter
    r_loc = client.get("/photographers/?location=Bengaluru")
    assert r_loc.status_code == 200
    assert b"Kabir Sen" in r_loc.data
    assert b"Ananya Rao" not in r_loc.data

    # Price range filter
    r_price = client.get("/photographers/?min_price=4000&max_price=5000")
    assert r_price.status_code == 200
    assert b"Ananya Rao" in r_price.data
    assert b"Kabir Sen" not in r_price.data

    # Availability by date filter
    tomorrow = (date.today() + timedelta(days=1)).isoformat()
    far_future = (date.today() + timedelta(days=90)).isoformat()
    r_date_ok = client.get(f"/photographers/?date={tomorrow}")
    assert r_date_ok.status_code == 200
    assert b"Ananya Rao" in r_date_ok.data

    r_date_none = client.get(f"/photographers/?date={far_future}")
    assert r_date_none.status_code == 200
    assert b"No matching photographers found" in r_date_none.data


def test_profile_excludes_locked_slots(client, app):
    seed_all(app, include_sample_data=True)
    repos = app.extensions["repos"]
    tomorrow = (date.today() + timedelta(days=1)).isoformat()
    photographer_id = "11111111-1111-4111-8111-111111111101"

    # Lock 10:00-12:00 on tomorrow
    repos.bookings.create_booking_with_lock(
        BookingRecord(
            booking_id="b-lock-1",
            customer_id="22222222-2222-4222-8222-222222222201",
            photographer_id=photographer_id,
            category="Wedding",
            session_date=tomorrow,
            time_slot="10:00-12:00",
            photographer_timezone="Asia/Kolkata",
            event_location="Mumbai",
            requirements="Test lock",
            price=Decimal("4500.00"),
            status="Pending",
        )
    )

    resp = client.get(f"/photographers/{photographer_id}")
    assert resp.status_code == 200
    assert b"Ananya Rao" in resp.data
    assert b"13:00-15:00" in resp.data
    # Since 10:00-12:00 is locked for tomorrow, verify the open slot list excludes it for tomorrow
    service = app.extensions["services"]["photographers"]
    _, open_slots = service.get_public_profile(photographer_id)
    assert all(
        not (s.date == tomorrow and s.time_slot == "10:00-12:00") for s in open_slots
    )
