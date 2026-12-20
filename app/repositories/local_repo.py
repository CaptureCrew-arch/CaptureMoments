import copy
import json
import os
import threading
from decimal import Decimal
from typing import Optional

from app.models.domain import (
    AvailabilitySlot,
    BookingRecord,
    PhotographerRecord,
    UserRecord,
)
from app.repositories.base import (
    AvailabilityRepository,
    BookingRepository,
    DuplicateEmailError,
    InvalidTransitionError,
    NotFoundError,
    PhotographerRepository,
    RepositoryContainer,
    SlotConflictError,
    UserRepository,
)


class LocalStore:
    """Thread-safe local data store for APP_ENV=local (and unit tests)."""

    def __init__(self, data_file: str = ""):
        self.lock = threading.RLock()
        self.data_file = data_file
        self._last_mtime: Optional[float] = None
        self.users: dict[str, UserRecord] = {}
        self.email_index: dict[str, str] = {}
        self.photographers: dict[str, PhotographerRecord] = {}
        self.availability: dict[str, dict[str, AvailabilitySlot]] = {}
        self.bookings: dict[str, BookingRecord] = {}
        self.slot_locks: dict[str, str] = {}
        if self.data_file and os.path.exists(self.data_file):
            self._load()

    def _clear(self) -> None:
        self.users.clear()
        self.email_index.clear()
        self.photographers.clear()
        self.availability.clear()
        self.bookings.clear()
        self.slot_locks.clear()

    def sync_from_disk(self) -> None:
        """Reload from disk if another process (e.g. seed_data.py) updated the local JSON file."""
        if not self.data_file or not os.path.exists(self.data_file):
            return
        mtime = os.path.getmtime(self.data_file)
        if self._last_mtime is None or mtime > self._last_mtime:
            self._load()

    def persist(self) -> None:
        if not self.data_file:
            return
        parent = os.path.dirname(os.path.abspath(self.data_file))
        if parent:
            os.makedirs(parent, exist_ok=True)
        payload = {
            "users": [u.__dict__ for u in self.users.values()],
            "photographers": [
                {
                    **p.__dict__,
                    "price_per_hour": str(p.price_per_hour),
                    "sample_rating": str(p.sample_rating),
                }
                for p in self.photographers.values()
            ],
            "availability": [
                slot.__dict__
                for slots in self.availability.values()
                for slot in slots.values()
            ],
            "bookings": [
                {**b.__dict__, "price": str(b.price)} for b in self.bookings.values()
            ],
            "slot_locks": self.slot_locks,
        }
        tmp_path = f"{self.data_file}.tmp"
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2)
        os.replace(tmp_path, self.data_file)
        self._last_mtime = os.path.getmtime(self.data_file)

    def _load(self) -> None:
        if os.path.getsize(self.data_file) == 0:
            self._clear()
            self._last_mtime = os.path.getmtime(self.data_file)
            return
        with open(self.data_file, "r", encoding="utf-8") as f:
            payload = json.load(f)
        self._clear()
        for u in payload.get("users", []):
            rec = UserRecord(**u)
            self.users[rec.user_id] = rec
            self.email_index[rec.email.strip().lower()] = rec.user_id
        for p in payload.get("photographers", []):
            p["price_per_hour"] = Decimal(str(p["price_per_hour"]))
            p["sample_rating"] = Decimal(str(p.get("sample_rating", "4.8")))
            rec = PhotographerRecord(**p)
            self.photographers[rec.photographer_id] = rec
        for s in payload.get("availability", []):
            slot = AvailabilitySlot(**s)
            self.availability.setdefault(slot.photographer_id, {})[slot.slot_key] = slot
        for b in payload.get("bookings", []):
            b["price"] = Decimal(str(b["price"]))
            rec = BookingRecord(**b)
            self.bookings[rec.booking_id] = rec
        self.slot_locks = dict(payload.get("slot_locks", {}))
        self._last_mtime = os.path.getmtime(self.data_file)


