from datetime import date, timedelta
from decimal import Decimal

import boto3
import pytest
from moto import mock_aws

from app import create_app
from app.aws.cloudwatch import StructuredEventLogger
from app.aws.sns import SNSNotificationPublisher
from app.models.domain import AvailabilitySlot, PhotographerRecord, UserRecord
from app.repositories.base import (
    DatabaseUnavailableError,
    DuplicateEmailError,
    SlotConflictError,
)
from app.repositories.dynamodb_repo import (
    DynamoTableNames,
    create_dynamodb_repositories,
    create_dynamodb_tables,
)
from app.services.booking_service import BookingService

TABLES = DynamoTableNames(
    users="capturemoments_users",
    photographers="capturemoments_photographers",
    availability="capturemoments_availability",
    bookings="capturemoments_bookings",
    slot_locks="capturemoments_slot_locks",
)


@mock_aws
def test_dynamodb_repositories_transactions_and_gsis():
    ddb_client = boto3.client("dynamodb", region_name="ap-south-1")
    create_dynamodb_tables(ddb_client, TABLES)

    logger = StructuredEventLogger(app_env="production")
    repos = create_dynamodb_repositories(
        region_name="ap-south-1",
        table_names=TABLES,
        logger=logger,
        client=ddb_client,
        verify_on_startup=True,
    )

    # 1. Atomic email uniqueness via EMAIL# sentinel in TransactWriteItems
    u1 = UserRecord(
        user_id="user-1",
        email="Customer@Example.com",
        password_hash="hashed",
        name="Customer One",
        role="customer",
    )
    repos.users.create_user(u1)
    assert repos.users.get_by_email("customer@example.com").user_id == "user-1"

    with pytest.raises(DuplicateEmailError):
        repos.users.create_user(
            UserRecord(
                user_id="user-2",
                email="customer@example.com",
                password_hash="hashed",
                name="Duplicate",
                role="customer",
            )
        )

    # 2. Photographer with Decimal price & GSIs
    p = PhotographerRecord(
        photographer_id="photo-1",
        name="Ananya Rao",
        primary_category="Wedding",
        categories=["Wedding", "Portrait"],
        location="Mumbai",
        bio="Wedding storyteller.",
        experience_years=7,
        price_per_hour=Decimal("4500.00"),
        timezone="Asia/Kolkata",
        approval_status="approved",
    )
    repos.photographers.create_or_update(p)
    approved = repos.photographers.list_photographers(approval_status="approved")
    assert len(approved) == 1
    assert approved[0].price_per_hour == Decimal("4500.00")

    # 3. Availability & atomic booking + slot lock
    tomorrow = (date.today() + timedelta(days=1)).isoformat()
    repos.availability.set_slot(
        AvailabilitySlot(
            photographer_id="photo-1",
            date=tomorrow,
            time_slot="10:00-12:00",
            timezone="Asia/Kolkata",
        )
    )

    sns_client = boto3.client("sns", region_name="ap-south-1")
    topic_arn = sns_client.create_topic(Name="capturemoments-notifications")["TopicArn"]
    notifier = SNSNotificationPublisher(
        topic_arn=topic_arn,
        region_name="ap-south-1",
        logger=logger,
        client=sns_client,
    )

    booking_service = BookingService(
        bookings=repos.bookings,
        photographers=repos.photographers,
        availability=repos.availability,
        users=repos.users,
        notifier=notifier,
        logger=logger,
    )

    b1, warnings = booking_service.create_booking(
        customer_id="user-1",
        photographer_id="photo-1",
        category="Wedding",
        session_date=tomorrow,
        time_slot="10:00-12:00",
        event_location="Mumbai",
    )
    assert warnings == []
    assert b1.price == Decimal("4500.00")
    assert repos.bookings.is_slot_locked("photo-1", tomorrow, "10:00-12:00")

    # Double booking same slot must fail with SlotConflictError
    with pytest.raises(SlotConflictError):
        booking_service.create_booking(
            customer_id="user-1",
            photographer_id="photo-1",
            category="Wedding",
            session_date=tomorrow,
            time_slot="10:00-12:00",
            event_location="Mumbai",
        )

    # Rejecting releases lock in same transaction -> slot becomes bookable again
    rejected, _ = booking_service.transition_booking(
        b1.booking_id, "Rejected", "photo-1", "photographer"
    )
    assert rejected.status == "Rejected"
    assert not repos.bookings.is_slot_locked("photo-1", tomorrow, "10:00-12:00")

    # Query GSIs for customer & photographer
    assert len(repos.bookings.list_by_customer("user-1")) == 1
    assert len(repos.bookings.list_by_photographer("photo-1")) == 1


