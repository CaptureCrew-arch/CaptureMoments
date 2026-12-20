# CaptureMoments — AWS-Powered Photographer Booking Platform

**Developed by Capture C Crew**

CaptureMoments is a full-stack photography booking web application built with **Python 3.12**, **Flask**, **Bootstrap 5**, and **AWS (EC2, DynamoDB, SNS, IAM, CloudWatch)**. It supports customer discovery by category, atomic double-booking prevention, server-side pricing, role-based dashboards (Customer, Photographer, Admin), password management, profile editing, and an isolated local mode (`APP_ENV=local`) for offline demonstration and testing.

---

## 1. Problem Statement & Objectives

### Problem Statement
Independent photographers and clients often rely on manual chat messages or spreadsheets to coordinate availability, pricing, and session status—leading to double-bookings, inconsistent pricing, and lack of approval/oversight controls.

### Objectives
1. Provide a clean, responsive portfolio-style marketplace to discover and filter verified photographers by specialization, city, hourly budget, and open dates.
2. Prevent double-bookings deterministically using atomic database transactions (`TransactWriteItems` + slot locks).
3. Enforce server-side security: CSRF protection, hashed passwords, strict role-based access control, ownership checks, rate-limited auth routes, and server-sourced booking prices.
4. Separate business rules from storage so `APP_ENV=local` runs offline with seed data while `APP_ENV=production` connects strictly to real AWS services via an EC2 IAM Instance Role (failing loudly if AWS is unreachable).

---

## 2. Features

1. **Home Page**: Hero showcase (*"Capture Your Moments, Preserve Your Memories."*), **Explore Photographers** CTA, 8 category image cards (*Birthday, Wedding, Pre-Wedding, Maternity, Graduation, Event, Portrait, Family*), featured approved photographers, 5-step *How It Works*, *Why Choose CaptureMoments?*, clearly labelled **Sample** testimonials, and **Capture C Crew** branding.
2. **Authentication, Password Management & RBAC**: Register (Customer or Photographer—photographers start as `pending` until Admin approval), sign in, sign out, **Change Password** in Account Settings, **Forgot / Reset Password** (time-limited single-use tokens), Werkzeug password hashing, Flask-Login sessions, and rate-limited `POST` auth endpoints. Admin accounts are seeded only via CLI (`scripts/seed_data.py`), never via web registration.
3. **Photographer Directory & Filters**: Filter approved photographers by category (including multi-category photographers), city/location, hourly price range (`min_price`/`max_price`), and available date, with portfolio previews and session-based Favorites.
4. **Photographer Profile, Portfolio & Packages**: Displays bio, specialties, years of experience, hourly rate, local timezone, local portfolio gallery images, sample package estimates derived from the hourly rate, and open (unlocked) date/time slots.
5. **Two-Step Booking Engine**: Select category, open date/slot, event location, and notes → Review screen showing server-verified rate → Submit (atomic slot lock) → Confirmation page.
   - **State Machine**: `Pending → Confirmed/Rejected` (owner photographer or admin), `Pending/Confirmed → Cancelled` (owner customer before session start), `Confirmed → Completed` (owner photographer or admin after session date). All invalid transitions or unauthorized attempts are blocked server-side.
6. **Customer & Photographer Dashboards + Sidebar Navigation**: Responsive dark-navy sidebar (desktop + `< 992px` offcanvas) and circular profile dropdown with role-protected Dashboard, My Bookings, Favorites (session-only), Notifications, Edit Profile, and Settings pages.
7. **Admin Console**: Platform statistics, review/approve/reject/deactivate photographers, activate/deactivate customers, and oversee all bookings.

---

## 3. Architecture

### How Browser, Flask, and AWS Communicate
- **Browser (HTML5 / CSS3 / JS / Bootstrap 5)** renders templates and submits CSRF-protected forms. It never talks to AWS directly and never supplies booking prices or sees private user emails.
- **Nginx + Gunicorn** handle incoming HTTP/HTTPS traffic on EC2 and pass requests to the Flask application factory (`app/__init__.py`).
- **Blueprints (`app/blueprints/`)** handle HTTP routing, `@login_required` / `@role_required`, and WTForms validation (`app/forms/`).
- **Services (`app/services/`)** enforce business rules (state machine, date/slot validation, server-side price lookup, ownership checks). Services **never** import `boto3`.
- **Repository Interface (`app/repositories/base.py`)** swaps cleanly between:
  - `local_repo.py` (`APP_ENV=local`): thread-safe in-memory / JSON-backed store with seed data.
  - `dynamodb_repo.py` (`APP_ENV=production`): real `boto3` DynamoDB client using EC2 IAM role credentials.