class LocalUserRepository(UserRepository):
    def __init__(self, store: LocalStore):
        self.store = store

    def create_user(self, user: UserRecord) -> UserRecord:
        normalized_email = user.email.strip().lower()
        with self.store.lock:
            self.store.sync_from_disk()
            if normalized_email in self.store.email_index:
                raise DuplicateEmailError("An account with this email already exists.")
            stored = copy.deepcopy(user)
            stored.email = normalized_email
            self.store.users[stored.user_id] = stored
            self.store.email_index[normalized_email] = stored.user_id
            self.store.persist()
            return copy.deepcopy(stored)

    def get_by_id(self, user_id: str) -> Optional[UserRecord]:
        with self.store.lock:
            self.store.sync_from_disk()
            user = self.store.users.get(user_id)
            return copy.deepcopy(user) if user else None

    def get_by_email(self, email: str) -> Optional[UserRecord]:
        normalized = email.strip().lower()
        with self.store.lock:
            self.store.sync_from_disk()
            uid = self.store.email_index.get(normalized)
            if not uid:
                return None
            user = self.store.users.get(uid)
            return copy.deepcopy(user) if user else None

    def list_users(self, role: Optional[str] = None) -> list[UserRecord]:
        with self.store.lock:
            self.store.sync_from_disk()
            users = list(self.store.users.values())
            if role:
                users = [u for u in users if u.role == role]
            return [copy.deepcopy(u) for u in sorted(users, key=lambda x: x.created_at, reverse=True)]

    def update_active_status(self, user_id: str, is_active: bool) -> UserRecord:
        with self.store.lock:
            self.store.sync_from_disk()
            user = self.store.users.get(user_id)
            if not user:
                raise NotFoundError(f"User {user_id} not found.")
            user.is_active = is_active
            self.store.persist()
            return copy.deepcopy(user)

    def update_password_hash(self, user_id: str, password_hash: str) -> UserRecord:
        with self.store.lock:
            self.store.sync_from_disk()
            user = self.store.users.get(user_id)
            if not user:
                raise NotFoundError(f"User {user_id} not found.")
            user.password_hash = password_hash
            self.store.persist()
            return copy.deepcopy(user)

    def update_name(self, user_id: str, name: str) -> UserRecord:
        with self.store.lock:
            self.store.sync_from_disk()
            user = self.store.users.get(user_id)
            if not user:
                raise NotFoundError(f"User {user_id} not found.")
            user.name = name
            self.store.persist()
            return copy.deepcopy(user)


class LocalPhotographerRepository(PhotographerRepository):
    def __init__(self, store: LocalStore):
        self.store = store

    def create_or_update(self, photographer: PhotographerRecord) -> PhotographerRecord:
        with self.store.lock:
            self.store.sync_from_disk()
            stored = copy.deepcopy(photographer)
            self.store.photographers[stored.photographer_id] = stored
            self.store.persist()
            return copy.deepcopy(stored)

    def get_by_id(self, photographer_id: str) -> Optional[PhotographerRecord]:
        with self.store.lock:
            self.store.sync_from_disk()
            rec = self.store.photographers.get(photographer_id)
            return copy.deepcopy(rec) if rec else None

    def list_photographers(
        self,
        approval_status: Optional[str] = None,
        category: Optional[str] = None,
        location: Optional[str] = None,
    ) -> list[PhotographerRecord]:
        with self.store.lock:
            self.store.sync_from_disk()
            items = list(self.store.photographers.values())
            if approval_status:
                items = [p for p in items if p.approval_status == approval_status]
            if category:
                cat_lower = category.strip().lower()
                items = [
                    p
                    for p in items
                    if p.primary_category.lower() == cat_lower
                    or any(c.lower() == cat_lower for c in p.categories)
                ]
            if location:
                loc_lower = location.strip().lower()
                items = [p for p in items if loc_lower in p.location.lower()]
            return [
                copy.deepcopy(p)
                for p in sorted(items, key=lambda x: x.created_at, reverse=True)
            ]

    def update_approval_status(
        self, photographer_id: str, approval_status: str
    ) -> PhotographerRecord:
        with self.store.lock:
            self.store.sync_from_disk()
            rec = self.store.photographers.get(photographer_id)
            if not rec:
                raise NotFoundError(f"Photographer {photographer_id} not found.")
            rec.approval_status = approval_status
            self.store.persist()
            return copy.deepcopy(rec)


