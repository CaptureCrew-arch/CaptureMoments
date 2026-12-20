from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Optional

import boto3
from boto3.dynamodb.types import TypeDeserializer, TypeSerializer
from botocore.exceptions import BotoCoreError, ClientError

from app.aws.cloudwatch import StructuredEventLogger
from app.models.domain import (
    AvailabilitySlot,
    BookingRecord,
    PhotographerRecord,
    UserRecord,
)
from app.repositories.base import (
    AvailabilityRepository,
    BookingRepository,
    DatabaseUnavailableError,
    DuplicateEmailError,
    InvalidTransitionError,
    NotFoundError,
    PhotographerRepository,
    RepositoryContainer,
    SlotConflictError,
    UserRepository,
)

_SERIALIZER = TypeSerializer()
_DESERIALIZER = TypeDeserializer()


def _serialize_item(item: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {k: _SERIALIZER.serialize(v) for k, v in item.items()}


def _deserialize_item(raw: dict[str, Any]) -> dict[str, Any]:
    return {k: _DESERIALIZER.deserialize(v) for k, v in raw.items()}


def _paginate_items(client, method_name: str, **kwargs: Any) -> list[dict[str, Any]]:
    """Loop over LastEvaluatedKey for DynamoDB query/scan calls so >1 MB results are never truncated."""
    items: list[dict[str, Any]] = []
    call = getattr(client, method_name)
    req = dict(kwargs)
    while True:
        resp = call(**req)
        items.extend(resp.get("Items", []))
        last_key = resp.get("LastEvaluatedKey")
        if not last_key:
            break
        req["ExclusiveStartKey"] = last_key
    return items


@dataclass
class DynamoTableNames:
    users: str
    photographers: str
    availability: str
    bookings: str
    slot_locks: str


def _is_conditional_cancel(exc: ClientError) -> bool:
    code = exc.response.get("Error", {}).get("Code", "")
    if code == "ConditionalCheckFailedException":
        return True
    if code == "TransactionCanceledException":
        reasons = exc.response.get("CancellationReasons", [])
        return any(r.get("Code") == "ConditionalCheckFailed" for r in reasons)
    return False


class DynamoDBUserRepository(UserRepository):
    def __init__(self, client, tables: DynamoTableNames, logger: StructuredEventLogger):
        self.client = client
        self.table = tables.users
        self.logger = logger

    def create_user(self, user: UserRecord) -> UserRecord:
        normalized_email = user.email.strip().lower()
        sentinel_key = f"EMAIL#{normalized_email}"
        user_item = {
            "user_id": user.user_id,
            "email": normalized_email,
            "password_hash": user.password_hash,
            "name": user.name,
            "role": user.role,
            "is_active": bool(user.is_active),
            "created_at": user.created_at,
        }
        sentinel_item = {
            "user_id": sentinel_key,
            "owner_user_id": user.user_id,
        }
        try:
            self.client.transact_write_items(
                TransactItems=[
                    {
                        "Put": {
                            "TableName": self.table,
                            "Item": _serialize_item(sentinel_item),
                            "ConditionExpression": "attribute_not_exists(user_id)",
                        }
                    },
                    {
                        "Put": {
                            "TableName": self.table,
                            "Item": _serialize_item(user_item),
                            "ConditionExpression": "attribute_not_exists(user_id)",
                        }
                    },
                ]
            )
            return UserRecord(**user_item)
        except ClientError as exc:
            if _is_conditional_cancel(exc):
                raise DuplicateEmailError("An account with this email already exists.") from exc
            self.logger.log_event(
                "dynamodb_operation_failed",
                level="ERROR",
                operation="create_user",
                error_code=exc.response.get("Error", {}).get("Code", "ClientError"),
            )
            raise DatabaseUnavailableError("Failed to create user in DynamoDB.") from exc
        except BotoCoreError as exc:
            self.logger.log_event(
                "dynamodb_operation_failed",
                level="ERROR",
                operation="create_user",
                error_type=type(exc).__name__,
            )
            raise DatabaseUnavailableError("DynamoDB is unreachable.") from exc

    def _to_record(self, raw: dict[str, Any]) -> UserRecord:
        d = _deserialize_item(raw)
        return UserRecord(
            user_id=d["user_id"],
            email=d["email"],
            password_hash=d["password_hash"],
            name=d["name"],
            role=d["role"],
            is_active=bool(d.get("is_active", True)),
            created_at=d["created_at"],
        )

    def get_by_id(self, user_id: str) -> Optional[UserRecord]:
        if user_id.startswith("EMAIL#"):
            return None
        try:
            resp = self.client.get_item(
                TableName=self.table,
                Key=_serialize_item({"user_id": user_id}),
            )
            item = resp.get("Item")
            return self._to_record(item) if item else None
        except (ClientError, BotoCoreError) as exc:
            self.logger.log_event(
                "dynamodb_operation_failed",
                level="ERROR",
                operation="get_user_by_id",
                error_type=type(exc).__name__,
            )
            raise DatabaseUnavailableError("Failed to fetch user from DynamoDB.") from exc

    def get_by_email(self, email: str) -> Optional[UserRecord]:
        normalized = email.strip().lower()
        try:
            resp = self.client.query(
                TableName=self.table,
                IndexName="email-index",
                KeyConditionExpression="email = :e",
                ExpressionAttributeValues=_serialize_item({":e": normalized}),
                Limit=1,
            )
            items = resp.get("Items", [])
            return self._to_record(items[0]) if items else None
        except (ClientError, BotoCoreError) as exc:
            self.logger.log_event(
                "dynamodb_operation_failed",
                level="ERROR",
                operation="get_user_by_email",
                error_type=type(exc).__name__,
            )
            raise DatabaseUnavailableError("Failed to query user email index.") from exc

    def list_users(self, role: Optional[str] = None) -> list[UserRecord]:
        # Admin-only oversight scan: filters out EMAIL# uniqueness sentinel items.
        try:
            scan_kwargs: dict[str, Any] = {
                "TableName": self.table,
                "FilterExpression": "attribute_exists(#r)",
                "ExpressionAttributeNames": {"#r": "role"},
            }
            if role:
                scan_kwargs["FilterExpression"] = "#r = :role_val"
                scan_kwargs["ExpressionAttributeValues"] = _serialize_item({":role_val": role})

            results: list[UserRecord] = []
            while True:
                resp = self.client.scan(**scan_kwargs)
                for raw in resp.get("Items", []):
                    results.append(self._to_record(raw))
                last_key = resp.get("LastEvaluatedKey")
                if not last_key:
                    break
                scan_kwargs["ExclusiveStartKey"] = last_key

            return sorted(results, key=lambda u: u.created_at, reverse=True)
        except (ClientError, BotoCoreError) as exc:
            self.logger.log_event(
                "dynamodb_operation_failed",
                level="ERROR",
                operation="list_users",
                error_type=type(exc).__name__,
            )
            raise DatabaseUnavailableError("Failed to list users from DynamoDB.") from exc

    def update_active_status(self, user_id: str, is_active: bool) -> UserRecord:
        try:
            resp = self.client.update_item(
                TableName=self.table,
                Key=_serialize_item({"user_id": user_id}),
                UpdateExpression="SET is_active = :active",
                ConditionExpression="attribute_exists(user_id)",
                ExpressionAttributeValues=_serialize_item({":active": bool(is_active)}),
                ReturnValues="ALL_NEW",
            )
            return self._to_record(resp["Attributes"])
        except ClientError as exc:
            if _is_conditional_cancel(exc):
                raise NotFoundError(f"User {user_id} not found.") from exc
            raise DatabaseUnavailableError("Failed to update user status.") from exc
        except BotoCoreError as exc:
            raise DatabaseUnavailableError("DynamoDB is unreachable.") from exc

    def update_password_hash(self, user_id: str, password_hash: str) -> UserRecord:
        try:
            resp = self.client.update_item(
                TableName=self.table,
                Key=_serialize_item({"user_id": user_id}),
                UpdateExpression="SET password_hash = :ph",
                ConditionExpression="attribute_exists(user_id)",
                ExpressionAttributeValues=_serialize_item({":ph": password_hash}),
                ReturnValues="ALL_NEW",
            )
            return self._to_record(resp["Attributes"])
        except ClientError as exc:
            if _is_conditional_cancel(exc):
                raise NotFoundError(f"User {user_id} not found.") from exc
            raise DatabaseUnavailableError("Failed to update password in DynamoDB.") from exc
        except BotoCoreError as exc:
            raise DatabaseUnavailableError("DynamoDB is unreachable.") from exc

    def update_name(self, user_id: str, name: str) -> UserRecord:
        try:
            resp = self.client.update_item(
                TableName=self.table,
                Key=_serialize_item({"user_id": user_id}),
                UpdateExpression="SET #nm = :name_val",
                ConditionExpression="attribute_exists(user_id)",
                ExpressionAttributeNames={"#nm": "name"},
                ExpressionAttributeValues=_serialize_item({":name_val": name}),
                ReturnValues="ALL_NEW",
            )
            return self._to_record(resp["Attributes"])
        except ClientError as exc:
            if _is_conditional_cancel(exc):
                raise NotFoundError(f"User {user_id} not found.") from exc
            raise DatabaseUnavailableError("Failed to update user name in DynamoDB.") from exc
        except BotoCoreError as exc:
            raise DatabaseUnavailableError("DynamoDB is unreachable.") from exc


class DynamoDBPhotographerRepository(PhotographerRepository):
    def __init__(self, client, tables: DynamoTableNames, logger: StructuredEventLogger):
        self.client = client
        self.table = tables.photographers
        self.logger = logger

    def _to_record(self, raw: dict[str, Any]) -> PhotographerRecord:
        d = _deserialize_item(raw)
        return PhotographerRecord(
            photographer_id=d["photographer_id"],
            name=d["name"],
            primary_category=d["primary_category"],
            categories=list(d.get("categories", [])),
            location=d["location"],
            bio=d["bio"],
            experience_years=int(d["experience_years"]),
            price_per_hour=Decimal(str(d["price_per_hour"])),
            timezone=d.get("timezone", "Asia/Kolkata"),
            profile_image=d.get("profile_image", "/static/images/photographer-1.jpg"),
            portfolio_images=list(d.get("portfolio_images", [])),
            approval_status=d["approval_status"],
            sample_rating=Decimal(str(d.get("sample_rating", "4.8"))),
            sample_review_count=int(d.get("sample_review_count", 12)),
            created_at=d["created_at"],
        )

    def create_or_update(self, photographer: PhotographerRecord) -> PhotographerRecord:
        item = {
            "photographer_id": photographer.photographer_id,
            "name": photographer.name,
            "primary_category": photographer.primary_category,
            "categories": list(photographer.categories),
            "location": photographer.location,
            "location_normalized": photographer.location.strip().lower(),
            "bio": photographer.bio,
            "experience_years": int(photographer.experience_years),
            "price_per_hour": Decimal(str(photographer.price_per_hour)),
            "timezone": photographer.timezone,
            "profile_image": photographer.profile_image,
            "portfolio_images": list(photographer.portfolio_images),
            "approval_status": photographer.approval_status,
            "sample_rating": Decimal(str(photographer.sample_rating)),
            "sample_review_count": int(photographer.sample_review_count),
            "created_at": photographer.created_at,
        }
        try:
            self.client.put_item(
                TableName=self.table,
                Item=_serialize_item(item),
            )
            return photographer
        except (ClientError, BotoCoreError) as exc:
            self.logger.log_event(
                "dynamodb_operation_failed",
                level="ERROR",
                operation="create_or_update_photographer",
                error_type=type(exc).__name__,
            )
            raise DatabaseUnavailableError("Failed to save photographer in DynamoDB.") from exc

    def get_by_id(self, photographer_id: str) -> Optional[PhotographerRecord]:
        try:
            resp = self.client.get_item(
                TableName=self.table,
                Key=_serialize_item({"photographer_id": photographer_id}),
            )
            item = resp.get("Item")
            return self._to_record(item) if item else None
        except (ClientError, BotoCoreError) as exc:
            self.logger.log_event(
                "dynamodb_operation_failed",
                level="ERROR",
                operation="get_photographer",
                error_type=type(exc).__name__,
            )
            raise DatabaseUnavailableError("Failed to read photographer from DynamoDB.") from exc

    def list_photographers(
        self,
        approval_status: Optional[str] = None,
        category: Optional[str] = None,
        location: Optional[str] = None,
    ) -> list[PhotographerRecord]:
        try:
            items: list[PhotographerRecord] = []
            if approval_status:
                # Uses approval-status-index GSI for public listings (avoids full table scan)
                query_kwargs: dict[str, Any] = {
                    "TableName": self.table,
                    "IndexName": "approval-status-index",
                    "KeyConditionExpression": "approval_status = :st",
                    "ExpressionAttributeValues": _serialize_item({":st": approval_status}),
                    "ScanIndexForward": False,
                }
                while True:
                    resp = self.client.query(**query_kwargs)
                    for raw in resp.get("Items", []):
                        items.append(self._to_record(raw))
                    last_key = resp.get("LastEvaluatedKey")
                    if not last_key:
                        break
                    query_kwargs["ExclusiveStartKey"] = last_key
            elif category:
                query_kwargs = {
                    "TableName": self.table,
                    "IndexName": "category-index",
                    "KeyConditionExpression": "primary_category = :cat",
                    "ExpressionAttributeValues": _serialize_item({":cat": category.strip()}),
                    "ScanIndexForward": False,
                }
                while True:
                    resp = self.client.query(**query_kwargs)
                    for raw in resp.get("Items", []):
                        items.append(self._to_record(raw))
                    last_key = resp.get("LastEvaluatedKey")
                    if not last_key:
                        break
                    query_kwargs["ExclusiveStartKey"] = last_key
            else:
                # Admin oversight scan across small Photographers table (documented in README)
                scan_kwargs: dict[str, Any] = {"TableName": self.table}
                while True:
                    resp = self.client.scan(**scan_kwargs)
                    for raw in resp.get("Items", []):
                        items.append(self._to_record(raw))
                    last_key = resp.get("LastEvaluatedKey")
                    if not last_key:
                        break
                    scan_kwargs["ExclusiveStartKey"] = last_key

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

            return sorted(items, key=lambda p: p.created_at, reverse=True)
        except (ClientError, BotoCoreError) as exc:
            self.logger.log_event(
                "dynamodb_operation_failed",
                level="ERROR",
                operation="list_photographers",
                error_type=type(exc).__name__,
            )
            raise DatabaseUnavailableError("Failed to list photographers from DynamoDB.") from exc

    def update_approval_status(
        self, photographer_id: str, approval_status: str
    ) -> PhotographerRecord:
        try:
            resp = self.client.update_item(
                TableName=self.table,
                Key=_serialize_item({"photographer_id": photographer_id}),
                UpdateExpression="SET approval_status = :st",
                ConditionExpression="attribute_exists(photographer_id)",
                ExpressionAttributeValues=_serialize_item({":st": approval_status}),
                ReturnValues="ALL_NEW",
            )
            return self._to_record(resp["Attributes"])
        except ClientError as exc:
            if _is_conditional_cancel(exc):
                raise NotFoundError(f"Photographer {photographer_id} not found.") from exc
            raise DatabaseUnavailableError("Failed to update photographer status.") from exc
        except BotoCoreError as exc:
            raise DatabaseUnavailableError("DynamoDB is unreachable.") from exc


class DynamoDBAvailabilityRepository(AvailabilityRepository):
    def __init__(self, client, tables: DynamoTableNames, logger: StructuredEventLogger):
        self.client = client
        self.table = tables.availability
        self.logger = logger

    def _to_slot(self, raw: dict[str, Any]) -> AvailabilitySlot:
        d = _deserialize_item(raw)
        return AvailabilitySlot(
            photographer_id=d["photographer_id"],
            date=d["date"],
            time_slot=d["time_slot"],
            timezone=d["timezone"],
            is_available=bool(d.get("is_available", True)),
            updated_at=d["updated_at"],
        )

    def set_slot(self, slot: AvailabilitySlot) -> AvailabilitySlot:
        item = {
            "photographer_id": slot.photographer_id,
            "slot_key": slot.slot_key,
            "date": slot.date,
            "time_slot": slot.time_slot,
            "timezone": slot.timezone,
            "is_available": bool(slot.is_available),
            "updated_at": slot.updated_at,
        }
        try:
            self.client.put_item(
                TableName=self.table,
                Item=_serialize_item(item),
            )
            return slot
        except (ClientError, BotoCoreError) as exc:
            self.logger.log_event(
                "dynamodb_operation_failed",
                level="ERROR",
                operation="set_slot",
                error_type=type(exc).__name__,
            )
            raise DatabaseUnavailableError("Failed to save availability slot.") from exc

    def delete_slot(self, photographer_id: str, date: str, time_slot: str) -> None:
        try:
            self.client.delete_item(
                TableName=self.table,
                Key=_serialize_item(
                    {"photographer_id": photographer_id, "slot_key": f"{date}#{time_slot}"}
                ),
            )
        except (ClientError, BotoCoreError) as exc:
            self.logger.log_event(
                "dynamodb_operation_failed",
                level="ERROR",
                operation="delete_slot",
                error_type=type(exc).__name__,
            )
            raise DatabaseUnavailableError("Failed to delete availability slot.") from exc

    def list_slots(
        self, photographer_id: str, date: Optional[str] = None
    ) -> list[AvailabilitySlot]:
        try:
            if date:
                raw_items = _paginate_items(
                    self.client,
                    "query",
                    TableName=self.table,
                    KeyConditionExpression="photographer_id = :pid AND begins_with(slot_key, :dt)",
                    ExpressionAttributeValues=_serialize_item(
                        {":pid": photographer_id, ":dt": f"{date}#"}
                    ),
                )
            else:
                raw_items = _paginate_items(
                    self.client,
                    "query",
                    TableName=self.table,
                    KeyConditionExpression="photographer_id = :pid",
                    ExpressionAttributeValues=_serialize_item({":pid": photographer_id}),
                )
            slots = [self._to_slot(raw) for raw in raw_items]
            return sorted(slots, key=lambda s: (s.date, s.time_slot))
        except (ClientError, BotoCoreError) as exc:
            self.logger.log_event(
                "dynamodb_operation_failed",
                level="ERROR",
                operation="list_slots",
                error_type=type(exc).__name__,
            )
            raise DatabaseUnavailableError("Failed to query availability slots.") from exc

    def get_slot(
        self, photographer_id: str, date: str, time_slot: str
    ) -> Optional[AvailabilitySlot]:
        try:
            resp = self.client.get_item(
                TableName=self.table,
                Key=_serialize_item(
                    {"photographer_id": photographer_id, "slot_key": f"{date}#{time_slot}"}
                ),
            )
            item = resp.get("Item")
            return self._to_slot(item) if item else None
        except (ClientError, BotoCoreError) as exc:
            self.logger.log_event(
                "dynamodb_operation_failed",
                level="ERROR",
                operation="get_slot",
                error_type=type(exc).__name__,
            )
            raise DatabaseUnavailableError("Failed to read availability slot.") from exc


class DynamoDBBookingRepository(BookingRepository):
    def __init__(self, client, tables: DynamoTableNames, logger: StructuredEventLogger):
        self.client = client
        self.bookings_table = tables.bookings
        self.locks_table = tables.slot_locks
        self.logger = logger

    def _to_record(self, raw: dict[str, Any]) -> BookingRecord:
        d = _deserialize_item(raw)
        return BookingRecord(
            booking_id=d["booking_id"],
            customer_id=d["customer_id"],
            photographer_id=d["photographer_id"],
            category=d["category"],
            session_date=d["session_date"],
            time_slot=d["time_slot"],
            photographer_timezone=d["photographer_timezone"],
            event_location=d["event_location"],
            requirements=d.get("requirements", ""),
            price=Decimal(str(d["price"])),
            status=d["status"],
            created_at=d["created_at"],
            updated_at=d["updated_at"],
            customer_name=d.get("customer_name", ""),
            photographer_name=d.get("photographer_name", ""),
        )

    def create_booking_with_lock(self, booking: BookingRecord) -> BookingRecord:
        lock_key = f"{booking.photographer_id}#{booking.session_date}#{booking.time_slot}"
        booking_item = {
            "booking_id": booking.booking_id,
            "customer_id": booking.customer_id,
            "photographer_id": booking.photographer_id,
            "category": booking.category,
            "session_date": booking.session_date,
            "time_slot": booking.time_slot,
            "photographer_timezone": booking.photographer_timezone,
            "event_location": booking.event_location,
            "requirements": booking.requirements,
            "price": Decimal(str(booking.price)),
            "status": booking.status,
            "created_at": booking.created_at,
            "updated_at": booking.updated_at,
            "customer_name": booking.customer_name,
            "photographer_name": booking.photographer_name,
        }
        lock_item = {
            "lock_key": lock_key,
            "booking_id": booking.booking_id,
            "photographer_id": booking.photographer_id,
            "date": booking.session_date,
            "time_slot": booking.time_slot,
            "created_at": booking.created_at,
        }
        try:
            self.client.transact_write_items(
                TransactItems=[
                    {
                        "Put": {
                            "TableName": self.locks_table,
                            "Item": _serialize_item(lock_item),
                            "ConditionExpression": "attribute_not_exists(lock_key)",
                        }
                    },
                    {
                        "Put": {
                            "TableName": self.bookings_table,
                            "Item": _serialize_item(booking_item),
                            "ConditionExpression": "attribute_not_exists(booking_id)",
                        }
                    },
                ]
            )
            return booking
        except ClientError as exc:
            if _is_conditional_cancel(exc):
                raise SlotConflictError("This date and time slot is already booked.") from exc
            self.logger.log_event(
                "dynamodb_operation_failed",
                level="ERROR",
                operation="create_booking_with_lock",
                error_code=exc.response.get("Error", {}).get("Code", "ClientError"),
            )
            raise DatabaseUnavailableError("Failed to create booking transaction.") from exc
        except BotoCoreError as exc:
            self.logger.log_event(
                "dynamodb_operation_failed",
                level="ERROR",
                operation="create_booking_with_lock",
                error_type=type(exc).__name__,
            )
            raise DatabaseUnavailableError("DynamoDB is unreachable.") from exc

    def get_by_id(self, booking_id: str) -> Optional[BookingRecord]:
        try:
            resp = self.client.get_item(
                TableName=self.bookings_table,
                Key=_serialize_item({"booking_id": booking_id}),
            )
            item = resp.get("Item")
            return self._to_record(item) if item else None
        except (ClientError, BotoCoreError) as exc:
            self.logger.log_event(
                "dynamodb_operation_failed",
                level="ERROR",
                operation="get_booking",
                error_type=type(exc).__name__,
            )
            raise DatabaseUnavailableError("Failed to read booking.") from exc

    def list_by_customer(self, customer_id: str) -> list[BookingRecord]:
        try:
            raw_items = _paginate_items(
                self.client,
                "query",
                TableName=self.bookings_table,
                IndexName="customer-bookings-index",
                KeyConditionExpression="customer_id = :cid",
                ExpressionAttributeValues=_serialize_item({":cid": customer_id}),
                ScanIndexForward=False,
            )
            return [self._to_record(raw) for raw in raw_items]
        except (ClientError, BotoCoreError) as exc:
            self.logger.log_event(
                "dynamodb_operation_failed",
                level="ERROR",
                operation="list_by_customer",
                error_type=type(exc).__name__,
            )
            raise DatabaseUnavailableError("Failed to query customer bookings.") from exc

    def list_by_photographer(self, photographer_id: str) -> list[BookingRecord]:
        try:
            raw_items = _paginate_items(
                self.client,
                "query",
                TableName=self.bookings_table,
                IndexName="photographer-bookings-index",
                KeyConditionExpression="photographer_id = :pid",
                ExpressionAttributeValues=_serialize_item({":pid": photographer_id}),
                ScanIndexForward=True,
            )
            return [self._to_record(raw) for raw in raw_items]
        except (ClientError, BotoCoreError) as exc:
            self.logger.log_event(
                "dynamodb_operation_failed",
                level="ERROR",
                operation="list_by_photographer",
                error_type=type(exc).__name__,
            )
            raise DatabaseUnavailableError("Failed to query photographer bookings.") from exc

    def list_all(self) -> list[BookingRecord]:
        # Admin-only oversight scan across Bookings table (documented in README)
        try:
            results: list[BookingRecord] = []
            scan_kwargs: dict[str, Any] = {"TableName": self.bookings_table}
            while True:
                resp = self.client.scan(**scan_kwargs)
                for raw in resp.get("Items", []):
                    results.append(self._to_record(raw))
                last_key = resp.get("LastEvaluatedKey")
                if not last_key:
                    break
                scan_kwargs["ExclusiveStartKey"] = last_key
            return sorted(results, key=lambda b: b.created_at, reverse=True)
        except (ClientError, BotoCoreError) as exc:
            self.logger.log_event(
                "dynamodb_operation_failed",
                level="ERROR",
                operation="list_all_bookings",
                error_type=type(exc).__name__,
            )
            raise DatabaseUnavailableError("Failed to scan bookings for admin console.") from exc

    def transition_status(
        self,
        booking_id: str,
        expected_current_status: str,
        new_status: str,
        release_lock: bool,
        updated_at: str,
    ) -> BookingRecord:
        existing = self.get_by_id(booking_id)
        if not existing:
            raise NotFoundError(f"Booking {booking_id} not found.")

        transact_items: list[dict[str, Any]] = [
            {
                "Update": {
                    "TableName": self.bookings_table,
                    "Key": _serialize_item({"booking_id": booking_id}),
                    "UpdateExpression": "SET #st = :new_st, updated_at = :upd",
                    "ConditionExpression": "#st = :exp_st",
                    "ExpressionAttributeNames": {"#st": "status"},
                    "ExpressionAttributeValues": _serialize_item(
                        {
                            ":new_st": new_status,
                            ":exp_st": expected_current_status,
                            ":upd": updated_at,
                        }
                    ),
                }
            }
        ]
        if release_lock:
            lock_key = f"{existing.photographer_id}#{existing.session_date}#{existing.time_slot}"
            transact_items.append(
                {
                    "Delete": {
                        "TableName": self.locks_table,
                        "Key": _serialize_item({"lock_key": lock_key}),
                    }
                }
            )

        try:
            self.client.transact_write_items(TransactItems=transact_items)
            existing.status = new_status
            existing.updated_at = updated_at
            return existing
        except ClientError as exc:
            if _is_conditional_cancel(exc):
                raise InvalidTransitionError(
                    "Booking status changed concurrently before update."
                ) from exc
            self.logger.log_event(
                "dynamodb_operation_failed",
                level="ERROR",
                operation="transition_status",
                booking_id=booking_id,
                error_code=exc.response.get("Error", {}).get("Code", "ClientError"),
            )
            raise DatabaseUnavailableError("Failed to update booking status.") from exc
        except BotoCoreError as exc:
            raise DatabaseUnavailableError("DynamoDB is unreachable.") from exc

    def is_slot_locked(self, photographer_id: str, date: str, time_slot: str) -> bool:
        lock_key = f"{photographer_id}#{date}#{time_slot}"
        try:
            resp = self.client.get_item(
                TableName=self.locks_table,
                Key=_serialize_item({"lock_key": lock_key}),
            )
            return "Item" in resp
        except (ClientError, BotoCoreError) as exc:
            self.logger.log_event(
                "dynamodb_operation_failed",
                level="ERROR",
                operation="is_slot_locked",
                error_type=type(exc).__name__,
            )
            raise DatabaseUnavailableError("Failed to check slot lock in DynamoDB.") from exc


def create_dynamodb_repositories(
    region_name: str,
    table_names: DynamoTableNames,
    logger: StructuredEventLogger,
    client=None,
    verify_on_startup: bool = True,
) -> RepositoryContainer:
    """Build DynamoDB repository container; fails loudly if DynamoDB is unreachable."""
    ddb_client = client or boto3.client("dynamodb", region_name=region_name)

    if verify_on_startup:
        all_tables = (
            table_names.users,
            table_names.photographers,
            table_names.availability,
            table_names.bookings,
            table_names.slot_locks,
        )
        for tbl in all_tables:
            try:
                ddb_client.describe_table(TableName=tbl)
            except (ClientError, BotoCoreError) as exc:
                logger.log_event(
                    "dynamodb_startup_check_failed",
                    level="ERROR",
                    table=tbl,
                    error_type=type(exc).__name__,
                )
                raise DatabaseUnavailableError(
                    f"Cannot reach DynamoDB table '{tbl}' in region '{region_name}'."
                ) from exc

    return RepositoryContainer(
        users=DynamoDBUserRepository(ddb_client, table_names, logger),
        photographers=DynamoDBPhotographerRepository(ddb_client, table_names, logger),
        availability=DynamoDBAvailabilityRepository(ddb_client, table_names, logger),
        bookings=DynamoDBBookingRepository(ddb_client, table_names, logger),
    )


def create_dynamodb_tables(client, table_names: DynamoTableNames) -> list[str]:
    """Create the 5 on-demand DynamoDB tables with GSIs, skipping any that already exist."""
    existing = set(client.list_tables().get("TableNames", []))
    definitions = [
        {
            "TableName": table_names.users,
            "BillingMode": "PAY_PER_REQUEST",
            "AttributeDefinitions": [
                {"AttributeName": "user_id", "AttributeType": "S"},
                {"AttributeName": "email", "AttributeType": "S"},
            ],
            "KeySchema": [{"AttributeName": "user_id", "KeyType": "HASH"}],
            "GlobalSecondaryIndexes": [
                {
                    "IndexName": "email-index",
                    "KeySchema": [{"AttributeName": "email", "KeyType": "HASH"}],
                    "Projection": {"ProjectionType": "ALL"},
                }
            ],
        },
        {
            "TableName": table_names.photographers,
            "BillingMode": "PAY_PER_REQUEST",
            "AttributeDefinitions": [
                {"AttributeName": "photographer_id", "AttributeType": "S"},
                {"AttributeName": "approval_status", "AttributeType": "S"},
                {"AttributeName": "primary_category", "AttributeType": "S"},
                {"AttributeName": "location_normalized", "AttributeType": "S"},
                {"AttributeName": "created_at", "AttributeType": "S"},
            ],
            "KeySchema": [{"AttributeName": "photographer_id", "KeyType": "HASH"}],
            "GlobalSecondaryIndexes": [
                {
                    "IndexName": "approval-status-index",
                    "KeySchema": [
                        {"AttributeName": "approval_status", "KeyType": "HASH"},
                        {"AttributeName": "created_at", "KeyType": "RANGE"},
                    ],
                    "Projection": {"ProjectionType": "ALL"},
                },
                {
                    "IndexName": "category-index",
                    "KeySchema": [
                        {"AttributeName": "primary_category", "KeyType": "HASH"},
                        {"AttributeName": "created_at", "KeyType": "RANGE"},
                    ],
                    "Projection": {"ProjectionType": "ALL"},
                },
                {
                    "IndexName": "location-index",
                    "KeySchema": [
                        {"AttributeName": "location_normalized", "KeyType": "HASH"},
                        {"AttributeName": "created_at", "KeyType": "RANGE"},
                    ],
                    "Projection": {"ProjectionType": "ALL"},
                },
            ],
        },
        {
            "TableName": table_names.availability,
            "BillingMode": "PAY_PER_REQUEST",
            "AttributeDefinitions": [
                {"AttributeName": "photographer_id", "AttributeType": "S"},
                {"AttributeName": "slot_key", "AttributeType": "S"},
            ],
            "KeySchema": [
                {"AttributeName": "photographer_id", "KeyType": "HASH"},
                {"AttributeName": "slot_key", "KeyType": "RANGE"},
            ],
        },
        {
            "TableName": table_names.bookings,
            "BillingMode": "PAY_PER_REQUEST",
            "AttributeDefinitions": [
                {"AttributeName": "booking_id", "AttributeType": "S"},
                {"AttributeName": "customer_id", "AttributeType": "S"},
                {"AttributeName": "created_at", "AttributeType": "S"},
                {"AttributeName": "photographer_id", "AttributeType": "S"},
                {"AttributeName": "session_date", "AttributeType": "S"},
            ],
            "KeySchema": [{"AttributeName": "booking_id", "KeyType": "HASH"}],
            "GlobalSecondaryIndexes": [
                {
                    "IndexName": "customer-bookings-index",
                    "KeySchema": [
                        {"AttributeName": "customer_id", "KeyType": "HASH"},
                        {"AttributeName": "created_at", "KeyType": "RANGE"},
                    ],
                    "Projection": {"ProjectionType": "ALL"},
                },
                {
                    "IndexName": "photographer-bookings-index",
                    "KeySchema": [
                        {"AttributeName": "photographer_id", "KeyType": "HASH"},
                        {"AttributeName": "session_date", "KeyType": "RANGE"},
                    ],
                    "Projection": {"ProjectionType": "ALL"},
                },
            ],
        },
        {
            "TableName": table_names.slot_locks,
            "BillingMode": "PAY_PER_REQUEST",
            "AttributeDefinitions": [{"AttributeName": "lock_key", "AttributeType": "S"}],
            "KeySchema": [{"AttributeName": "lock_key", "KeyType": "HASH"}],
        },
    ]

    created: list[str] = []
    for table_def in definitions:
        name = table_def["TableName"]
        if name in existing:
            continue
        client.create_table(**table_def)
        created.append(name)
    return created