- **AWS Integrations (`app/aws/`)**: `sns.py` publishes notifications after a booking transaction commits; `cloudwatch.py` emits sanitized structured JSON logs (IDs only—never passwords, secrets, tokens, emails, or phone numbers).

```mermaid
flowchart LR
    B["Browser (HTML5 / Bootstrap 5)"] -->|HTTPS + CSRF Forms| N["Nginx Reverse Proxy (EC2)"]
    N -->|Proxy 127.0.0.1:8000| G["Gunicorn + Flask App Factory"]
    subgraph Flask["Flask Modular App"]
        BP["Blueprints (main, auth, photographers, bookings, dashboards)"]
        SVC["Services (Auth, Photographer, Booking State Machine)"]
        REPO["Repository Interface"]
        BP --> SVC --> REPO
    end
    G --> Flask
    REPO -->|"APP_ENV=local"| LOC["Local In-Memory Store + Seed Data"]
    REPO -->|"APP_ENV=production"| DDB["Amazon DynamoDB (5 Tables + TransactWriteItems)"]
    SVC -->|"Post-Commit Only"| SNS["Amazon SNS (1 Topic + recipient_id Filter)"]
    Flask -->|"Structured JSON (IDs only)"| CW["Amazon CloudWatch Logs"]
    IAM["EC2 IAM Instance Role"] -.->|"Temporary Credentials"| DDB
    IAM -.-> SNS
    IAM -.-> CW
```

---

## 4. Tech Stack & Folder Structure

- **Backend**: Python 3.12, Flask 3.1, Flask-Login, Flask-WTF, WTForms, Flask-Limiter, Werkzeug, Boto3, Gunicorn, `tzdata`
- **Frontend**: HTML5, CSS3, Bootstrap 5.3, Vanilla JS
- **AWS**: EC2, DynamoDB (On-Demand), SNS, IAM Instance Role, CloudWatch Logs
- **Testing**: `pytest`, `moto[dynamodb,sns]`

```text
capture moment/
├── app/
│   ├── __init__.py                 # App factory, DI wiring, error pages, security headers
│   ├── config.py                   # Local / Testing / Production configs (prod fails loudly)
│   ├── extensions.py               # LoginManager, CSRFProtect, Limiter
│   ├── aws/
│   │   ├── cloudwatch.py           # Sanitized structured JSON logger (no PII/secrets)
│   │   └── sns.py                  # NotificationPublisher, Local stub, SNSNotificationPublisher
│   ├── blueprints/                 # main, auth, photographers, bookings, customer, photographer_dashboard, admin
│   ├── forms/                      # Flask-WTF forms & validators
│   ├── models/                     # Domain dataclasses, constants, FlaskUser
│   ├── repositories/               # base.py, local_repo.py, dynamodb_repo.py
│   ├── services/                   # auth_service.py, photographer_service.py, booking_service.py
│   ├── static/                     # css/style.css, js/main.js, images/ (royalty-free local files)
│   └── templates/                  # base, main, auth, photographers, bookings, dashboards, errors
├── deploy/
│   ├── iam-policy.json             # Least-privilege IAM policy scoped to exact table/topic ARNs
│   ├── capturemoments.service      # systemd service for Gunicorn
│   ├── nginx-capturemoments.conf   # Nginx reverse proxy config
│   └── cloudwatch-agent-config.json
├── scripts/
│   ├── create_tables.py            # Opt-in DynamoDB table creation (--confirm)
│   ├── seed_data.py                # Env-driven Admin seed + sample local photographers/slots
│   ├── subscribe_sns_test.py       # Opt-in SNS email subscription helper (--confirm)
│   └── verify_aws_setup.py         # Read-only STS/DynamoDB/SNS pre-flight check
├── tests/                          # 46 pytest tests (auth, photographers, bookings, UI, moto AWS)
├── gunicorn.conf.py
├── requirements.txt
├── .env.example
├── .gitignore
├── run.py
├── README.md
└── VIVA.md
```

---

## 5. Local Installation & Running

### Prerequisites
- Python 3.11+ (tested on Python 3.12.10)

### Setup (Windows PowerShell)
```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
```

Set at minimum in `.env` for local runs:
```env
APP_ENV=local
SECRET_KEY=local-dev-secret-change-me
ADMIN_EMAIL=admin@example.com
ADMIN_PASSWORD=AdminDemoPassword123!
```

