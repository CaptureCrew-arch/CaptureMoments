from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any

import boto3
from botocore.exceptions import BotoCoreError, ClientError

from app.aws.cloudwatch import StructuredEventLogger


@dataclass
class NotificationResult:
    delivered: bool
    warning_message: str = ""


class NotificationPublisher(ABC):
    """Abstract publisher for booking lifecycle notifications."""

    @abstractmethod
    def notify_booking_event(
        self,
        event_type: str,
        recipient_id: str,
        recipient_role: str,
        booking_id: str,
        summary_message: str,
    ) -> NotificationResult:
        """Send a booking notification to a single recipient via recipient_id attribute."""


class LocalNotificationPublisher(NotificationPublisher):
    """In-memory notification stub for APP_ENV=local and tests."""

    def __init__(self, logger: StructuredEventLogger):
        self.logger = logger
        self.sent_events: list[dict[str, Any]] = []

    def notify_booking_event(
        self,
        event_type: str,
        recipient_id: str,
        recipient_role: str,
        booking_id: str,
        summary_message: str,
    ) -> NotificationResult:
        record = {
            "event_type": event_type,
            "recipient_id": recipient_id,
            "recipient_role": recipient_role,
            "booking_id": booking_id,
            "summary": summary_message,
        }
        self.sent_events.append(record)
        self.logger.log_event(
            "local_notification_recorded",
            event_type=event_type,
            recipient_id=recipient_id,
            booking_id=booking_id,
        )
        return NotificationResult(delivered=True)


class SNSNotificationPublisher(NotificationPublisher):
    """Real Amazon SNS publisher using one topic and recipient_id subscription filter attributes."""

    def __init__(
        self,
        topic_arn: str,
        region_name: str,
        logger: StructuredEventLogger,
        client=None,
    ):
        self.topic_arn = topic_arn
        self.logger = logger
        self.client = client or boto3.client("sns", region_name=region_name)

    def notify_booking_event(
        self,
        event_type: str,
        recipient_id: str,
        recipient_role: str,
        booking_id: str,
        summary_message: str,
    ) -> NotificationResult:
        subject_map = {
            "booking_requested": "CaptureMoments: New Booking Request",
            "booking_confirmed": "CaptureMoments: Booking Confirmed",
            "booking_rejected": "CaptureMoments: Booking Request Declined",
            "booking_cancelled": "CaptureMoments: Booking Cancelled",
        }
        subject = subject_map.get(event_type, "CaptureMoments Notification")

        try:
            self.client.publish(
                TopicArn=self.topic_arn,
                Subject=subject[:100],
                Message=summary_message,
                MessageAttributes={
                    "recipient_id": {
                        "DataType": "String",
                        "StringValue": recipient_id,
                    },
                    "recipient_role": {
                        "DataType": "String",
                        "StringValue": recipient_role,
                    },
                    "event_type": {
                        "DataType": "String",
                        "StringValue": event_type,
                    },
                },
            )
            self.logger.log_event(
                "sns_notification_sent",
                event_type=event_type,
                recipient_id=recipient_id,
                booking_id=booking_id,
            )
            return NotificationResult(delivered=True)
        except (ClientError, BotoCoreError) as exc:
            self.logger.log_event(
                "sns_publish_failed",
                level="ERROR",
                event_type=event_type,
                recipient_id=recipient_id,
                booking_id=booking_id,
                error_type=type(exc).__name__,
            )
            return NotificationResult(
                delivered=False,
                warning_message="Your booking was saved, but the email notification could not be sent right now.",
            )
