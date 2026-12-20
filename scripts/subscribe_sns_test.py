"""Opt-in CLI helper to subscribe a test email to SNS with a recipient_id filter policy."""

import argparse
import json
import os
import sys

import boto3
from dotenv import load_dotenv


def subscribe_recipient(client, topic_arn: str, email: str, user_id: str) -> str:
    """Subscribe an email endpoint filtered to only receive messages for `user_id`."""
    filter_policy = json.dumps({"recipient_id": [user_id]})
    resp = client.subscribe(
        TopicArn=topic_arn,
        Protocol="email",
        Endpoint=email.strip().lower(),
        Attributes={"FilterPolicy": filter_policy},
        ReturnSubscriptionArn=True,
    )
    return resp.get("SubscriptionArn", "pending confirmation")


def main(argv=None) -> int:
    load_dotenv()
    parser = argparse.ArgumentParser(
        description="Subscribe an email to CaptureMoments SNS topic with recipient_id filter."
    )
    parser.add_argument("--email", required=True, help="Recipient email address")
    parser.add_argument("--user-id", required=True, help="User UUID for FilterPolicy")
    parser.add_argument(
        "--confirm",
        action="store_true",
        help="Required flag to perform the AWS SNS subscribe call.",
    )
    args = parser.parse_args(argv)

    topic_arn = os.environ.get("SNS_TOPIC_ARN", "").strip()
    region = os.environ.get("AWS_REGION", "ap-south-1").strip()

    if not args.confirm:
        print("Dry-run only (no AWS calls made). Pass --confirm to subscribe.")
        return 1
    if not topic_arn:
        print("Error: SNS_TOPIC_ARN environment variable is required.", file=sys.stderr)
        return 1

    client = boto3.client("sns", region_name=region)
    arn = subscribe_recipient(client, topic_arn, args.email, args.user_id)
    print(f"Subscription created ({arn}). Recipient must click 'Confirm subscription' in email.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
