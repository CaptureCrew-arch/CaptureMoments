from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Optional

from app.models.domain import (
    AvailabilitySlot,
    BookingRecord,
    PhotographerRecord,
    UserRecord,
)


class RepositoryError(Exception):
    """Base repository exception."""


class DatabaseUnavailableError(RepositoryError):
    """Raised in production when DynamoDB is unreachable or misconfigured."""


class DuplicateEmailError(RepositoryError):
    """Raised when attempting to register an already-used email."""


class SlotConflictError(RepositoryError):
    """Raised when a booking slot is already locked/booked."""


class NotFoundError(RepositoryError):
    """Raised when a requested record does not exist."""


class ValidationError(ValueError):
    """Raised when domain or input validation fails."""


class AuthorizationError(PermissionError):
    """Raised when a user lacks permission or ownership for an action."""


class InvalidTransitionError(ValidationError):
    """Raised when an invalid booking status transition is requested."""


class UserRepository(ABC):
    @abstractmethod
    def create_user(self, user: UserRecord) -> UserRecord:
        """Create user and enforce email uniqueness atomically."""

    @abstractmethod
    def get_by_id(self, user_id: str) -> Optional[UserRecord]:
        """Fetch user by UUID."""

    @abstractmethod
    def get_by_email(self, email: str) -> Optional[UserRecord]:
        """Fetch user by normalized email."""

    @abstractmethod
    def list_users(self, role: Optional[str] = None) -> list[UserRecord]:
        """List users (admin oversight)."""

    @abstractmethod
    def update_active_status(self, user_id: str, is_active: bool) -> UserRecord:
        """Activate or deactivate a user account."""

    @abstractmethod
    def update_password_hash(self, user_id: str, password_hash: str) -> UserRecord:
        """Update a user's hashed password."""

    @abstractmethod
    def update_name(self, user_id: str, name: str) -> UserRecord:
        """Update a user's display/full name."""


class PhotographerRepository(ABC):
    @abstractmethod
    def create_or_update(self, photographer: PhotographerRecord) -> PhotographerRecord:
        """Create or update a photographer profile."""

    @abstractmethod
    def get_by_id(self, photographer_id: str) -> Optional[PhotographerRecord]:
        """Fetch photographer by ID."""

    @abstractmethod
    def list_photographers(
        self,
        approval_status: Optional[str] = None,
        category: Optional[str] = None,
        location: Optional[str] = None,
    ) -> list[PhotographerRecord]:
        """List photographers filtered by approval_status, category, or location."""

    @abstractmethod
    def update_approval_status(self, photographer_id: str, approval_status: str) -> PhotographerRecord:
        """Update photographer approval status (pending, approved, deactivated)."""


class AvailabilityRepository(ABC):
    @abstractmethod
    def set_slot(self, slot: AvailabilitySlot) -> AvailabilitySlot:
        """Create or update an availability slot."""

    @abstractmethod
    def delete_slot(self, photographer_id: str, date: str, time_slot: str) -> None:
        """Remove an availability slot."""

    @abstractmethod
    def list_slots(
        self, photographer_id: str, date: Optional[str] = None
    ) -> list[AvailabilitySlot]:
        """List availability slots for a photographer, optionally for a single date."""

    @abstractmethod
    def get_slot(
        self, photographer_id: str, date: str, time_slot: str
    ) -> Optional[AvailabilitySlot]:
        """Fetch a single slot."""


class BookingRepository(ABC):
    @abstractmethod
    def create_booking_with_lock(self, booking: BookingRecord) -> BookingRecord:
        """Atomically create booking and acquire slot lock."""

    @abstractmethod
    def get_by_id(self, booking_id: str) -> Optional[BookingRecord]:
        """Fetch booking by ID."""

    @abstractmethod
    def list_by_customer(self, customer_id: str) -> list[BookingRecord]:
        """List bookings for a customer."""

    @abstractmethod
    def list_by_photographer(self, photographer_id: str) -> list[BookingRecord]:
        """List bookings for a photographer."""

    @abstractmethod
    def list_all(self) -> list[BookingRecord]:
        """List all bookings (admin oversight)."""

    @abstractmethod
    def transition_status(
        self,
        booking_id: str,
        expected_current_status: str,
        new_status: str,
        release_lock: bool,
        updated_at: str,
    ) -> BookingRecord:
        """Atomically update booking status and optionally delete the slot lock."""

    @abstractmethod
    def is_slot_locked(self, photographer_id: str, date: str, time_slot: str) -> bool:
        """Check whether a slot lock currently exists."""


@dataclass
class RepositoryContainer:
    users: UserRepository
    photographers: PhotographerRepository
    availability: AvailabilityRepository
    bookings: BookingRepository
