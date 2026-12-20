import uuid
from datetime import datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

from app.aws.cloudwatch import StructuredEventLogger
from app.aws.sns import NotificationPublisher, NotificationResult
from app.models.domain import (
    ALLOWED_CATEGORIES,
    ALLOWED_TIME_SLOTS,
    BookingRecord,
    utc_now_iso,
)
from app.repositories.base import (
    AuthorizationError,
    AvailabilityRepository,
    BookingRepository,
    InvalidTransitionError,
    NotFoundError,
    PhotographerRepository,
    SlotConflictError,
    UserRepository,
    ValidationError,
)
from app.services.photographer_service import photographer_local_today


def _now_in_photographer_tz(tz_name: str) -> datetime:
    try:
        tz = ZoneInfo(tz_name or "Asia/Kolkata")
    except Exception:
        from datetime import timezone

        tz = timezone.utc
    return datetime.now(tz)


class BookingService:
    """Handles booking creation, slot locks, state transitions, and post-commit SNS alerts."""

    def __init__(
        self,
        bookings: BookingRepository,
        photographers: PhotographerRepository,
        availability: AvailabilityRepository,
        users: UserRepository,
        notifier: NotificationPublisher,
        logger: StructuredEventLogger,
    ):
        self.bookings = bookings
        self.photographers = photographers
        self.availability = availability
        self.users = users
        self.notifier = notifier
        self.logger = logger

    def _safe_notify(
        self,
        event_type: str,
        recipient_id: str,
        recipient_role: str,
        booking_id: str,
        summary_message: str,
    ) -> NotificationResult:
        try:
            res = self.notifier.notify_booking_event(
                event_type=event_type,
                recipient_id=recipient_id,
                recipient_role=recipient_role,
                booking_id=booking_id,
                summary_message=summary_message,
            )
            if not res.delivered:
                self.logger.log_event(
                    "sns_publish_failed",
                    level="WARNING",
                    booking_id=booking_id,
                    recipient_id=recipient_id,
                    event_type=event_type,
                )
            return res
        except Exception as exc:
            self.logger.log_event(
                "sns_publish_failed",
                level="ERROR",
                booking_id=booking_id,
                recipient_id=recipient_id,
                event_type=event_type,
                error_type=type(exc).__name__,
            )
            return NotificationResult(
                delivered=False,
                warning_message="Your booking was saved, but the email notification could not be sent right now.",
            )

    def create_booking(
        self,
        customer_id: str,
        photographer_id: str,
        category: str,
        session_date: str,
        time_slot: str,
        event_location: str,
        requirements: str = "",
    ) -> tuple[BookingRecord, list[str]]:
        if customer_id == photographer_id:
            raise ValidationError("You cannot book your own photographer profile.")

        customer = self.users.get_by_id(customer_id)
        if not customer or customer.role != "customer" or not customer.is_active:
            raise AuthorizationError("Only active customer accounts can create bookings.")

        photographer = self.photographers.get_by_id(photographer_id)
        if not photographer or photographer.approval_status != "approved":
            raise NotFoundError("Selected photographer is unavailable for booking.")

        clean_cat = category.strip()
        if clean_cat not in ALLOWED_CATEGORIES:
            raise ValidationError("Invalid photography category.")

        clean_date = session_date.strip()
        try:
            datetime.strptime(clean_date, "%Y-%m-%d")
        except ValueError:
            raise ValidationError("Session date must be in YYYY-MM-DD format.")

        today_local = photographer_local_today(photographer.timezone)
        if clean_date < today_local:
            raise ValidationError("Session date cannot be in the past.")

        clean_slot = time_slot.strip()
        if clean_slot not in ALLOWED_TIME_SLOTS:
            raise ValidationError("Invalid time slot selected.")

        slot = self.availability.get_slot(photographer_id, clean_date, clean_slot)
        if not slot or not slot.is_available:
            raise ValidationError(
                "The selected date and time slot is not offered by this photographer."
            )

        clean_loc = event_location.strip()
        if len(clean_loc) < 2 or len(clean_loc) > 160:
            raise ValidationError("Event location must be between 2 and 160 characters.")

        clean_req = requirements.strip()
        if len(clean_req) > 1000:
            raise ValidationError("Requirements must be 1000 characters or fewer.")

        # Security: price MUST always come from the server-side photographer record.
        server_price: Decimal = photographer.price_per_hour

        now_iso = utc_now_iso()
        booking = BookingRecord(
            booking_id=str(uuid.uuid4()),
            customer_id=customer_id,
            photographer_id=photographer_id,
            category=clean_cat,
            session_date=clean_date,
            time_slot=clean_slot,
            photographer_timezone=photographer.timezone,
            event_location=clean_loc,
            requirements=clean_req,
            price=server_price,
            status="Pending",
            created_at=now_iso,
            updated_at=now_iso,
            customer_name=customer.name,
            photographer_name=photographer.name,
        )

        try:
            created = self.bookings.create_booking_with_lock(booking)
        except SlotConflictError:
            self.logger.log_event(
                "booking_conflict",
                level="WARNING",
                photographer_id=photographer_id,
                customer_id=customer_id,
                session_date=clean_date,
                time_slot=clean_slot,
            )
            raise

        self.logger.log_event(
            "booking_created",
            booking_id=created.booking_id,
            customer_id=customer_id,
            photographer_id=photographer_id,
            session_date=clean_date,
            time_slot=clean_slot,
        )

        # Send SNS notifications ONLY after the atomic booking transaction succeeds.
        warnings: list[str] = []
        res_p = self._safe_notify(
            event_type="booking_requested",
            recipient_id=photographer_id,
            recipient_role="photographer",
            booking_id=created.booking_id,
            summary_message=(
                f"New {created.category} booking request on {created.session_date} "
                f"({created.time_slot} {created.photographer_timezone})."
            ),
        )
        if not res_p.delivered and res_p.warning_message:
            warnings.append(res_p.warning_message)

        res_c = self._safe_notify(
            event_type="booking_requested",
            recipient_id=customer_id,
            recipient_role="customer",
            booking_id=created.booking_id,
            summary_message=(
                f"Your booking request with {photographer.name} for {created.session_date} "
                f"({created.time_slot}) is Pending confirmation."
            ),
        )
        if not res_c.delivered and res_c.warning_message and res_c.warning_message not in warnings:
            warnings.append(res_c.warning_message)

        return created, warnings

    def transition_booking(
        self,
        booking_id: str,
        target_status: str,
        actor_user_id: str,
        actor_role: str,
    ) -> tuple[BookingRecord, list[str]]:
        booking = self.bookings.get_by_id(booking_id)
        if not booking:
            raise NotFoundError("Booking not found.")

        current = booking.status
        today_local = photographer_local_today(booking.photographer_timezone)
        now_local = _now_in_photographer_tz(booking.photographer_timezone)

        release_lock = False
        notify_target_id = ""
        notify_target_role = ""
        event_type = ""

        if target_status in ("Confirmed", "Rejected"):
            if actor_role not in ("photographer", "admin"):
                raise AuthorizationError("Only the photographer or admin can confirm or reject.")
            if actor_role == "photographer" and booking.photographer_id != actor_user_id:
                raise AuthorizationError("You can only manage your own photographer bookings.")
            if current != "Pending":
                raise InvalidTransitionError(
                    f"Cannot transition from {current} to {target_status}."
                )
            release_lock = target_status == "Rejected"
            notify_target_id = booking.customer_id
            notify_target_role = "customer"
            event_type = "booking_confirmed" if target_status == "Confirmed" else "booking_rejected"

        elif target_status == "Cancelled":
            if actor_role != "customer" or booking.customer_id != actor_user_id:
                raise AuthorizationError("Only the booking owner customer can cancel.")
            if current not in ("Pending", "Confirmed"):
                raise InvalidTransitionError(
                    f"Cannot cancel a booking in {current} status."
                )
            # Must be before the session starts in photographer's local timezone
            slot_start_hour = booking.time_slot.split("-")[0]
            session_start_dt = datetime.strptime(
                f"{booking.session_date} {slot_start_hour}", "%Y-%m-%d %H:%M"
            ).replace(tzinfo=now_local.tzinfo)
            if now_local >= session_start_dt:
                raise InvalidTransitionError(
                    "Bookings can only be cancelled before the scheduled session begins."
                )
            release_lock = True
            notify_target_id = booking.photographer_id
            notify_target_role = "photographer"
            event_type = "booking_cancelled"

        elif target_status == "Completed":
            if actor_role not in ("photographer", "admin"):
                raise AuthorizationError("Only the photographer or admin can mark completed.")
            if actor_role == "photographer" and booking.photographer_id != actor_user_id:
                raise AuthorizationError("You can only complete your own bookings.")
            if current != "Confirmed":
                raise InvalidTransitionError("Only Confirmed bookings can be marked Completed.")
            if today_local <= booking.session_date:
                raise InvalidTransitionError(
                    "Bookings can only be marked Completed after the session date."
                )
            release_lock = False
            notify_target_id = booking.customer_id
            notify_target_role = "customer"
            event_type = "booking_completed"

        else:
            raise InvalidTransitionError(f"Unsupported booking status '{target_status}'.")

        updated = self.bookings.transition_status(
            booking_id=booking.booking_id,
            expected_current_status=current,
            new_status=target_status,
            release_lock=release_lock,
            updated_at=utc_now_iso(),
        )

        self.logger.log_event(
            "booking_status_changed",
            booking_id=updated.booking_id,
            from_status=current,
            to_status=target_status,
            actor_id=actor_user_id,
            actor_role=actor_role,
            lock_released=release_lock,
        )

        warnings: list[str] = []
        if notify_target_id and event_type != "booking_completed":
            res = self._safe_notify(
                event_type=event_type,
                recipient_id=notify_target_id,
                recipient_role=notify_target_role,
                booking_id=updated.booking_id,
                summary_message=(
                    f"Booking {updated.booking_id[:8]} for {updated.session_date} "
                    f"({updated.time_slot}) is now {updated.status}."
                ),
            )
            if not res.delivered and res.warning_message:
                warnings.append(res.warning_message)

        return updated, warnings
