from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Optional
from zoneinfo import ZoneInfo

from app.models.domain import (
    ALLOWED_CATEGORIES,
    ALLOWED_TIME_SLOTS,
    AvailabilitySlot,
    PhotographerRecord,
    utc_now_iso,
)
from app.repositories.base import (
    AvailabilityRepository,
    BookingRepository,
    NotFoundError,
    PhotographerRepository,
    UserRepository,
    ValidationError,
)


def photographer_local_today(tz_name: str) -> str:
    """Return today's YYYY-MM-DD in the photographer's local timezone."""
    try:
        tz = ZoneInfo(tz_name or "Asia/Kolkata")
    except Exception:
        tz = timezone.utc
    return datetime.now(tz).date().isoformat()


class PhotographerService:
    """Business logic for photographer discovery, profiles, and availability."""

    def __init__(
        self,
        photographers: PhotographerRepository,
        availability: AvailabilityRepository,
        bookings: BookingRepository,
        users: Optional[UserRepository] = None,
    ):
        self.photographers = photographers
        self.availability = availability
        self.bookings = bookings
        self.users = users

    def get_open_slots(
        self, photographer: PhotographerRecord, target_date: Optional[str] = None
    ) -> list[AvailabilitySlot]:
        today_local = photographer_local_today(photographer.timezone)
        slots = self.availability.list_slots(photographer.photographer_id, date=target_date)
        open_slots: list[AvailabilitySlot] = []
        for slot in slots:
            if not slot.is_available:
                continue
            if slot.date < today_local:
                continue
            if self.bookings.is_slot_locked(
                photographer.photographer_id, slot.date, slot.time_slot
            ):
                continue
            open_slots.append(slot)
        return open_slots

    def list_public_photographers(
        self,
        category: str = "",
        location: str = "",
        min_price: str = "",
        max_price: str = "",
        available_date: str = "",
    ) -> list[dict]:
        clean_category = category.strip()
        if clean_category.lower().endswith(" photography"):
            clean_category = clean_category[: -len(" photography")].strip()
        clean_location = location.strip()
        clean_date = available_date.strip()

        min_dec: Optional[Decimal] = None
        max_dec: Optional[Decimal] = None
        if min_price.strip():
            try:
                min_dec = Decimal(min_price.strip())
            except InvalidOperation:
                raise ValidationError("Minimum price must be a valid number.")
        if max_price.strip():
            try:
                max_dec = Decimal(max_price.strip())
            except InvalidOperation:
                raise ValidationError("Maximum price must be a valid number.")
        if min_dec is not None and max_dec is not None and min_dec > max_dec:
            raise ValidationError("Minimum price cannot exceed maximum price.")
        if clean_date:
            try:
                datetime.strptime(clean_date, "%Y-%m-%d")
            except ValueError:
                raise ValidationError("Availability filter date must be YYYY-MM-DD.")

        # Fetch approved photographers; match category cleanly (including Maternity <-> Maternity & Newborn)
        candidates = self.photographers.list_photographers(
            approval_status="approved",
            category=None,
            location=clean_location or None,
        )
        if clean_category:
            cat_lower = clean_category.lower()
            aliases = {cat_lower}
            if cat_lower in ("maternity", "maternity & newborn"):
                aliases.update({"maternity", "maternity & newborn"})
            candidates = [
                p
                for p in candidates
                if p.primary_category.lower() in aliases
                or any(c.lower() in aliases for c in p.categories)
            ]

        results: list[dict] = []
        for p in candidates:
            if min_dec is not None and p.price_per_hour < min_dec:
                continue
            if max_dec is not None and p.price_per_hour > max_dec:
                continue
            open_slots = self.get_open_slots(p, target_date=clean_date or None)
            if clean_date and not open_slots:
                continue
            results.append({"photographer": p, "open_slots_count": len(open_slots)})
        return results

    def get_public_profile(self, photographer_id: str) -> tuple[PhotographerRecord, list[AvailabilitySlot]]:
        photographer = self.photographers.get_by_id(photographer_id)
        if not photographer or photographer.approval_status != "approved":
            raise NotFoundError("Photographer profile not found or not currently active.")
        open_slots = self.get_open_slots(photographer)
        return photographer, open_slots

    @staticmethod
    def build_sample_packages(photographer: PhotographerRecord) -> list[dict]:
        """Build transparent sample package estimates strictly from the photographer's stored hourly rate."""
        rate = photographer.price_per_hour
        return [
            {
                "name": "Essential Session (Sample)",
                "category": photographer.primary_category,
                "duration": "1 Hour",
                "price": rate,
                "description": f"Base {photographer.primary_category} coverage using the photographer's verified hourly rate.",
            },
            {
                "name": "Standard Celebration (Sample)",
                "category": photographer.primary_category,
                "duration": "3 Hours",
                "price": rate * Decimal("3"),
                "description": f"Extended 3-hour {photographer.primary_category} coverage (estimated at 3x hourly rate).",
            },
            {
                "name": "Full-Day Story (Sample)",
                "category": photographer.primary_category,
                "duration": "6 Hours",
                "price": rate * Decimal("6"),
                "description": f"Full-event {photographer.primary_category} coverage (estimated at 6x hourly rate).",
            },
        ]

    def get_own_profile(self, photographer_id: str) -> PhotographerRecord:
        photographer = self.photographers.get_by_id(photographer_id)
        if not photographer:
            raise NotFoundError("Photographer profile not found.")
        return photographer

    def update_own_profile(
        self,
        photographer_id: str,
        name: str,
        primary_category: str,
        categories: list[str],
        location: str,
        bio: str,
        experience_years: int,
        price_per_hour: Decimal,
        timezone_name: str,
        profile_image: str,
        portfolio_images: list[str],
    ) -> PhotographerRecord:
        existing = self.get_own_profile(photographer_id)
        clean_name = name.strip()
        if len(clean_name) < 2 or len(clean_name) > 80:
            raise ValidationError("Display name must be between 2 and 80 characters.")
        if primary_category not in ALLOWED_CATEGORIES:
            raise ValidationError("Invalid primary category.")
        clean_cats = [c for c in categories if c in ALLOWED_CATEGORIES]
        if primary_category not in clean_cats:
            clean_cats.insert(0, primary_category)
        if not location.strip():
            raise ValidationError("Location is required.")
        if len(bio.strip()) < 10:
            raise ValidationError("Bio must be at least 10 characters.")
        if price_per_hour <= Decimal("0"):
            raise ValidationError("Hourly price must be greater than zero.")
        try:
            ZoneInfo(timezone_name)
        except Exception:
            raise ValidationError("Invalid timezone identifier (e.g., Asia/Kolkata).")

        # Allow safe local static paths or http(s) URLs only
        def _valid_img(path: str) -> bool:
            p = path.strip()
            return p.startswith("/static/") or p.startswith("https://") or p.startswith("http://")

        clean_profile_img = existing.profile_image
        if profile_image.strip():
            if not _valid_img(profile_image):
                raise ValidationError("Profile image must be a /static/... path or http(s):// URL.")
            clean_profile_img = profile_image.strip()

        clean_portfolio = []
        for img in portfolio_images:
            if not img.strip():
                continue
            if not _valid_img(img):
                raise ValidationError("Portfolio images must be /static/... paths or http(s):// URLs.")
            clean_portfolio.append(img.strip())

        existing.name = clean_name
        existing.primary_category = primary_category
        existing.categories = clean_cats
        existing.location = location.strip()
        existing.bio = bio.strip()
        existing.experience_years = experience_years
        existing.price_per_hour = price_per_hour
        existing.timezone = timezone_name.strip()
        existing.profile_image = clean_profile_img
        existing.portfolio_images = clean_portfolio
        updated = self.photographers.create_or_update(existing)
        if self.users is not None:
            self.users.update_name(photographer_id, clean_name)
        return updated

    def add_availability_slot(
        self, photographer_id: str, date_str: str, time_slot: str
    ) -> AvailabilitySlot:
        photographer = self.get_own_profile(photographer_id)
        try:
            parsed = datetime.strptime(date_str.strip(), "%Y-%m-%d").date()
        except ValueError:
            raise ValidationError("Date must be in YYYY-MM-DD format.")
        today_local = photographer_local_today(photographer.timezone)
        if parsed.isoformat() < today_local:
            raise ValidationError("Cannot add availability in the past.")
        if time_slot not in ALLOWED_TIME_SLOTS:
            raise ValidationError("Invalid time slot selected.")

        slot = AvailabilitySlot(
            photographer_id=photographer_id,
            date=parsed.isoformat(),
            time_slot=time_slot,
            timezone=photographer.timezone,
            is_available=True,
            updated_at=utc_now_iso(),
        )
        return self.availability.set_slot(slot)

    def remove_availability_slot(
        self, photographer_id: str, date_str: str, time_slot: str
    ) -> None:
        if self.bookings.is_slot_locked(photographer_id, date_str, time_slot):
            raise ValidationError(
                "Cannot remove an availability slot that has an active pending or confirmed booking."
            )
        self.availability.delete_slot(photographer_id, date_str, time_slot)
