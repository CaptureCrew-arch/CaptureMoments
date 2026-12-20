import os
from datetime import timedelta

from dotenv import load_dotenv


class Config:
    """Base application configuration."""

    # Cookie security defaults (production hardens Secure=True below)
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    REMEMBER_COOKIE_HTTPONLY = True
    REMEMBER_COOKIE_SAMESITE = "Lax"
    PERMANENT_SESSION_LIFETIME = timedelta(hours=8)

    # WTF CSRF
    WTF_CSRF_ENABLED = True
    WTF_CSRF_TIME_LIMIT = 3600

    # Rate limiting: in-memory storage is per-Gunicorn-worker; see README/VIVA for limitation.
    RATELIMIT_HEADERS_ENABLED = True


def _build_env_settings() -> dict:
    """Read environment variables dynamically after dotenv has been loaded."""
    return {
        "APP_ENV": os.environ.get("APP_ENV", "local").strip().lower(),
        "SECRET_KEY": os.environ.get("SECRET_KEY", "dev-local-only-change-in-production"),
        "RATELIMIT_STORAGE_URI": os.environ.get("RATELIMIT_STORAGE_URI", "memory://"),
        "AWS_REGION": os.environ.get("AWS_REGION", "ap-south-1"),
        "DDB_USERS_TABLE": os.environ.get("DDB_USERS_TABLE", "capturemoments_users"),
        "DDB_PHOTOGRAPHERS_TABLE": os.environ.get(
            "DDB_PHOTOGRAPHERS_TABLE", "capturemoments_photographers"
        ),
        "DDB_AVAILABILITY_TABLE": os.environ.get(
            "DDB_AVAILABILITY_TABLE", "capturemoments_availability"
        ),
        "DDB_BOOKINGS_TABLE": os.environ.get("DDB_BOOKINGS_TABLE", "capturemoments_bookings"),
        "DDB_SLOT_LOCKS_TABLE": os.environ.get(
            "DDB_SLOT_LOCKS_TABLE", "capturemoments_slot_locks"
        ),
        "SNS_TOPIC_ARN": os.environ.get("SNS_TOPIC_ARN", ""),
        "CLOUDWATCH_LOG_GROUP": os.environ.get("CLOUDWATCH_LOG_GROUP", "/capturemoments/app"),
        "CLOUDWATCH_LOG_STREAM": os.environ.get("CLOUDWATCH_LOG_STREAM", "ec2-web"),
        "LOCAL_DATA_FILE": os.environ.get("LOCAL_DATA_FILE", "").strip(),
    }


class LocalConfig(Config):
    """Local development configuration using the isolated local repository."""

    APP_ENV = "local"
    # Relaxed ONLY when APP_ENV=local so local HTTP (http://127.0.0.1) works without TLS.
    SESSION_COOKIE_SECURE = False
    REMEMBER_COOKIE_SECURE = False


class TestingConfig(Config):
    """Pytest configuration with CSRF enabled and fast isolated in-memory store."""

    TESTING = True
    APP_ENV = "local"
    SECRET_KEY = "test-secret-key-not-for-production"
    # Relaxed ONLY for local/test HTTP client compatibility.
    SESSION_COOKIE_SECURE = False
    REMEMBER_COOKIE_SECURE = False
    WTF_CSRF_ENABLED = True
    RATELIMIT_ENABLED = True
    LOCAL_DATA_FILE = ""


class ProductionConfig(Config):
    """Production configuration requiring HTTPS cookies and real AWS resources."""

    APP_ENV = "production"
    SESSION_COOKIE_SECURE = True
    REMEMBER_COOKIE_SECURE = True

    @classmethod
    def validate(cls) -> None:
        """Fail loudly if mandatory production configuration is missing."""
        secret = os.environ.get("SECRET_KEY", "")
        if not secret or secret == "dev-local-only-change-in-production" or "replace-with" in secret:
            raise RuntimeError(
                "SECRET_KEY must be set to a strong secret in production."
            )
        required_vars = [
            "AWS_REGION",
            "DDB_USERS_TABLE",
            "DDB_PHOTOGRAPHERS_TABLE",
            "DDB_AVAILABILITY_TABLE",
            "DDB_BOOKINGS_TABLE",
            "DDB_SLOT_LOCKS_TABLE",
            "SNS_TOPIC_ARN",
        ]
        missing = [name for name in required_vars if not os.environ.get(name, "").strip()]
        if missing:
            raise RuntimeError(
                f"Missing required production environment variables: {', '.join(missing)}"
            )


def get_config_class(app_env: str | None = None):
    """Load .env first and resolve configuration dynamically without silent fallbacks."""
    load_dotenv()
    env_values = _build_env_settings()
    env = (app_env or env_values["APP_ENV"] or "local").strip().lower()

    if env == "production":
        ProductionConfig.validate()
        base = ProductionConfig
    elif env == "testing":
        base = TestingConfig
    elif env == "local":
        base = LocalConfig
        # Persist local users/bookings across server restarts unless explicitly disabled.
        if not env_values["LOCAL_DATA_FILE"]:
            env_values["LOCAL_DATA_FILE"] = "local_data.json"
    else:
        raise RuntimeError(
            f"Unsupported APP_ENV '{env}'. Expected 'local', 'testing', or 'production'."
        )

    class ResolvedConfig(base):
        pass

    for key, val in env_values.items():
        if env == "testing" and key in ("SECRET_KEY", "LOCAL_DATA_FILE"):
            continue
        setattr(ResolvedConfig, key, val)

    # Default Secure=True in production. Only relax if explicitly set for a plain-HTTP EC2 IP demo.
    if env == "production" and os.environ.get("ALLOW_INSECURE_HTTP_COOKIES", "").strip() == "1":
        ResolvedConfig.SESSION_COOKIE_SECURE = False
        ResolvedConfig.REMEMBER_COOKIE_SECURE = False

    ResolvedConfig.APP_ENV = "local" if env == "testing" else env
    return ResolvedConfig
