from flask import (
    Blueprint,
    current_app,
    flash,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from flask_login import current_user, login_user

from app.blueprints.decorators import role_required
from app.forms.auth_forms import ChangePasswordForm
from app.forms.dashboard_forms import CustomerProfileForm
from app.models.domain import FlaskUser
from app.repositories.base import ValidationError
from app.services.photographer_service import photographer_local_today

customer_bp = Blueprint("customer", __name__, url_prefix="/customer")


def _split_customer_bookings(repos, customer_id: str):
    bookings = repos.bookings.list_by_customer(customer_id)
    upcoming = []
    previous = []
    for b in bookings:
        today_local = photographer_local_today(b.photographer_timezone)
        if b.status in ("Pending", "Confirmed") and b.session_date >= today_local:
            upcoming.append(b)
        else:
            previous.append(b)
    return upcoming, previous


@customer_bp.route("/dashboard")
@role_required("customer")
def dashboard():
    repos = current_app.extensions["repos"]
    upcoming, previous = _split_customer_bookings(repos, current_user.user_id)
    return render_template(
        "dashboards/customer.html",
        upcoming_bookings=upcoming,
        previous_bookings=previous,
        page_heading=f"Welcome, {current_user.name}",
    )


@customer_bp.route("/bookings")
@role_required("customer")
def bookings_view():
    repos = current_app.extensions["repos"]
    upcoming, previous = _split_customer_bookings(repos, current_user.user_id)
    return render_template(
        "dashboards/customer.html",
        upcoming_bookings=upcoming,
        previous_bookings=previous,
        page_heading="My Bookings",
    )


@customer_bp.route("/favorites")
@role_required("customer")
def favorites():
    repos = current_app.extensions["repos"]
    fav_ids = list(session.get("favorites", []))
    fav_photographers = []
    for pid in fav_ids:
        p = repos.photographers.get_by_id(pid)
        if p and p.approval_status == "approved":
            fav_photographers.append(p)
    return render_template("account/favorites.html", photographers=fav_photographers)


@customer_bp.route("/favorites/<photographer_id>/toggle", methods=["POST"])
@role_required("customer")
def toggle_favorite(photographer_id: str):
    repos = current_app.extensions["repos"]
    p = repos.photographers.get_by_id(photographer_id)
    if not p or p.approval_status != "approved":
        flash("Photographer not available.", "warning")
        return redirect(url_for("photographers.listing"))

    fav_ids = list(session.get("favorites", []))
    if photographer_id in fav_ids:
        fav_ids.remove(photographer_id)
        flash(f"Removed {p.name} from your session favorites.", "info")
    else:
        fav_ids.append(photographer_id)
        flash(f"Saved {p.name} to your session favorites.", "success")
    session["favorites"] = fav_ids

    next_url = request.form.get("next", "")
    if next_url.startswith("/") and not next_url.startswith("//"):
        return redirect(next_url)
    return redirect(url_for("customer.favorites"))


@customer_bp.route("/notifications")
@role_required("customer")
def notifications():
    repos = current_app.extensions["repos"]
    bookings = repos.bookings.list_by_customer(current_user.user_id)
    items = [
        {
            "booking_id": b.booking_id,
            "title": f"Booking with {b.photographer_name or 'Photographer'} is {b.status}",
            "detail": f"{b.category} session on {b.session_date} ({b.time_slot}) at {b.event_location}.",
            "status": b.status,
            "timestamp": b.updated_at,
        }
        for b in bookings
    ]
    return render_template("account/notifications.html", notifications=items)


@customer_bp.route("/profile", methods=["GET", "POST"])
@role_required("customer")
def profile():
    repos = current_app.extensions["repos"]
    auth_service = current_app.extensions["services"]["auth"]
    user = repos.users.get_by_id(current_user.user_id)
    editing = request.args.get("edit") == "1" or request.method == "POST"
    form = CustomerProfileForm(name=user.name if user else current_user.name)

    if request.method == "POST":
        if form.validate_on_submit():
            try:
                updated_user = auth_service.update_user_name(
                    current_user.user_id, form.name.data
                )
                login_user(FlaskUser(updated_user))
                flash("Your profile has been updated.", "success")
                return redirect(url_for("customer.profile"))
            except ValidationError as exc:
                flash(str(exc), "danger")
        else:
            details = "; ".join(f"{k}: {v[0]}" for k, v in form.errors.items())
            flash(f"Please fix profile errors ({details}).", "danger")
        return render_template(
            "account/profile.html", user=user, form=form, editing=True
        ), 400

    return render_template(
        "account/profile.html", user=user, form=form, editing=editing
    )


@customer_bp.route("/settings", methods=["GET", "POST"])
@role_required("customer")
def settings():
    auth_service = current_app.extensions["services"]["auth"]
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
                return redirect(url_for("customer.settings"))
            except ValidationError as exc:
                flash(str(exc), "danger")
        else:
            details = "; ".join(f"{k}: {v[0]}" for k, v in form.errors.items())
            flash(f"Could not update password ({details}).", "danger")
        return render_template(
            "account/settings.html",
            password_form=form,
            password_action=url_for("customer.settings"),
        ), 400

    return render_template(
        "account/settings.html",
        password_form=form,
        password_action=url_for("customer.settings"),
    )
