from decimal import Decimal

from flask import Blueprint, current_app, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required, login_user, logout_user

from app.extensions import limiter
from app.forms.auth_forms import (
    ForgotPasswordForm,
    LoginForm,
    RegisterForm,
    ResetPasswordForm,
)
from app.repositories.base import DuplicateEmailError, ValidationError

auth_bp = Blueprint("auth", __name__, url_prefix="/auth")


def _dashboard_for_role(role: str) -> str:
    if role == "admin" and "admin.dashboard" in current_app.view_functions:
        return url_for("admin.dashboard")
    if role == "photographer" and "photographer_dashboard.dashboard" in current_app.view_functions:
        return url_for("photographer_dashboard.dashboard")
    if role == "customer" and "customer.dashboard" in current_app.view_functions:
        return url_for("customer.dashboard")
    return url_for("main.home")


@auth_bp.route("/register", methods=["GET", "POST"])
@limiter.limit("10 per minute", methods=["POST"])
def register():
    if current_user.is_authenticated:
        return redirect(_dashboard_for_role(current_user.role))

    form = RegisterForm()
    if form.validate_on_submit():
        auth_service = current_app.extensions["services"]["auth"]
        role = form.role.data
        try:
            user = auth_service.register_user(
                name=form.name.data,
                email=form.email.data,
                password=form.password.data,
                role=role,
                location=form.location.data or "",
                primary_category=form.primary_category.data or "Portrait",
                bio=form.bio.data or "",
                experience_years=form.experience_years.data if form.experience_years.data is not None else 1,
                price_per_hour=form.price_per_hour.data or Decimal("2500.00"),
            )
        except (DuplicateEmailError, ValidationError) as exc:
            flash(str(exc), "danger")
            return render_template("auth/register.html", form=form), 400

        if user.role == "photographer":
            flash(
                "Account created! Your photographer profile is currently Pending admin approval.",
                "info",
            )
        else:
            flash("Welcome to CaptureMoments! Your account is ready. Please sign in.", "success")
        return redirect(url_for("auth.login"))

    if request.method == "POST":
        flash("Please fix the highlighted registration errors below.", "danger")
        return render_template("auth/register.html", form=form), 400

    return render_template("auth/register.html", form=form)


@auth_bp.route("/login", methods=["GET", "POST"])
@limiter.limit("10 per minute", methods=["POST"])
def login():
    if current_user.is_authenticated:
        return redirect(_dashboard_for_role(current_user.role))

    form = LoginForm()
    if form.validate_on_submit():
        auth_service = current_app.extensions["services"]["auth"]
        user_record = auth_service.authenticate(form.email.data, form.password.data)
        if not user_record:
            flash("Invalid email or password, or account is inactive.", "danger")
            return render_template("auth/login.html", form=form), 401

        from app.models.domain import FlaskUser

        login_user(FlaskUser(user_record))
        flash(f"Signed in as {user_record.name}.", "success")

        next_page = request.args.get("next", "")
        # Prevent open redirects by accepting only relative paths
        if next_page.startswith("/") and not next_page.startswith("//"):
            return redirect(next_page)
        return redirect(_dashboard_for_role(user_record.role))

    if request.method == "POST":
        flash("Please enter a valid email address and password.", "danger")
        return render_template("auth/login.html", form=form), 400

    return render_template("auth/login.html", form=form)


@auth_bp.route("/forgot-password", methods=["GET", "POST"])
@limiter.limit("10 per minute", methods=["POST"])
def forgot_password():
    if current_user.is_authenticated:
        return redirect(_dashboard_for_role(current_user.role))

    form = ForgotPasswordForm()
    dev_reset_url = ""
    submitted = False

    if form.validate_on_submit():
        submitted = True
        auth_service = current_app.extensions["services"]["auth"]
        token = auth_service.create_password_reset_token(
            email=form.email.data,
            secret_key=current_app.config["SECRET_KEY"],
        )
        # Never reveal whether an email is registered.
        # In APP_ENV=local only, expose a clearly labelled local-dev test link
        # instead of falsely claiming a real email was delivered.
        if token and current_app.config["APP_ENV"] == "local":
            dev_reset_url = url_for("auth.reset_password", token=token, _external=True)
        flash(
            "If an active account exists for that email address, password recovery instructions have been prepared.",
            "info",
        )
    elif request.method == "POST":
        flash("Please enter a valid email address.", "danger")
        return render_template("auth/forgot_password.html", form=form, submitted=False, dev_reset_url=""), 400

    return render_template(
        "auth/forgot_password.html",
        form=form,
        submitted=submitted,
        dev_reset_url=dev_reset_url,
    )


@auth_bp.route("/reset-password/<token>", methods=["GET", "POST"])
@limiter.limit("10 per minute", methods=["POST"])
def reset_password(token: str):
    if current_user.is_authenticated:
        return redirect(_dashboard_for_role(current_user.role))

    auth_service = current_app.extensions["services"]["auth"]
    valid_user = auth_service.verify_password_reset_token(
        token=token,
        secret_key=current_app.config["SECRET_KEY"],
    )
    if not valid_user:
        flash("This password reset link is invalid, expired, or has already been used.", "danger")
        return render_template("auth/reset_password.html", form=None, token_valid=False), 400

    form = ResetPasswordForm()
    if form.validate_on_submit():
        try:
            auth_service.reset_password_with_token(
                token=token,
                new_password=form.new_password.data,
                secret_key=current_app.config["SECRET_KEY"],
            )
        except ValidationError as exc:
            flash(str(exc), "danger")
            return render_template("auth/reset_password.html", form=form, token_valid=True), 400

        flash("Your password has been reset. Please sign in with your new password.", "success")
        return redirect(url_for("auth.login"))

    if request.method == "POST":
        details = "; ".join(f"{k}: {v[0]}" for k, v in form.errors.items())
        flash(f"Please fix the password fields ({details}).", "danger")
        return render_template("auth/reset_password.html", form=form, token_valid=True), 400

    return render_template("auth/reset_password.html", form=form, token_valid=True)


@auth_bp.route("/logout", methods=["POST"])
@login_required
def logout():
    logout_user()
    flash("You have been signed out.", "info")
    return redirect(url_for("main.home"))
