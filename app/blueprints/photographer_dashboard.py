from flask import Blueprint, current_app, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_user

from app.blueprints.decorators import role_required
from app.forms.auth_forms import ChangePasswordForm
from app.forms.dashboard_forms import AvailabilityForm, PhotographerProfileForm
from app.models.domain import FlaskUser
from app.repositories.base import ValidationError

photographer_dashboard_bp = Blueprint(
    "photographer_dashboard", __name__, url_prefix="/photographer"
)


def _build_profile_form(profile):
    return PhotographerProfileForm(
        name=profile.name,
        primary_category=profile.primary_category,
        extra_categories=", ".join(profile.categories),
        location=profile.location,
        timezone=profile.timezone,
        experience_years=profile.experience_years,
        price_per_hour=profile.price_per_hour,
        profile_image=profile.profile_image,
        portfolio_images="\n".join(profile.portfolio_images),
        bio=profile.bio,
    )


@photographer_dashboard_bp.route("/dashboard")
@role_required("photographer")
def dashboard():
    repos = current_app.extensions["repos"]
    photo_service = current_app.extensions["services"]["photographers"]

    profile = photo_service.get_own_profile(current_user.user_id)
    slots = repos.availability.list_slots(current_user.user_id)
    bookings = repos.bookings.list_by_photographer(current_user.user_id)

    profile_form = _build_profile_form(profile)
    availability_form = AvailabilityForm()

    pending_requests = [b for b in bookings if b.status == "Pending"]
    upcoming_sessions = [b for b in bookings if b.status == "Confirmed"]
    past_or_closed = [b for b in bookings if b.status in ("Completed", "Rejected", "Cancelled")]

    return render_template(
        "dashboards/photographer.html",
        profile=profile,
        slots=slots,
        pending_requests=pending_requests,
        upcoming_sessions=upcoming_sessions,
        past_or_closed=past_or_closed,
        profile_form=profile_form,
        availability_form=availability_form,
    )


@photographer_dashboard_bp.route("/bookings")
@role_required("photographer")
def bookings():
    repos = current_app.extensions["repos"]
    photo_service = current_app.extensions["services"]["photographers"]
    profile = photo_service.get_own_profile(current_user.user_id)
    all_bookings = repos.bookings.list_by_photographer(current_user.user_id)

    return render_template(
        "account/photographer_bookings.html",
        profile=profile,
        pending_requests=[b for b in all_bookings if b.status == "Pending"],
        upcoming_sessions=[b for b in all_bookings if b.status == "Confirmed"],
        past_or_closed=[
            b for b in all_bookings if b.status in ("Completed", "Rejected", "Cancelled")
        ],
    )


@photographer_dashboard_bp.route("/notifications")
@role_required("photographer")
def notifications():
    repos = current_app.extensions["repos"]
    all_bookings = repos.bookings.list_by_photographer(current_user.user_id)
    items = [
        {
            "booking_id": b.booking_id,
            "title": f"{b.category} request from {b.customer_name or 'Customer'} ({b.status})",
            "detail": f"Session on {b.session_date} ({b.time_slot}) at {b.event_location}.",
            "status": b.status,
            "timestamp": b.updated_at,
        }
        for b in all_bookings
    ]
    return render_template("account/notifications.html", notifications=items)


@photographer_dashboard_bp.route("/profile-view")
@role_required("photographer")
def profile_page():
    photo_service = current_app.extensions["services"]["photographers"]
    profile = photo_service.get_own_profile(current_user.user_id)
    editing = request.args.get("edit") == "1"
    return render_template(
        "account/photographer_profile.html",
        profile=profile,
        profile_form=_build_profile_form(profile),
        editing=editing,
    )