Seed admin + demo data (optional if using `LOCAL_DATA_FILE=local_data.json`, and `run.py` also auto-seeds in-memory sample data when `APP_ENV=local`):
```powershell
python scripts/seed_data.py
python run.py
```
Open `http://127.0.0.1:5000`.

### Demo Accounts (Local Mode Only)
- **Customer**: `customer@example.com` / `CustomerPass123!`
- **Photographer (Approved)**: `ananya.rao@example.com` / `DemoPass123!`
- **Admin**: Configured via `ADMIN_EMAIL` / `ADMIN_PASSWORD` and seeded with `python scripts/seed_data.py`

---

## 6. DynamoDB Schema Design

All IDs are UUIDv4 strings. Timestamps are stored in UTC ISO-8601 (`created_at`, `updated_at`). Session dates/times use the photographer's local IANA timezone (`photographer_timezone`). Monetary amounts are stored as `Decimal` (Boto3 rejects Python `float`).

| Table | PK | SK | GSIs | Key Attributes & Access Patterns |
| :--- | :--- | :--- | :--- | :--- |
| `capturemoments_users` | `user_id` (S) | — | `email-index` (PK: `email`) | `user_id`, `email`, `password_hash`, `name`, `role`, `is_active`, `created_at`.<br>**Email uniqueness**: Registration runs `TransactWriteItems` inserting both the user item and a sentinel item `user_id = "EMAIL#<lowercase_email>"` with `ConditionExpression="attribute_not_exists(user_id)"`. |
| `capturemoments_photographers` | `photographer_id` (S) | — | `approval-status-index` (`approval_status`, `created_at`)<br>`category-index` (`primary_category`, `created_at`)<br>`location-index` (`location_normalized`, `created_at`) | `photographer_id`, `name`, `primary_category`, `categories`, `location`, `location_normalized`, `bio`, `experience_years`, `price_per_hour` (`Decimal`), `timezone`, `profile_image`, `portfolio_images`, `approval_status`, `sample_rating` (`Decimal`), `created_at`.<br>Public listings query `approval-status-index` (`approved`) instead of scanning. |
| `capturemoments_availability` | `photographer_id` (S) | `slot_key` (`<YYYY-MM-DD>#<time_slot>`) | — | `photographer_id`, `slot_key`, `date`, `time_slot`, `timezone`, `is_available`, `updated_at`.<br>Queries slots for a photographer (optionally `begins_with(slot_key, date#)`). |
| `capturemoments_bookings` | `booking_id` (S) | — | `customer-bookings-index` (`customer_id`, `created_at`)<br>`photographer-bookings-index` (`photographer_id`, `session_date`) | `booking_id`, `customer_id`, `photographer_id`, `category`, `session_date`, `time_slot`, `photographer_timezone`, `event_location`, `requirements`, `price` (`Decimal`), `status`, `created_at`, `updated_at`. |
| `capturemoments_slot_locks` | `lock_key` (`<photographer_id>#<date>#<time_slot>`) | — | — | `lock_key`, `booking_id`, `photographer_id`, `date`, `time_slot`, `created_at`.<br>Written in the same `TransactWriteItems` as booking creation (`attribute_not_exists(lock_key)`). Deleted in the same transaction when Rejecting or Cancelling. |

> **Note on Scans**: Public user flows never scan tables. Admin oversight views (`list_users`, `list_all` bookings, unfiltered `list_photographers`) use `Scan` on small tables and are explicitly documented in `app/repositories/dynamodb_repo.py`.

---

## 7. SNS Notifications & CloudWatch Logging

### SNS Notifications (`app/aws/sns.py`)
- **Single Topic Design**: Uses one SNS topic (`SNS_TOPIC_ARN`). Each publish sets `MessageAttributes` (`recipient_id`, `recipient_role`, `event_type`).
- **Reality Check**: Amazon SNS email delivery requires each recipient's email address to be subscribed to the topic with a `FilterPolicy` matching `{"recipient_id": ["<user_id>"]}` **and the recipient must click the AWS confirmation link in their inbox**. Until confirmed, AWS SNS drops/skips delivery to that endpoint. For large-scale transactional emails without manual subscription confirmation, **Amazon SES** is the recommended production alternative.
- **Failure Resilience**: Notifications run strictly *after* the DynamoDB transaction succeeds. If SNS fails, the error is logged to CloudWatch, the booking stays valid, and the user sees a gentle warning banner.

