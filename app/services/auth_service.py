import hashlib
import uuid
from decimal import Decimal
from typing import Optional

from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
from werkzeug.security import check_password_hash, generate_password_hash

from app.aws.cloudwatch import StructuredEventLogger
from app.models.domain import (
    ALLOWED_CATEGORIES,
    PUBLIC_REGISTRATION_ROLES,
    PhotographerRecord,
    UserRecord,
)
from app.repositories.base import (
    DuplicateEmailError,
    PhotographerRepository,
    UserRepository,
    ValidationError,
)


class AuthService:
    """Handles registration, password verification, and admin CLI seeding."""

    def __init__(
        self,
        users: UserRepository,
        photographers: PhotographerRepository,
        logger: StructuredEventLogger,
    ):
        self.users = users
        self.photographers = photographers
        self.logger = logger

    def register_user(
        self,
        name: str,
        email: str,
        password: str,
        role: str,
        location: str = "",
        primary_category: str = "Portrait",
        bio: str = "",
        experience_years: int = 1,
        price_per_hour: Decimal = Decimal("1500.00"),
        timezone_name: str = "Asia/Kolkata",
    ) -> UserRecord:
        clean_name = name.strip()
        clean_email = email.strip().lower()
        clean_role = role.strip().lower()

        if len(clean_name) < 2 or len(clean_name) > 80:
            raise ValidationError("Name must be between 2 and 80 characters.")
        if "@" not in clean_email or len(clean_email) > 120:
            raise ValidationError("Please provide a valid email address.")
        if len(password) < 8 or len(password) > 128:
            raise ValidationError("Password must be between 8 and 128 characters.")
        # Security: public registration may ONLY create Customer or Photographer accounts.
        if clean_role not in PUBLIC_REGISTRATION_ROLES:
            self.logger.log_event(
                "auth_registration_blocked",
                level="WARNING",
                reason="disallowed_role",
                attempted_role=clean_role,
            )
            raise ValidationError(
                "Public registration is restricted to customer or photographer accounts."
            )

        if clean_role == "photographer":
            if primary_category not in ALLOWED_CATEGORIES:
                raise ValidationError("Invalid photography category selected.")
            if not location.strip() or len(location.strip()) > 80:
                raise ValidationError("Photographers must provide a valid city/location.")
            if experience_years < 0 or experience_years > 60:
                raise ValidationError("Experience years must be between 0 and 60.")
            if price_per_hour <= Decimal("0") or price_per_hour > Decimal("500000"):
                raise ValidationError("Hourly price must be greater than zero.")

        user_id = str(uuid.uuid4())
        user = UserRecord(
            user_id=user_id,
            email=clean_email,
            password_hash=generate_password_hash(password),
            name=clean_name,
            role=clean_role,
            is_active=True,
        )
        try:
            created = self.users.create_user(user)
        except DuplicateEmailError:
            self.logger.log_event(
                "auth_registration_failed",
                level="WARNING",
                reason="duplicate_email",
            )
            raise

        if clean_role == "photographer":
            profile = PhotographerRecord(
                photographer_id=user_id,
                name=clean_name,
                primary_category=primary_category,
                categories=[primary_category],
                location=location.strip(),
                bio=bio.strip() or f"{clean_name} specializes in {primary_category} photography.",
                experience_years=experience_years,
                price_per_hour=price_per_hour,
                timezone=timezone_name,
                approval_status="pending",
            )
            self.photographers.create_or_update(profile)

        self.logger.log_event(
            "auth_user_registered",
            user_id=created.user_id,
            role=created.role,
        )
        return created

    def authenticate(self, email: str, password: str) -> Optional[UserRecord]:
        clean_email = email.strip().lower()
        user = self.users.get_by_email(clean_email)
        if not user or not check_password_hash(user.password_hash, password):
            self.logger.log_event(
                "auth_login_failed",
                level="WARNING",
                user_id=user.user_id if user else "unknown",
                reason="invalid_credentials",
            )
            return None
        if not user.is_active:
            self.logger.log_event(
                "auth_login_failed",
                level="WARNING",
                user_id=user.user_id,
                reason="account_inactive",
            )
            return None

        self.logger.log_event(
            "auth_login_succeeded",
            user_id=user.user_id,
            role=user.role,
        )
        return user

    def seed_admin(self, email: str, password: str, name: str = "Platform Admin") -> UserRecord:
        """Create or retrieve the CLI-seeded Admin account. Never exposed via HTTP routes."""
        clean_email = email.strip().lower()
        if not clean_email or "@" not in clean_email:
            raise ValidationError("ADMIN_EMAIL must be a valid email address.")
        if len(password) < 8:
            raise ValidationError("ADMIN_PASSWORD must be at least 8 characters.")

        existing = self.users.get_by_email(clean_email)
        if existing:
            if existing.role != "admin":
                raise ValidationError("Configured ADMIN_EMAIL belongs to a non-admin user.")
            return existing

        admin_user = UserRecord(
            user_id=str(uuid.uuid4()),
            email=clean_email,
            password_hash=generate_password_hash(password),
            name=name,
            role="admin",
            is_active=True,
        )
        created = self.users.create_user(admin_user)
        self.logger.log_event("admin_seeded", user_id=created.user_id)
        return created

    def change_password(
        self, user_id: str, current_password: str, new_password: str
    ) -> UserRecord:
        user = self.users.get_by_id(user_id)
        if not user or not user.is_active:
            raise ValidationError("Account is unavailable.")
        if not check_password_hash(user.password_hash, current_password):
            self.logger.log_event(
                "auth_password_change_failed",
                level="WARNING",
                user_id=user_id,
                reason="invalid_current_password",
            )
            raise ValidationError("Current password is incorrect.")
        if len(new_password) < 8 or len(new_password) > 128:
            raise ValidationError("New password must be between 8 and 128 characters.")
        if current_password == new_password:
            raise ValidationError("New password must be different from your current password.")

        updated = self.users.update_password_hash(
            user_id, generate_password_hash(new_password)
        )
        self.logger.log_event("auth_password_changed", user_id=user_id)
        return updated

    @staticmethod
    def _password_fingerprint(password_hash: str) -> str:
        return hashlib.sha256(password_hash.encode("utf-8")).hexdigest()[:16]

    def create_password_reset_token(self, email: str, secret_key: str) -> Optional[str]:
        clean_email = email.strip().lower()
        if not clean_email or "@" not in clean_email:
            return None
        user = self.users.get_by_email(clean_email)
        if not user or not user.is_active:
            return None

        serializer = URLSafeTimedSerializer(secret_key, salt="capturemoments-password-reset")
        token = serializer.dumps(
            {"uid": user.user_id, "fp": self._password_fingerprint(user.password_hash)}
        )
        self.logger.log_event("auth_password_reset_requested", user_id=user.user_id)
        return token

    def verify_password_reset_token(
        self, token: str, secret_key: str, max_age: int = 900
    ) -> Optional[UserRecord]:
        serializer = URLSafeTimedSerializer(secret_key, salt="capturemoments-password-reset")
        try:
            payload = serializer.loads(token, max_age=max_age)
        except (BadSignature, SignatureExpired):
            return None
        uid = payload.get("uid", "")
        fp = payload.get("fp", "")
        user = self.users.get_by_id(uid)
        if not user or not user.is_active:
            return None
        # Comparing against current password_hash ensures tokens are strictly single-use.
        if fp != self._password_fingerprint(user.password_hash):
            return None
        return user

    def reset_password_with_token(
        self, token: str, new_password: str, secret_key: str, max_age: int = 900
    ) -> UserRecord:
        if len(new_password) < 8 or len(new_password) > 128:
            raise ValidationError("New password must be between 8 and 128 characters.")
        user = self.verify_password_reset_token(token, secret_key, max_age=max_age)
        if not user:
            self.logger.log_event("auth_password_reset_invalid_token", level="WARNING")
            raise ValidationError("This password reset link is invalid or has expired.")

        updated = self.users.update_password_hash(
            user.user_id, generate_password_hash(new_password)
        )
        self.logger.log_event("auth_password_reset_completed", user_id=user.user_id)
        return updated

    def update_user_name(self, user_id: str, name: str) -> UserRecord:
        clean_name = name.strip()
        if len(clean_name) < 2 or len(clean_name) > 80:
            raise ValidationError("Name must be between 2 and 80 characters.")
        updated = self.users.update_name(user_id, clean_name)
        self.logger.log_event("profile_name_updated", user_id=user_id)
        return updated
