from typing import Optional

from dotenv import load_dotenv
from flask import Flask, render_template, request
from werkzeug.middleware.proxy_fix import ProxyFix

from app.aws.cloudwatch import StructuredEventLogger
from app.aws.sns import (
    LocalNotificationPublisher,
    NotificationPublisher,
    SNSNotificationPublisher,
)
from app.config import get_config_class
from app.extensions import csrf, limiter, login_manager
from app.models.domain import FlaskUser
from app.repositories.base import RepositoryContainer
from app.repositories.dynamodb_repo import (
    DynamoTableNames,
    create_dynamodb_repositories,
)
from app.repositories.local_repo import create_local_repositories
from app.services.auth_service import AuthService
from app.services.booking_service import BookingService
from app.services.photographer_service import PhotographerService


def create_app(
    app_env: Optional[str] = None,
    repos_override: Optional[RepositoryContainer] = None,
    notifier_override: Optional[NotificationPublisher] = None,
) -> Flask:
    """Create and configure the CaptureMoments Flask application."""
    load_dotenv()
    app = Flask(__name__)

    config_cls = get_config_class(app_env)
    app.config.from_object(config_cls)
    # Honor Nginx X-Forwarded-For / X-Forwarded-Proto / X-Forwarded-Host headers on EC2
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)

    logger = StructuredEventLogger(
        app_env=app.config["APP_ENV"],
        log_group=app.config["CLOUDWATCH_LOG_GROUP"],
        log_stream=app.config["CLOUDWATCH_LOG_STREAM"],
    )

    # Select repository adapter: APP_ENV=local uses LocalStore; production MUST use AWS.
    if repos_override is not None:
        repos = repos_override
    elif app.config["APP_ENV"] == "production":
        table_names = DynamoTableNames(
            users=app.config["DDB_USERS_TABLE"],
            photographers=app.config["DDB_PHOTOGRAPHERS_TABLE"],
            availability=app.config["DDB_AVAILABILITY_TABLE"],
            bookings=app.config["DDB_BOOKINGS_TABLE"],
            slot_locks=app.config["DDB_SLOT_LOCKS_TABLE"],
        )
        repos = create_dynamodb_repositories(
            region_name=app.config["AWS_REGION"],
            table_names=table_names,
            logger=logger,
            verify_on_startup=True,
        )
    else:
        repos = create_local_repositories(data_file=app.config.get("LOCAL_DATA_FILE", ""))

    if notifier_override is not None:
        notifier = notifier_override
    elif app.config["APP_ENV"] == "production":
        notifier = SNSNotificationPublisher(
            topic_arn=app.config["SNS_TOPIC_ARN"],
            region_name=app.config["AWS_REGION"],
            logger=logger,
        )
    else:
        notifier = LocalNotificationPublisher(logger=logger)

    app.extensions["repos"] = repos
    app.extensions["notifier"] = notifier
    app.extensions["structured_logger"] = logger
    app.extensions["services"] = {
        "auth": AuthService(
            users=repos.users,
            photographers=repos.photographers,
            logger=logger,
        ),
        "photographers": PhotographerService(
            photographers=repos.photographers,
            availability=repos.availability,
            bookings=repos.bookings,
            users=repos.users,
        ),
        "bookings": BookingService(
            bookings=repos.bookings,
            photographers=repos.photographers,
            availability=repos.availability,
            users=repos.users,
            notifier=notifier,
            logger=logger,
        ),
    }

    csrf.init_app(app)
    limiter.init_app(app)
    login_manager.init_app(app)

    @login_manager.user_loader
    def load_user(user_id: str) -> Optional[FlaskUser]:
        record = repos.users.get_by_id(user_id)
        if not record or not record.is_active:
            return None
        return FlaskUser(record)

    @app.context_processor
    def inject_helpers():
        from flask import session
        from flask_login import current_user

        def has_endpoint(endpoint_name: str) -> bool:
            return endpoint_name in app.view_functions

        def get_user_initials(name: str) -> str:
            parts = [p for p in (name or "").strip().split() if p]
            if not parts:
                return "CM"
            if len(parts) == 1:
                return parts[0][:2].upper()
            return (parts[0][0] + parts[-1][0]).upper()

        user_avatar_url = ""
        if current_user.is_authenticated and current_user.role == "photographer":
            prof = repos.photographers.get_by_id(current_user.user_id)
            if prof and prof.profile_image:
                user_avatar_url = prof.profile_image

        return {
            "has_endpoint": has_endpoint,
            "get_user_initials": get_user_initials,
            "user_avatar_url": user_avatar_url,
            "favorite_ids": list(session.get("favorites", [])),
        }

    # Register Blueprints
    from app.blueprints.admin import admin_bp
    from app.blueprints.auth import auth_bp
    from app.blueprints.bookings import bookings_bp
    from app.blueprints.customer import customer_bp
    from app.blueprints.main import main_bp
    from app.blueprints.photographer_dashboard import photographer_dashboard_bp
    from app.blueprints.photographers import photographers_bp

    app.register_blueprint(main_bp)
    app.register_blueprint(auth_bp)
    app.register_blueprint(photographers_bp)
    app.register_blueprint(bookings_bp)
    app.register_blueprint(customer_bp)
    app.register_blueprint(photographer_dashboard_bp)
    app.register_blueprint(admin_bp)

    @app.after_request
    def apply_security_headers(response):
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        response.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; "
            "style-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net https://fonts.googleapis.com; "
            "script-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; "
            "font-src 'self' https://fonts.gstatic.com https://cdn.jsdelivr.net; "
            "img-src 'self' data: https:;",
        )
        return response

    @app.errorhandler(403)
    def forbidden(_err):
        return render_template("errors/403.html"), 403

    @app.errorhandler(404)
    def not_found(_err):
        return render_template("errors/404.html"), 404

    @app.errorhandler(429)
    def rate_limited(_err):
        logger.log_event("rate_limit_exceeded", level="WARNING", path=request.path)
        return render_template("errors/429.html"), 429

    @app.errorhandler(500)
    def internal_error(err):
        logger.log_event(
            "unexpected_error",
            level="ERROR",
            path=request.path,
            error_type=type(err).__name__,
        )
        return render_template("errors/500.html"), 500

    logger.log_event("app_started", mode=app.config["APP_ENV"])
    return app