@photographer_dashboard_bp.route("/settings", methods=["GET", "POST"])
@role_required("photographer")
def settings():
    photo_service = current_app.extensions["services"]["photographers"]
    auth_service = current_app.extensions["services"]["auth"]
    profile = photo_service.get_own_profile(current_user.user_id)
    form = ChangePasswordForm()

    if request.method == "POST":
        if form.validate_on_submit():
            try:
                auth_service.change_password(
                    user_id=current_user.user_id,
                    current_password=form.current_password.data,
                    new_password=form.new_password.data,
                )
                flash("Your password has been updated successfully.", "success")
                return redirect(url_for("photographer_dashboard.settings"))
            except ValidationError as exc:
                flash(str(exc), "danger")
        else:
            details = "; ".join(f"{k}: {v[0]}" for k, v in form.errors.items())
            flash(f"Could not update password ({details}).", "danger")
        return render_template(
            "account/settings.html",
            profile=profile,
            password_form=form,
            password_action=url_for("photographer_dashboard.settings"),
        ), 400

    return render_template(
        "account/settings.html",
        profile=profile,
        password_form=form,
        password_action=url_for("photographer_dashboard.settings"),
    )


@photographer_dashboard_bp.route("/profile", methods=["POST"])
@role_required("photographer")
def update_profile():
    repos = current_app.extensions["repos"]
    photo_service = current_app.extensions["services"]["photographers"]
    form = PhotographerProfileForm()
    next_page = request.form.get("next", "")

    if not form.validate_on_submit():
        details = "; ".join(f"{k}: {v[0]}" for k, v in form.errors.items())
        flash(f"Please check your profile fields ({details}).", "danger")
        if next_page == "profile_view":
            return redirect(url_for("photographer_dashboard.profile_page", edit="1"))
        return redirect(url_for("photographer_dashboard.dashboard"))

    cats = [
        c.strip()
        for c in (form.extra_categories.data or "").split(",")
        if c.strip()
    ]
    portfolio = [
        line.strip()
        for line in (form.portfolio_images.data or "").splitlines()
        if line.strip()
    ]
    try:
        photo_service.update_own_profile(
            photographer_id=current_user.user_id,
            name=form.name.data,
            primary_category=form.primary_category.data,
            categories=cats,
            location=form.location.data,
            bio=form.bio.data,
            experience_years=form.experience_years.data,
            price_per_hour=form.price_per_hour.data,
            timezone_name=form.timezone.data,
            profile_image=form.profile_image.data or "",
            portfolio_images=portfolio,
        )
        updated_user = repos.users.get_by_id(current_user.user_id)
        if updated_user:
            login_user(FlaskUser(updated_user))
        flash("Studio profile updated successfully.", "success")
    except ValidationError as exc:
        flash(str(exc), "danger")
        if next_page == "profile_view":
            return redirect(url_for("photographer_dashboard.profile_page", edit="1"))

    if next_page == "profile_view":
        return redirect(url_for("photographer_dashboard.profile_page"))
    return redirect(url_for("photographer_dashboard.dashboard"))


@photographer_dashboard_bp.route("/availability/add", methods=["POST"])
@role_required("photographer")
def add_availability():
    photo_service = current_app.extensions["services"]["photographers"]
    form = AvailabilityForm()
    if not form.validate_on_submit():
        details = "; ".join(f"{k}: {v[0]}" for k, v in form.errors.items())
        flash(f"Provide a valid YYYY-MM-DD date and time slot ({details}).", "danger")
        return redirect(url_for("photographer_dashboard.dashboard"))

    try:
        photo_service.add_availability_slot(
            photographer_id=current_user.user_id,
            date_str=form.date.data,
            time_slot=form.time_slot.data,
        )
        flash("Availability slot added.", "success")
    except ValidationError as exc:
        flash(str(exc), "danger")
    return redirect(url_for("photographer_dashboard.dashboard"))


@photographer_dashboard_bp.route("/availability/delete", methods=["POST"])
@role_required("photographer")
def delete_availability():
    photo_service = current_app.extensions["services"]["photographers"]
    date_str = request.form.get("date", "").strip()
    time_slot = request.form.get("time_slot", "").strip()
    try:
        photo_service.remove_availability_slot(current_user.user_id, date_str, time_slot)
        flash("Availability slot removed.", "info")
    except ValidationError as exc:
        flash(str(exc), "danger")
    return redirect(url_for("photographer_dashboard.dashboard"))
