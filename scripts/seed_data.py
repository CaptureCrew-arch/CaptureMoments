"""CLI script to seed Admin (from env vars) and sample local demonstration data."""

import os
import sys
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

from dotenv import load_dotenv
from werkzeug.security import generate_password_hash

# Ensure project root is importable when run directly
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app import create_app
from app.models.domain import AvailabilitySlot, PhotographerRecord, UserRecord


def seed_all(app, include_sample_data: bool = True) -> None:
    repos = app.extensions["repos"]
    auth_service = app.extensions["services"]["auth"]

    admin_email = os.environ.get("ADMIN_EMAIL", "").strip()
    admin_password = os.environ.get("ADMIN_PASSWORD", "").strip()
    if admin_email and admin_password:
        auth_service.seed_admin(admin_email, admin_password)
        print("Admin account ensured from ADMIN_EMAIL / ADMIN_PASSWORD.")
    else:
        print("Skipping admin seed: ADMIN_EMAIL or ADMIN_PASSWORD not set.")

    if not include_sample_data:
        return

    sample_photographers = [
        {
            "user_id": "11111111-1111-4111-8111-111111111101",
            "email": "ananya.rao@example.com",
            "name": "Ananya Rao",
            "primary_category": "Wedding",
            "categories": ["Wedding", "Portrait"],
            "location": "Mumbai",
            "experience_years": 7,
            "price_per_hour": Decimal("4500.00"),
            "bio": "Editorial wedding and candid storyteller capturing timeless celebrations across coastal and heritage venues.",
            "profile_image": "/static/images/photographer-1.jpg",
            "portfolio_images": [
                "/static/images/portfolio-wedding-1.jpg",
                "/static/images/portfolio-portrait-1.jpg",
            ],
            "sample_rating": Decimal("4.9"),
            "sample_review_count": 38,
            "approval_status": "approved",
        },
        {
            "user_id": "11111111-1111-4111-8111-111111111102",
            "email": "kabir.sen@example.com",
            "name": "Kabir Sen",
            "primary_category": "Portrait",
            "categories": ["Portrait", "Fashion"],
            "location": "Bengaluru",
            "experience_years": 5,
            "price_per_hour": Decimal("3000.00"),
            "bio": "Natural-light portrait and studio fashion photographer focused on authentic expressions and clean composition.",
            "profile_image": "/static/images/photographer-2.jpg",
            "portfolio_images": [
                "/static/images/portfolio-portrait-1.jpg",
                "/static/images/portfolio-fashion-1.jpg",
            ],
            "sample_rating": Decimal("4.8"),
            "sample_review_count": 24,
            "approval_status": "approved",
        },
        {
            "user_id": "11111111-1111-4111-8111-111111111103",
            "email": "meera.iyer@example.com",
            "name": "Meera Iyer",
            "primary_category": "Event",
            "categories": ["Event", "Corporate"],
            "location": "Delhi",
            "experience_years": 6,
            "price_per_hour": Decimal("3500.00"),
            "bio": "Documentary-style event and corporate summit photographer delivering fast turnaround galleries.",
            "profile_image": "/static/images/photographer-3.jpg",
            "portfolio_images": [
                "/static/images/portfolio-event-1.jpg",
                "/static/images/portfolio-corporate-1.jpg",
            ],
            "sample_rating": Decimal("4.7"),
            "sample_review_count": 19,
            "approval_status": "approved",
        },
        {
            "user_id": "11111111-1111-4111-8111-111111111104",
            "email": "rohan.kapoor@example.com",
            "name": "Rohan Kapoor",
            "primary_category": "Product",
            "categories": ["Product", "Corporate"],
            "location": "Pune",
            "experience_years": 4,
            "price_per_hour": Decimal("2800.00"),
            "bio": "Commercial tabletop, luxury craft, and e-commerce product photographer with studio lighting setups.",
            "profile_image": "/static/images/photographer-4.jpg",
            "portfolio_images": [
                "/static/images/portfolio-product-1.jpg",
            ],
            "sample_rating": Decimal("4.8"),
            "sample_review_count": 15,
            "approval_status": "approved",
        },
    ]

    for item in sample_photographers:
        if not repos.users.get_by_email(item["email"]):
            repos.users.create_user(
                UserRecord(
                    user_id=item["user_id"],
                    email=item["email"],
                    password_hash=generate_password_hash("DemoPass123!"),
                    name=item["name"],
                    role="photographer",
                    is_active=True,
                )
            )
            repos.photographers.create_or_update(
                PhotographerRecord(
                    photographer_id=item["user_id"],
                    name=item["name"],
                    primary_category=item["primary_category"],
                    categories=item["categories"],
                    location=item["location"],
                    bio=item["bio"],
                    experience_years=item["experience_years"],
                    price_per_hour=item["price_per_hour"],
                    timezone="Asia/Kolkata",
                    profile_image=item["profile_image"],
                    portfolio_images=item["portfolio_images"],
                    approval_status=item["approval_status"],
                    sample_rating=item["sample_rating"],
                    sample_review_count=item["sample_review_count"],
                )
            )
            # Seed 5 upcoming dates with 3 slots each
            for offset in range(1, 6):
                slot_date = (date.today() + timedelta(days=offset)).isoformat()
                for slot in ("10:00-12:00", "13:00-15:00", "17:00-19:00"):
                    repos.availability.set_slot(
                        AvailabilitySlot(
                            photographer_id=item["user_id"],
                            date=slot_date,
                            time_slot=slot,
                            timezone="Asia/Kolkata",
                            is_available=True,
                        )
                    )

    demo_customer_email = "customer@example.com"
    if not repos.users.get_by_email(demo_customer_email):
        repos.users.create_user(
            UserRecord(
                user_id="22222222-2222-4222-8222-222222222201",
                email=demo_customer_email,
                password_hash=generate_password_hash("CustomerPass123!"),
                name="Priya Sharma",
                role="customer",
                is_active=True,
            )
        )
    print("Sample photographers, availability slots, and demo customer seeded.")


if __name__ == "__main__":
    load_dotenv()
    flask_app = create_app()
    seed_all(flask_app, include_sample_data=(flask_app.config["APP_ENV"] == "local"))