### CloudWatch Logging (`app/aws/cloudwatch.py`)
- Logs single-line structured JSON for `app_started`, `auth_login_failed`, `auth_user_registered`, `booking_created`, `booking_conflict`, `booking_status_changed`, `dynamodb_operation_failed`, `sns_publish_failed`, and `unexpected_error`.
- **PII/Secret Guard**: `sanitize_log_fields()` strips keys matching `password`, `secret`, `token`, `email`, or `phone` so only safe UUIDs and status metadata are emitted.
- **Log Shipping**: Gunicorn writes stdout JSON to `/var/log/capturemoments/app.log` via `systemd`, and the **AWS CloudWatch Agent** (`deploy/cloudwatch-agent-config.json`) ships those logs to `/capturemoments/app` (alternatively, `watchtower` can stream Python logs directly over the CloudWatch Logs API using the same IAM permissions).

---

## 8. AWS Deployment Guide (EC2 + IAM + DynamoDB + SNS + Nginx)

> **Important**: No AWS resources are created automatically by this repository. Follow these steps manually when ready to deploy.

### Step 1: Create DynamoDB Tables (On-Demand Billing)
Run via AWS CLI (replace `ap-south-1` with your region) or use `create_dynamodb_tables()` in `app/repositories/dynamodb_repo.py`:
- Create `capturemoments_users`, `capturemoments_photographers`, `capturemoments_availability`, `capturemoments_bookings`, and `capturemoments_slot_locks` with `BillingMode=PAY_PER_REQUEST` and the PK/SK/GSIs listed in Section 6.

### Step 2: Create SNS Topic & Test Subscription
```bash
aws sns create-topic --name capturemoments-notifications --region ap-south-1
aws sns subscribe \
  --topic-arn arn:aws:sns:ap-south-1:<ACCOUNT_ID>:capturemoments-notifications \
  --protocol email \
  --notification-endpoint recipient@example.com \
  --attributes '{"FilterPolicy":"{\"recipient_id\":[\"<USER_UUID>\"]}"}'
```
Remind the recipient to click **Confirm subscription** in the email from AWS.

### Step 3: Create IAM Role & Attach to EC2
1. Replace `YOUR_REGION` and `YOUR_ACCOUNT_ID` in `deploy/iam-policy.json`.
2. Create an IAM Policy from `deploy/iam-policy.json` and attach it to a new IAM Role for **EC2**.
3. Attach that IAM Role to your EC2 instance. **Never store `AWS_ACCESS_KEY_ID` or `AWS_SECRET_ACCESS_KEY` on the server.**

### Step 4: EC2 Security Group & HTTPS
- **Inbound Rules**:
  - Port `22` (SSH): **My IP only** (never `0.0.0.0/0`).
  - Port `80` (HTTP): `0.0.0.0/0` (redirect to HTTPS).
  - Port `443` (HTTPS): `0.0.0.0/0` (required so `SESSION_COOKIE_SECURE=True` works in `APP_ENV=production`).
- **HTTPS Recommendation**: Point a domain to the EC2 Elastic IP (or ALB) and run Certbot (`sudo certbot --nginx -d your-domain.example.com`) so TLS terminates cleanly before Nginx proxies to Gunicorn.

### Step 5: Deploy App, Gunicorn, systemd, Nginx, and CloudWatch Agent
```bash
sudo mkdir -p /opt/capturemoments /var/log/capturemoments
sudo chown -R ubuntu:www-data /opt/capturemoments /var/log/capturemoments
# Copy repo to /opt/capturemoments, then:
cd /opt/capturemoments
python3.12 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env  # Edit with APP_ENV=production, strong SECRET_KEY, real ARNs
python scripts/seed_data.py  # Seeds ADMIN_EMAIL / ADMIN_PASSWORD only

sudo cp deploy/capturemoments.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now capturemoments

sudo cp deploy/nginx-capturemoments.conf /etc/nginx/sites-available/capturemoments
sudo ln -s /etc/nginx/sites-available/capturemoments /etc/nginx/sites-enabled/
sudo nginx -t && sudo systemctl reload nginx
```

---

## 9. AWS Cost, Free-Tier Notes & Teardown Checklist

