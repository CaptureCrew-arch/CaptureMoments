import json
import logging
import sys
from datetime import datetime, timezone
from typing import Any

# Sensitive keys that must NEVER appear in application or CloudWatch logs.
FORBIDDEN_LOG_KEYS = frozenset(
    {
        "password",
        "password_hash",
        "token",
        "secret",
        "secret_key",
        "email",
        "phone",
        "phone_number",
        "authorization",
        "cookie",
        "aws_access_key_id",
        "aws_secret_access_key",
        "aws_session_token",
    }
)


def sanitize_log_fields(fields: dict[str, Any]) -> dict[str, Any]:
    """Strip or redact sensitive PII/secret fields so only safe IDs and metadata are logged."""
    clean: dict[str, Any] = {}
    for key, value in fields.items():
        lowered = key.strip().lower()
        if lowered in FORBIDDEN_LOG_KEYS or any(
            bad in lowered for bad in ("password", "secret", "token", "email", "phone")
        ):
            continue
        clean[key] = value
    return clean


class StructuredEventLogger:
    """Emits structured JSON logs to stdout (for CloudWatch Agent) and optionally CloudWatch Logs."""

    def __init__(self, app_env: str = "local", log_group: str = "", log_stream: str = ""):
        self.app_env = app_env
        self.log_group = log_group
        self.log_stream = log_stream
        self._logger = logging.getLogger("capturemoments.structured")
        self._logger.setLevel(logging.INFO)
        if not self._logger.handlers:
            handler = logging.StreamHandler(sys.stdout)
            handler.setFormatter(logging.Formatter("%(message)s"))
            self._logger.addHandler(handler)
            self._logger.propagate = False

    def log_event(self, event: str, level: str = "INFO", **fields: Any) -> dict[str, Any]:
        """Build, sanitize, and emit a single-line JSON log entry."""
        payload = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "level": level.upper(),
            "env": self.app_env,
            "event": event,
            **sanitize_log_fields(fields),
        }
        serialized = json.dumps(payload, default=str)
        log_method = getattr(self._logger, level.lower(), self._logger.info)
        log_method(serialized)
        return payload
