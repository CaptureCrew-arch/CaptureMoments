from flask import (
    Blueprint,
    abort,
    current_app,
    flash,
    redirect,
    render_template,
    request,
    url_for,
)
from flask_login import current_user, login_required

from app.blueprints.decorators import role_required
from app.forms.booking_forms import BookingRequestForm
from app.repositories.base import (
    AuthorizationError,
    InvalidTransitionError,
    NotFoundError,
    SlotConflictError,
    ValidationError,
)

bookings_bp = Blueprint("bookings", __name__, url_prefix="/bookings")


@bookings_bp.route("/new/<photographer_id>", methods=["GET"])
@role_required("customer")
def book(photographer_id: str):
    photo_service = current_app.extensions["services"]["photographers"]
    try:
        photographer, open_slots = photo_service.get_public_profile(photographer_id)
    except NotFoundError:
        abort(404)

    form = BookingRequestForm(
        category=request.args.get("category", photographer.primary_category),
        session_date=request.args.get("date", open_slots[0].date if open_slots else ""),
        time_slot=request.args.get("time_slot", open_slots[0].time_slot if open_slots else "10:00-12:00"),
        event_location=request.args.get("event_location", ""),
        requirements=request.args.get("requirements", ""),
    )
    return render_template(
        "bookings/new.html",
        photographer=photographer,
        open_slots=open_slots,
        form=form,
    )


@bookings_bp.route("/review/<photographer_id>", methods=["POST"])
@role_required("customer")
def review(photographer_id: str):
    photo_service = current_app.extensions["services"]["photographers"]
    try:
        photographer, open_slots = photo_service.get_public_profile(photographer_id)
    except NotFoundError:
        abort(404)

    form = BookingRequestForm()
    if not form.validate_on_submit():
        return (
            render_template(
                "bookings/new.html",
                photographer=photographer,
                open_slots=open_slots,
                form=form,
            ),
            400,
        )

    # Verify slot is currently open before showing the review screen
    matching = [
        s
        for s in open_slots
        if s.date == form.session_date.data.strip() and s.time_slot == form.time_slot.data.strip()
    ]
    if not matching:
        flash("Selected date and slot is no longer available. Please pick an open slot.", "warning")
        return (
            render_template(
                "bookings/new.html",
                photographer=photographer,
                open_slots=open_slots,
                form=form,
            ),
            400,
        )

    return render_template(
        "bookings/review.html",
        photographer=photographer,
        form=form,
        server_price=photographer.price_per_hour,
    )


@bookings_bp.route("/submit/<photographer_id>", methods=["POST"])
@role_required("customer")
def submit(photographer_id: str):
    photo_service = current_app.extensions["services"]["photographers"]
    booking_service = current_app.extensions["services"]["bookings"]

    try:
        photographer, open_slots = photo_service.get_public_profile(photographer_id)
    except NotFoundError:
        abort(404)

    form = BookingRequestForm()
    if not form.validate_on_submit():
        return (
            render_template(
                "bookings/new.html",
                photographer=photographer,
                open_slots=open_slots,
                form=form,
            ),
            400,
        )

    try:
        booking, warnings = booking_service.create_booking(
            customer_id=current_user.user_id,
            photographer_id=photographer_id,
            category=form.category.data,
            session_date=form.session_date.data,
            time_slot=form.time_slot.data,
            event_location=form.event_location.data,
            requirements=form.requirements.data or "",
        )
    except SlotConflictError as exc:
        flash(str(exc), "danger")
        return redirect(url_for("bookings.book", photographer_id=photographer_id))
    except (ValidationError, NotFoundError) as exc:
        flash(str(exc), "danger")
        return (
            render_template(
                "bookings/new.html",
                photographer=photographer,
                open_slots=open_slots,
                form=form,
            ),
            400,
        )
    except AuthorizationError:
        abort(403)

    for warn in warnings:
        flash(warn, "warning")
    flash("Booking request submitted! Your slot is now locked.", "success")
    return redirect(url_for("bookings.confirmation", booking_id=booking.booking_id))


@bookings_bp.route("/<booking_id>/confirmation", methods=["GET"])
@login_required
def confirmation(booking_id: str):
    repos = current_app.extensions["repos"]
    booking = repos.bookings.get_by_id(booking_id)
    if not booking:
        abort(404)

    is_owner = booking.customer_id == current_user.user_id or booking.photographer_id == current_user.user_id
    if not is_owner and current_user.role != "admin":
        abort(403)

    photographer = repos.photographers.get_by_id(booking.photographer_id)
    return render_template(
        "bookings/confirmation.html",
        booking=booking,
        photographer=photographer,
    )


@bookings_bp.route("/<booking_id>/status", methods=["POST"])
@login_required
def update_status(booking_id: str):
    booking_service = current_app.extensions["services"]["bookings"]
    target_status = request.form.get("target_status", "").strip()

    try:
        updated, warnings = booking_service.transition_booking(
            booking_id=booking_id,
            target_status=target_status,
            actor_user_id=current_user.user_id,
            actor_role=current_user.role,
        )
        for warn in warnings:
            flash(warn, "warning")
        flash(f"Booking status updated to {updated.status}.", "success")
    except NotFoundError:
        abort(404)
    except AuthorizationError:
        abort(403)
    except InvalidTransitionError as exc:
        flash(str(exc), "danger")

    if current_user.role == "customer":
        return redirect(url_for("customer.dashboard"))
    if current_user.role == "photographer":
        return redirect(url_for("photographer_dashboard.dashboard"))
    return redirect(url_for("admin.dashboard"))