class LocalAvailabilityRepository(AvailabilityRepository):
    def __init__(self, store: LocalStore):
        self.store = store

    def set_slot(self, slot: AvailabilitySlot) -> AvailabilitySlot:
        with self.store.lock:
            self.store.sync_from_disk()
            stored = copy.deepcopy(slot)
            self.store.availability.setdefault(stored.photographer_id, {})[
                stored.slot_key
            ] = stored
            self.store.persist()
            return copy.deepcopy(stored)

    def delete_slot(self, photographer_id: str, date: str, time_slot: str) -> None:
        key = f"{date}#{time_slot}"
        with self.store.lock:
            self.store.sync_from_disk()
            slots = self.store.availability.get(photographer_id, {})
            slots.pop(key, None)
            self.store.persist()

    def list_slots(
        self, photographer_id: str, date: Optional[str] = None
    ) -> list[AvailabilitySlot]:
        with self.store.lock:
            self.store.sync_from_disk()
            slots = list(self.store.availability.get(photographer_id, {}).values())
            if date:
                slots = [s for s in slots if s.date == date]
            return [
                copy.deepcopy(s)
                for s in sorted(slots, key=lambda x: (x.date, x.time_slot))
            ]

    def get_slot(
        self, photographer_id: str, date: str, time_slot: str
    ) -> Optional[AvailabilitySlot]:
        key = f"{date}#{time_slot}"
        with self.store.lock:
            self.store.sync_from_disk()
            slot = self.store.availability.get(photographer_id, {}).get(key)
            return copy.deepcopy(slot) if slot else None


class LocalBookingRepository(BookingRepository):
    def __init__(self, store: LocalStore):
        self.store = store

    def create_booking_with_lock(self, booking: BookingRecord) -> BookingRecord:
        lock_key = f"{booking.photographer_id}#{booking.session_date}#{booking.time_slot}"
        with self.store.lock:
            self.store.sync_from_disk()
            if lock_key in self.store.slot_locks:
                raise SlotConflictError("This date and time slot is already booked.")
            stored = copy.deepcopy(booking)
            self.store.slot_locks[lock_key] = stored.booking_id
            self.store.bookings[stored.booking_id] = stored
            self.store.persist()
            return copy.deepcopy(stored)

    def get_by_id(self, booking_id: str) -> Optional[BookingRecord]:
        with self.store.lock:
            self.store.sync_from_disk()
            rec = self.store.bookings.get(booking_id)
            return copy.deepcopy(rec) if rec else None

    def list_by_customer(self, customer_id: str) -> list[BookingRecord]:
        with self.store.lock:
            self.store.sync_from_disk()
            items = [
                b for b in self.store.bookings.values() if b.customer_id == customer_id
            ]
            return [
                copy.deepcopy(b)
                for b in sorted(items, key=lambda x: x.created_at, reverse=True)
            ]

    def list_by_photographer(self, photographer_id: str) -> list[BookingRecord]:
        with self.store.lock:
            self.store.sync_from_disk()
            items = [
                b
                for b in self.store.bookings.values()
                if b.photographer_id == photographer_id
            ]
            return [
                copy.deepcopy(b)
                for b in sorted(items, key=lambda x: (x.session_date, x.time_slot))
            ]

    def list_all(self) -> list[BookingRecord]:
        with self.store.lock:
            self.store.sync_from_disk()
            return [
                copy.deepcopy(b)
                for b in sorted(
                    self.store.bookings.values(),
                    key=lambda x: x.created_at,
                    reverse=True,
                )
            ]

    def transition_status(
        self,
        booking_id: str,
        expected_current_status: str,
        new_status: str,
        release_lock: bool,
        updated_at: str,
    ) -> BookingRecord:
        with self.store.lock:
            self.store.sync_from_disk()
            booking = self.store.bookings.get(booking_id)
            if not booking:
                raise NotFoundError(f"Booking {booking_id} not found.")
            if booking.status != expected_current_status:
                raise InvalidTransitionError(
                    f"Booking status changed concurrently (expected {expected_current_status}, found {booking.status})."
                )
            booking.status = new_status
            booking.updated_at = updated_at
            if release_lock:
                lock_key = f"{booking.photographer_id}#{booking.session_date}#{booking.time_slot}"
                self.store.slot_locks.pop(lock_key, None)
            self.store.persist()
            return copy.deepcopy(booking)

    def is_slot_locked(self, photographer_id: str, date: str, time_slot: str) -> bool:
        lock_key = f"{photographer_id}#{date}#{time_slot}"
        with self.store.lock:
            self.store.sync_from_disk()
            return lock_key in self.store.slot_locks


def create_local_repositories(data_file: str = "") -> RepositoryContainer:
    store = LocalStore(data_file=data_file)
    return RepositoryContainer(
        users=LocalUserRepository(store),
        photographers=LocalPhotographerRepository(store),
        availability=LocalAvailabilityRepository(store),
        bookings=LocalBookingRepository(store),
    )
