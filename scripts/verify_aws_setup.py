"""Read-only pre-flight check for EC2/production AWS IAM, DynamoDB tables, and SNS topic."""

import os
import sys

import boto3
from botocore.exceptions import BotoCoreError, ClientError
from dotenv import load_dotenv


def verify_aws_resources(
    region: str,
    table_names: list[str],
    topic_arn: str,
    sts_client=None,
    ddb_client=None,
    sns_client=None,
) -> dict:
    """Verify STS caller identity, DynamoDB tables, and SNS topic without creating resources."""
    sts = sts_client or boto3.client("sts", region_name=region)
    ddb = ddb_client or boto3.client("dynamodb", region_name=region)
    sns = sns_client or boto3.client("sns", region_name=region)

    identity = sts.get_caller_identity()
    account_id = identity.get("Account", "unknown")

    table_statuses: dict[str, str] = {}
    for tbl in table_names:
        desc = ddb.describe_table(TableName=tbl)
        table_statuses[tbl] = desc["Table"]["TableStatus"]

    topic_attrs = sns.get_topic_attributes(TopicArn=topic_arn)
    return {
        "account_id": account_id,
        "tables": table_statuses,
        "sns_subscriptions_confirmed": topic_attrs.get("Attributes", {}).get(
            "SubscriptionsConfirmed", "0"
        ),
        "sns_subscriptions_pending": topic_attrs.get("Attributes", {}).get(
            "SubscriptionsPending", "0"
        ),
    }


def main() -> int:
    load_dotenv()
    region = os.environ.get("AWS_REGION", "").strip()
    topic_arn = os.environ.get("SNS_TOPIC_ARN", "").strip()
    tables = [
        os.environ.get("DDB_USERS_TABLE", "capturemoments_users").strip(),
        os.environ.get("DDB_PHOTOGRAPHERS_TABLE", "capturemoments_photographers").strip(),
        os.environ.get("DDB_AVAILABILITY_TABLE", "capturemoments_availability").strip(),
        os.environ.get("DDB_BOOKINGS_TABLE", "capturemoments_bookings").strip(),
        os.environ.get("DDB_SLOT_LOCKS_TABLE", "capturemoments_slot_locks").strip(),
    ]

    if not region or not topic_arn:
        print("Error: AWS_REGION and SNS_TOPIC_ARN must be set in .env or environment.", file=sys.stderr)
        return 1

    try:
        summary = verify_aws_resources(region, tables, topic_arn)
    except (ClientError, BotoCoreError) as exc:
        print(f"AWS pre-flight check FAILED: {exc}", file=sys.stderr)
        return 1

    print(f"AWS STS Account OK: {summary['account_id']} (region={region})")
    for tbl, status in summary["tables"].items():
        print(f"  DynamoDB table OK: {tbl} ({status})")
    print(
        f"  SNS topic OK: confirmed={summary['sns_subscriptions_confirmed']}, "
        f"pending={summary['sns_subscriptions_pending']}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
