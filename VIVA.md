# CaptureMoments — Viva Preparation Guide (20 Questions & Answers)

1. **Why did you separate Blueprints, Services, and Repositories instead of putting Boto3 calls inside Flask routes?**  
   Separating layers keeps HTTP handling (Blueprints), business rules (Services), and database access (Repositories) independent. Because Services talk only to an abstract repository interface, the exact same business logic runs offline with `LocalStore` (`APP_ENV=local`) and in the cloud with `DynamoDBRepository` (`APP_ENV=production`) without changing route or service code.

2. **Why did you choose Amazon DynamoDB instead of RDS/MySQL for this project?**  
   DynamoDB is serverless, scales on-demand with zero database server patching, integrates natively with EC2 IAM Instance Roles (no DB passwords to manage), and provides single-digit millisecond lookups by partition/sort key plus atomic `TransactWriteItems`.

3. **How do you prevent double-booking when two customers try to book the same photographer slot at the exact same moment?**  
   Booking creation uses a single DynamoDB `TransactWriteItems` call that writes both the `Bookings` item and a `SlotLocks` item keyed by `<photographer_id>#<date>#<time_slot>` with `ConditionExpression="attribute_not_exists(lock_key)"`. Only the first request succeeds; the second fails atomically with `ConditionalCheckFailed` (`SlotConflictError`).

4. **What happens to the slot lock when a photographer rejects or a customer cancels a booking?**  
   `transition_status()` runs a single atomic `TransactWriteItems` that updates the booking status (with a condition checking the expected current status) AND deletes the `SlotLocks` item in the same transaction, immediately freeing that slot for other customers.

5. **How is email uniqueness enforced in DynamoDB if `email` is only a GSI and GSIs do not enforce uniqueness?**  
   DynamoDB GSIs are eventually consistent and allow duplicates. To enforce strict uniqueness, `create_user()` runs a `TransactWriteItems` that writes both the user record (`user_id = UUID`) and a sentinel item (`user_id = "EMAIL#<lowercase_email>"`) with `ConditionExpression="attribute_not_exists(user_id)"`.

6. **Why do you store prices as `Decimal` instead of Python `float`?**  
   Boto3's DynamoDB client rejects Python `float` values to avoid binary floating-point rounding bugs in financial data. Using `Decimal` preserves exact currency precision end-to-end.

7. **How do you prevent a user from tampering with the booking price in browser DevTools?**  
   The booking form never trusts any price sent from the browser. `BookingService.create_booking()` always reads `price_per_hour` directly from the `Photographers` record on the server before writing the booking.

8. **Why does your application store timestamps in UTC ISO-8601 while keeping session dates in the photographer's local timezone?**  
   Audit timestamps (`created_at`, `updated_at`) in UTC ensure unambiguous ordering across servers and regions, whereas a photography shoot happens in the photographer's physical city timezone (`Asia/Kolkata`, etc.), so past-date validation and cancellation cutoffs must evaluate against the photographer's local clock (`zoneinfo`).

9. **Why did you avoid `Scan` in public routes, and where is `Scan` still used?**  
   `Scan` reads every item in a table, which is slow and costly as tables grow. Public routes use `Query` on PKs or GSIs (`approval-status-index`, `email-index`, `customer-bookings-index`, `photographer-bookings-index`). `Scan` is used only in low-traffic Admin oversight lists and is explicitly documented.

10. **What is the role of the `APP_ENV=production` startup check?**  
    In production, `create_app()` validates mandatory env vars and runs `describe_table` against DynamoDB. If AWS is unreachable or misconfigured, it raises `DatabaseUnavailableError` and fails loudly rather than silently falling back to an empty local in-memory store.

11. **Why do you use an EC2 IAM Instance Role instead of putting `AWS_ACCESS_KEY_ID` in `.env`?**  
    IAM Instance Roles provide short-lived, auto-rotated temporary credentials via EC2 instance metadata, eliminating the risk of long-lived static keys leaking in `.env` files, logs, or Git history.

12. **How does your least-privilege IAM policy limit blast radius if the server is compromised?**  
    `deploy/iam-policy.json` restricts DynamoDB actions (`GetItem`, `PutItem`, `UpdateItem`, `DeleteItem`, `Query`, `Scan`, `DescribeTable`, `ConditionCheckItem`) to only the 5 named tables and their indexes, allows `sns:Publish` only on the single notification topic ARN, and restricts CloudWatch Logs to `/capturemoments/*`.

13. **What is the limitation of using Amazon SNS for customer/photographer emails?**  
    SNS email subscriptions require each recipient to be subscribed to the topic (with a `FilterPolicy` on `recipient_id`) and manually click AWS's confirmation link before receiving emails. In a real commercial rollout, **Amazon SES** should replace SNS email subscriptions for direct, unconfirmed-recipient transactional emails.

14. **Why do you send SNS notifications *after* the DynamoDB booking write, and what if SNS fails?**  
    Sending after the commit guarantees we never notify someone about a booking that failed to save. If SNS throws an exception, `BookingService` logs `sns_publish_failed` to CloudWatch, keeps the valid booking in DynamoDB, and shows the user a gentle warning message.

15. **How does CloudWatch logging protect user privacy (PII) and secrets?**  
    `StructuredEventLogger` runs every log dictionary through `sanitize_log_fields()`, stripping fields like `password`, `token`, `secret`, `email`, and `phone` so only opaque UUIDs and event metadata are logged in JSON.

16. **Why can't anyone register as an Admin through the `/auth/register` web page?**  
    Both `RegisterForm` and `AuthService.register_user()` restrict public registration strictly to `("customer", "photographer")`. Admin accounts can only be created from the server CLI via `scripts/seed_data.py` using environment-provided credentials.

17. **How does the booking state machine prevent illegal status changes?**  
    `BookingService.transition_booking()` enforces exact transition rules (`Pending→Confirmed/Rejected`, `Pending/Confirmed→Cancelled` before session start, `Confirmed→Completed` after session date), verifies actor role and ownership (`customer_id` or `photographer_id`), and passes `ConditionExpression="#st = :expected"` to DynamoDB so concurrent updates cannot corrupt state.

18. **Why do you run Flask behind Gunicorn and Nginx instead of `python run.py` in production?**  
    Flask's built-in server is single-process and intended only for local development. Gunicorn provides multi-worker/threaded WSGI execution managed by `systemd`, while Nginx handles TLS/HTTPS termination, static asset caching, security headers, and reverse-proxying.

19. **What is the limitation of `Flask-Limiter` with `memory://` storage under Gunicorn?**  
    Because Gunicorn spawns multiple worker processes (`workers = 2`), each worker maintains its own separate in-memory counter. A client hitting different workers gets roughly `limit × workers` requests; production at scale should back `Flask-Limiter` with Redis.

20. **How did you test AWS DynamoDB and SNS behavior without incurring AWS charges or needing real credentials?**  
    `tests/test_aws_moto.py` uses the `moto` library (`@mock_aws`) to emulate DynamoDB tables, GSIs, `TransactWriteItems`, and SNS publishing locally in memory, allowing full verification of AWS integration logic offline at zero cost.
