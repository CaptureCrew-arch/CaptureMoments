from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal
from typing import Optional

from flask_login import UserMixin

ROLES = ("customer", "photographer", "admin")
PUBLIC_REGISTRATION_ROLES = ("customer", "photographer")

APPROVAL_STATUSES = ("pending", "approved", "rejected", "deactivated")

BOOKING_STATUSES = ("Pending", "Confirmed", "Rejected", "Cancelled", "Completed")

ALLOWED_CATEGORIES = (
    "Birthday",
    "Wedding",
    "Pre-Wedding",
    "Maternity",
    "Graduation",
    "Event",
    "Portrait",
    "Family",
    "Product",
    "Fashion",
    "Travel",
    "Maternity & Newborn",
    "Corporate",
)

SHOWCASE_CATEGORIES = (
    {
        "slug": "Birthday",
        "title": "Birthday Photography",
        "description": "Joyful candid moments, cake-cutting celebrations, and milestone parties.",
        "image": "/static/images/cat-birthday.jpg",
    },
    {
        "slug": "Wedding",
        "title": "Wedding Photography",
        "description": "Timeless ceremonies, bridal portraits, and full-day wedding storytelling.",
        "image": "/static/images/portfolio-wedding-1.jpg",
    },
    {
        "slug": "Pre-Wedding",
        "title": "Pre-Wedding Photography",
        "description": "Romantic couple sessions at scenic outdoor, heritage, or studio locations.",
        "image": "/static/images/cat-prewedding.jpg",
    },
    {
        "slug": "Maternity",
        "title": "Maternity Photography",
        "description": "Warm, gentle portraits celebrating parenthood and expecting families.",
        "image": "/static/images/cat-maternity.jpg",
    },
    {
        "slug": "Graduation",
        "title": "Graduation Photography",
        "description": "Campus portraits, convocation memories, and proud academic milestones.",
        "image": "/static/images/cat-graduation.jpg",
    },
    {
        "slug": "Event",
        "title": "Event Photography",
        "description": "Conferences, concerts, cultural gatherings, and live stage coverage.",
        "image": "/static/images/portfolio-event-1.jpg",
    },
    {
        "slug": "Portrait",
        "title": "Portrait Photography",
        "description": "Natural-light and studio portraits tailored to your personality.",
        "image": "/static/images/portfolio-portrait-1.jpg",
    },
    {
        "slug": "Family",
        "title": "Family Photography",
        "description": "Relaxed multi-generational family sessions you will treasure for years.",
        "image": "/static/images/cat-family.jpg",
    },
)

ALLOWED_TIME_SLOTS = (
    "08:00-10:00",
    "10:00-12:00",
    "13:00-15:00",
    "15:00-17:00",
    "17:00-19:00",
)


def utc_now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format."""
    return datetime.now(timezone.utc).isoformat()


@dataclass
class UserRecord:
    user_id: str
    email: str
    password_hash: str
    name: str
    role: str
    is_active: bool = True
    created_at: str = field(default_factory=utc_now_iso)


@dataclass
class PhotographerRecord:
    photographer_id: str
    name: str
    primary_category: str
    categories: list[str]
    location: str
    bio: str
    experience_years: int
    price_per_hour: Decimal
    timezone: str = "Asia/Kolkata"
    profile_image: str = "/static/images/photographer-1.jpg"
    portfolio_images: list[str] = field(default_factory=list)
    approval_status: str = "pending"
    sample_rating: Decimal = Decimal("4.8")
    sample_review_count: int = 12
    created_at: str = field(default_factory=utc_now_iso)

    @property
    def location_normalized(self) -> str:
        return self.location.strip().lower()


@dataclass
class AvailabilitySlot:
    photographer_id: str
    date: str  # YYYY-MM-DD in photographer local timezone
    time_slot: str
    timezone: str
    is_available: bool = True
    updated_at: str = field(default_factory=utc_now_iso)

    @property
    def slot_key(self) -> str:
        return f"{self.date}#{self.time_slot}"


@dataclass
class BookingRecord:
    booking_id: str
    customer_id: str
    photographer_id: str
    category: str
    session_date: str  # YYYY-MM-DD in photographer local timezone
    time_slot: str
    photographer_timezone: str
    event_location: str
    requirements: str
    price: Decimal
    status: str = "Pending"
    created_at: str = field(default_factory=utc_now_iso)
    updated_at: str = field(default_factory=utc_now_iso)
    customer_name: str = ""
    photographer_name: str = ""


class FlaskUser(UserMixin):
    """Flask-Login wrapper around UserRecord."""

    def __init__(self, record: UserRecord):
        self.record = record
        self.id = record.user_id
        self.user_id = record.user_id
        self.email = record.email
        self.name = record.name
        self.role = record.role
        self._is_active = record.is_active

    def get_id(self) -> str:
        return self.user_id

    @property
    def is_active(self) -> bool:
        return self._is_active