@mock_aws
def test_sns_failure_returns_non_fatal_warning():
    logger = StructuredEventLogger(app_env="production")
    sns_client = boto3.client("sns", region_name="ap-south-1")
    notifier = SNSNotificationPublisher(
        topic_arn="arn:aws:sns:ap-south-1:123456789012:nonexistent-topic",
        region_name="ap-south-1",
        logger=logger,
        client=sns_client,
    )
    result = notifier.notify_booking_event(
        event_type="booking_requested",
        recipient_id="user-1",
        recipient_role="customer",
        booking_id="b-123",
        summary_message="Test",
    )
    assert result.delivered is False
    assert "notification could not be sent" in result.warning_message


@mock_aws
def test_production_startup_fails_loudly_if_tables_missing(monkeypatch):
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("SECRET_KEY", "super-strong-prod-secret-value-123456")
    monkeypatch.setenv("AWS_REGION", "ap-south-1")
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    monkeypatch.setenv("DDB_USERS_TABLE", "missing_users_table")
    monkeypatch.setenv("DDB_PHOTOGRAPHERS_TABLE", "capturemoments_photographers")
    monkeypatch.setenv("DDB_AVAILABILITY_TABLE", "capturemoments_availability")
    monkeypatch.setenv("DDB_BOOKINGS_TABLE", "capturemoments_bookings")
    monkeypatch.setenv("DDB_SLOT_LOCKS_TABLE", "capturemoments_slot_locks")
    monkeypatch.setenv(
        "SNS_TOPIC_ARN",
        "arn:aws:sns:ap-south-1:123456789012:capturemoments-notifications",
    )

    with pytest.raises(DatabaseUnavailableError):
        create_app(app_env="production")


def test_structured_logger_strips_pii_and_secrets():
    logger = StructuredEventLogger(app_env="local")
    entry = logger.log_event(
        "auth_login_failed",
        user_id="user-99",
        email="secret@example.com",
        password="plaintext-password",
        token="jwt-token",
        phone="9999999999",
        secret_key="my-secret",
    )
    assert entry["user_id"] == "user-99"
    for forbidden in ("email", "password", "token", "phone", "secret_key"):
        assert forbidden not in entry


def test_dynamodb_pagination_helper_collects_multiple_pages():
    from app.repositories.dynamodb_repo import _paginate_items

    class FakePagedClient:
        def __init__(self):
            self.calls = []

        def query(self, **kwargs):
            self.calls.append(kwargs)
            if "ExclusiveStartKey" not in kwargs:
                return {"Items": [{"id": {"S": "1"}}], "LastEvaluatedKey": {"id": {"S": "1"}}}
            return {"Items": [{"id": {"S": "2"}}]}

    fake = FakePagedClient()
    items = _paginate_items(fake, "query", TableName="t", KeyConditionExpression="k = :v")
    assert len(items) == 2
    assert len(fake.calls) == 2


@mock_aws
def test_create_tables_and_sns_subscribe_cli_helpers(monkeypatch):
    from scripts.create_tables import main as create_tables_main
    from scripts.subscribe_sns_test import subscribe_recipient

    monkeypatch.setenv("AWS_REGION", "ap-south-1")
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")

    # Without --confirm, dry-run exits 1 without creating tables
    assert create_tables_main([]) == 1
    ddb = boto3.client("dynamodb", region_name="ap-south-1")
    assert ddb.list_tables()["TableNames"] == []

    # With --confirm, creates all 5 tables idempotently
    assert create_tables_main(["--confirm"]) == 0
    assert len(ddb.list_tables()["TableNames"]) == 5
    # Second run skips existing tables cleanly
    assert create_tables_main(["--confirm"]) == 0

    # Subscribe helper attaches recipient_id filter policy
    sns = boto3.client("sns", region_name="ap-south-1")
    topic_arn = sns.create_topic(Name="capturemoments-notifications")["TopicArn"]
    sub_arn = subscribe_recipient(sns, topic_arn, "test@example.com", "user-123")
    assert sub_arn
    attrs = sns.get_subscription_attributes(SubscriptionArn=sub_arn)["Attributes"]
    assert '"recipient_id": ["user-123"]' in attrs["FilterPolicy"]


def test_security_headers_include_csp(client):
    resp = client.get("/")
    assert resp.status_code == 200
    assert "Content-Security-Policy" in resp.headers
    assert resp.headers.get("X-Content-Type-Options") == "nosniff"


