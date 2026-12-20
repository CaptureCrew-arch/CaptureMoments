from flask import Blueprint, abort, current_app, flash, redirect, render_template, request, url_for
from flask_login import current_user

from app.blueprints.decorators import role_required
from app.models.domain import APPROVAL_STATUSES
from app.repositories.base import NotFoundError

admin_bp = Blueprint("admin", __name__, url_prefix="/admin")


@admin_bp.route("/dashboard")
@role_required("admin")
def dashboard():
    repos = current_app.extensions["repos"]
    # Admin oversight: small-table scans in DynamoDB (documented in README & repository comments)
    customers = repos.users.list_users(role="customer")
    photographers = repos.photographers.list_photographers()
    bookings = repos.bookings.list_all()

    stats = {
        "total_customers": len(customers),
        "total_photographers": len(photographers),
        "pending_photographers": sum(1 for p in photographers if p.approval_status == "pending"),
        "approved_photographers": sum(1 for p in photographers if p.approval_status == "approved"),
        "rejected_photographers": sum(1 for p in photographers if p.approval_status == "rejected"),
        "total_bookings": len(bookings),
        "pending_bookings": sum(1 for b in bookings if b.status == "Pending"),
        "confirmed_bookings": sum(1 for b in bookings if b.status == "Confirmed"),
    }

    return render_template(
        "dashboards/admin.html",
        stats=stats,
        customers=customers,
        photographers=photographers,
        bookings=bookings,
    )


@admin_bp.route("/photographers/<photographer_id>/status", methods=["POST"])
@role_required("admin")
def update_photographer_status(photographer_id: str):
    repos = current_app.extensions["repos"]
    logger = current_app.extensions["structured_logger"]
    new_status = request.form.get("approval_status", "").strip().lower()
    if new_status not in APPROVAL_STATUSES:
        flash("Invalid photographer approval status.", "danger")
        return redirect(url_for("admin.dashboard"))

    try:
        updated = repos.photographers.update_approval_status(photographer_id, new_status)
        logger.log_event(
            "photographer_approval_changed",
            photographer_id=updated.photographer_id,
            approval_status=new_status,
            admin_id=current_user.user_id,
        )
        flash(f"{updated.name} status updated to {new_status}.", "success")
    except NotFoundError:
        abort(404)
    return redirect(url_for("admin.dashboard"))


@admin_bp.route("/customers/<user_id>/toggle", methods=["POST"])
@role_required("admin")
def toggle_customer_active(user_id: str):
    repos = current_app.extensions["repos"]
    user = repos.users.get_by_id(user_id)
    if not user or user.role != "customer":
        abort(404)
    updated = repos.users.update_active_status(user_id, not user.is_active)
    state_label = "activated" if updated.is_active else "deactivated"
    flash(f"Customer {updated.name} {state_label}.", "info")
    return redirect(url_for("admin.dashboard"))
