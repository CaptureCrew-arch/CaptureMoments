"""Opt-in CLI helper to create the 5 on-demand CaptureMoments DynamoDB tables in AWS."""

import argparse
import os
import sys
from pathlib import Path

import boto3
from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.repositories.dynamodb_repo import DynamoTableNames, create_dynamodb_tables


def ensure_tables(client, table_names: DynamoTableNames) -> list[str]:
    """Create all 5 tables idempotently (skipping any table that already exists)."""
    return create_dynamodb_tables(client, table_names)


def main(argv=None) -> int:
    load_dotenv()
    parser = argparse.ArgumentParser(
        description="Create CaptureMoments DynamoDB tables (PAY_PER_REQUEST)."
    )
    parser.add_argument(
        "--confirm",
        action="store_true",
        help="Required flag to confirm creating cloud DynamoDB tables.",
    )
    args = parser.parse_args(argv)

    region = os.environ.get("AWS_REGION", "ap-south-1")
    table_names = DynamoTableNames(
        users=os.environ.get("DDB_USERS_TABLE", "capturemoments_users"),
        photographers=os.environ.get(
            "DDB_PHOTOGRAPHERS_TABLE", "capturemoments_photographers"
        ),
        availability=os.environ.get(
            "DDB_AVAILABILITY_TABLE", "capturemoments_availability"
        ),
        bookings=os.environ.get("DDB_BOOKINGS_TABLE", "capturemoments_bookings"),
        slot_locks=os.environ.get("DDB_SLOT_LOCKS_TABLE", "capturemoments_slot_locks"),
    )

    if not args.confirm:
        print("Dry-run only (no AWS calls made). Re-run with --confirm to create tables:")
        for val in (
            table_names.users,
            table_names.photographers,
            table_names.availability,
            table_names.bookings,
            table_names.slot_locks,
        ):
            print(f"  - {val} (region={region})")
        return 1

    client = boto3.client("dynamodb", region_name=region)
    created = ensure_tables(client, table_names)
    if created:
        print(f"Created DynamoDB tables in {region}: {', '.join(created)}")
    else:
        print(f"All CaptureMoments DynamoDB tables already exist in {region}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