@mock_aws
def test_production_startup_fails_if_any_of_5_tables_missing(monkeypatch):
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("SECRET_KEY", "super-strong-prod-secret-value-123456")
    monkeypatch.setenv("AWS_REGION", "ap-south-1")
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    monkeypatch.setenv("DDB_USERS_TABLE", TABLES.users)
    monkeypatch.setenv("DDB_PHOTOGRAPHERS_TABLE", TABLES.photographers)
    monkeypatch.setenv("DDB_AVAILABILITY_TABLE", TABLES.availability)
    monkeypatch.setenv("DDB_BOOKINGS_TABLE", TABLES.bookings)
    monkeypatch.setenv("DDB_SLOT_LOCKS_TABLE", "missing_slot_locks_table")
    monkeypatch.setenv(
        "SNS_TOPIC_ARN",
        "arn:aws:sns:ap-south-1:123456789012:capturemoments-notifications",
    )

    ddb = boto3.client("dynamodb", region_name="ap-south-1")
    # Create all 5 standard tables, leaving 'missing_slot_locks_table' absent
    create_dynamodb_tables(ddb, TABLES)

    with pytest.raises(DatabaseUnavailableError) as exc_info:
        create_app(app_env="production")
    assert "missing_slot_locks_table" in str(exc_info.value)


def test_proxyfix_and_insecure_http_cookie_toggle(monkeypatch):
    from flask import request as flask_request

    from app.config import get_config_class

    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("SECRET_KEY", "super-strong-prod-secret-value-123456")
    monkeypatch.setenv("AWS_REGION", "ap-south-1")
    monkeypatch.setenv("DDB_USERS_TABLE", TABLES.users)
    monkeypatch.setenv("DDB_PHOTOGRAPHERS_TABLE", TABLES.photographers)
    monkeypatch.setenv("DDB_AVAILABILITY_TABLE", TABLES.availability)
    monkeypatch.setenv("DDB_BOOKINGS_TABLE", TABLES.bookings)
    monkeypatch.setenv("DDB_SLOT_LOCKS_TABLE", TABLES.slot_locks)
    monkeypatch.setenv(
        "SNS_TOPIC_ARN",
        "arn:aws:sns:ap-south-1:123456789012:capturemoments-notifications",
    )
    monkeypatch.delenv("ALLOW_INSECURE_HTTP_COOKIES", raising=False)
    assert get_config_class("production").SESSION_COOKIE_SECURE is True

    monkeypatch.setenv("ALLOW_INSECURE_HTTP_COOKIES", "1")
    assert get_config_class("production").SESSION_COOKIE_SECURE is False

    # Verify ProxyFix resolves Nginx X-Forwarded-* headers
    monkeypatch.setenv("APP_ENV", "testing")
    monkeypatch.delenv("ALLOW_INSECURE_HTTP_COOKIES", raising=False)
    local_app = create_app(app_env="testing")

    @local_app.route("/_proxy-test")
    def _proxy_test():
        return {"ip": flask_request.remote_addr, "scheme": flask_request.scheme}

    resp = local_app.test_client().get(
        "/_proxy-test",
        headers={"X-Forwarded-For": "203.0.113.45", "X-Forwarded-Proto": "https"},
    )
    assert resp.status_code == 200
    assert resp.get_json() == {"ip": "203.0.113.45", "scheme": "https"}


@mock_aws
def test_verify_aws_setup_script_checks_sts_tables_and_sns(monkeypatch):
    from scripts.verify_aws_setup import main as verify_main

    monkeypatch.setenv("AWS_REGION", "ap-south-1")
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    monkeypatch.setenv("DDB_USERS_TABLE", TABLES.users)
    monkeypatch.setenv("DDB_PHOTOGRAPHERS_TABLE", TABLES.photographers)
    monkeypatch.setenv("DDB_AVAILABILITY_TABLE", TABLES.availability)
    monkeypatch.setenv("DDB_BOOKINGS_TABLE", TABLES.bookings)
    monkeypatch.setenv("DDB_SLOT_LOCKS_TABLE", TABLES.slot_locks)

    ddb = boto3.client("dynamodb", region_name="ap-south-1")
    create_dynamodb_tables(ddb, TABLES)

    sns = boto3.client("sns", region_name="ap-south-1")
    topic_arn = sns.create_topic(Name="capturemoments-notifications")["TopicArn"]
    monkeypatch.setenv("SNS_TOPIC_ARN", topic_arn)

    assert verify_main() == 0