### Resources That Can Incur Charges
1. **Amazon EC2 (`t2.micro` / `t3.micro`)**: Eligible for AWS Free Tier (750 hrs/month for 12 months on new accounts); billed hourly afterward + EBS storage (`gp3`).
2. **Elastic IP (if attached to stopped instance or unused)**: Small hourly charge if unassociated.
3. **Amazon DynamoDB (On-Demand)**: Free Tier includes 25 GB storage + 25 WCU/RCU equivalent; pay-per-request afterward.
4. **Amazon SNS**: First 1,000 email notifications/month are free; small per-100k charge thereafter.
5. **Amazon CloudWatch Logs**: Free Tier includes 5 GB ingestion and 5 GB archiving/month; charges apply above that.
6. **Data Transfer Out**: First 100 GB/month free across AWS services.

### Teardown Checklist (Run After Evaluation / Viva)
- [ ] Terminate the **EC2 instance** and release any **Elastic IP**.
- [ ] Delete the 5 **DynamoDB tables** (`capturemoments_*`).
- [ ] Delete the **SNS topic** and pending subscriptions.
- [ ] Delete the **CloudWatch Log Group** (`/capturemoments/app`).
- [ ] Delete the custom **IAM Role** and **IAM Policy**.
- [ ] Verify **AWS Billing Dashboard** shows zero active running compute instances.

---

## 10. Testing

Run the full suite locally with **zero AWS credentials** (uses local adapter + `moto`):
```powershell
.\.venv\Scripts\python.exe -m pytest -v
```
Tests verify: registration, login/logout, role permissions, admin-only seeding, CSRF protection, rate limiting, photographer filters, locked-slot exclusion, atomic double-booking concurrency, booking state machine transitions, server-side price anti-tampering, ownership checks, SNS failure resilience, `moto` DynamoDB `TransactWriteItems` + GSIs, and CloudWatch PII redaction.

---

## 11. Security Notes, Limitations & Troubleshooting

- **In-Memory Rate Limiting**: `Flask-Limiter` uses `memory://` per Gunicorn worker (`workers = 2` in `gunicorn.conf.py`), meaning each worker counts attempts independently. In multi-worker/multi-instance production, switch `RATELIMIT_STORAGE_URI` to Redis.
- **Session Cookies**: `SESSION_COOKIE_SECURE=True` in `APP_ENV=production` requires HTTPS; accessing production over plain HTTP will prevent login cookies from sticking. Only `APP_ENV=local` relaxes `Secure=False`.
- **`.env` Admin Seeding**: Remove `ADMIN_PASSWORD` from `.env` after running `scripts/seed_data.py` in production.
- **Future Enhancements**: Amazon SES automated email templates, S3 pre-signed portfolio image uploads, Redis-backed rate limiting, and customer review submission backed by DynamoDB.

---

## 12. Image Sources & Licences

All images are stored locally under `app/static/images/` (no hotlinking) and downloaded from **Unsplash** under the **Unsplash License** (free for commercial and non-commercial use, no attribution required):
- `hero-camera.jpg` — `https://images.unsplash.com/photo-1516035069371-29a1b244cc32`
- `photographer-1.jpg` — `https://images.unsplash.com/photo-1554048612-b6a482bc67e5`
- `photographer-2.jpg` — `https://images.unsplash.com/photo-1507003211169-0a1dd7228f2d`
- `photographer-3.jpg` — `https://images.unsplash.com/photo-1573496359142-b8d87734a5a2`
- `photographer-4.jpg` — `https://images.unsplash.com/photo-1500648767791-00dcc994a43e`
- `portfolio-wedding-1.jpg` — `https://images.unsplash.com/photo-1519741497674-611481863552`
- `portfolio-portrait-1.jpg` — `https://images.unsplash.com/photo-1531746020798-e6953c6e8e04`
- `portfolio-event-1.jpg` — `https://images.unsplash.com/photo-1511578314322-379afb476865`
- `portfolio-product-1.jpg` — `https://images.unsplash.com/photo-1523275335684-37898b6baf30`
- `portfolio-fashion-1.jpg` — `https://images.unsplash.com/photo-1509631179647-0177331693ae`
- `portfolio-corporate-1.jpg` — `https://images.unsplash.com/photo-1556761175-5973dc0f32e7`
- `cat-birthday.jpg` — `https://images.unsplash.com/photo-1530103862676-de8c9debad1d`
- `cat-prewedding.jpg` — `https://images.unsplash.com/photo-1522673607200-164d1b6ce486`
- `cat-maternity.jpg` — `https://images.unsplash.com/photo-1544126592-807ade215a0b`
- `cat-graduation.jpg` — `https://images.unsplash.com/photo-1541339907198-e08756dedf3f`
- `cat-family.jpg` — `https://images.unsplash.com/photo-1511895426328-dc8714191300`
