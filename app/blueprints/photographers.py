from flask import Blueprint, abort, current_app, flash, render_template, request, session

from app.models.domain import ALLOWED_CATEGORIES, SHOWCASE_CATEGORIES
from app.repositories.base import NotFoundError, ValidationError
from app.services.photographer_service import PhotographerService

photographers_bp = Blueprint("photographers", __name__, url_prefix="/photographers")


@photographers_bp.route("/")
def listing():
    service = current_app.extensions["services"]["photographers"]
    category = request.args.get("category", "").strip()
    location = request.args.get("location", "").strip()
    min_price = request.args.get("min_price", "").strip()
    max_price = request.args.get("max_price", "").strip()
    date_filter = request.args.get("date", "").strip()

    normalized_category = category
    if normalized_category.lower().endswith(" photography"):
        normalized_category = normalized_category[: -len(" photography")].strip()

    items = []
    try:
        items = service.list_public_photographers(
            category=category,
            location=location,
            min_price=min_price,
            max_price=max_price,
            available_date=date_filter,
        )
    except ValidationError as exc:
        flash(str(exc), "warning")
        items = service.list_public_photographers()

    showcase_match = next(
        (c for c in SHOWCASE_CATEGORIES if c["slug"].lower() == normalized_category.lower()),
        None,
    )

    return render_template(
        "photographers/list.html",
        items=items,
        categories=ALLOWED_CATEGORIES,
        showcase_categories=SHOWCASE_CATEGORIES,
        showcase_match=showcase_match,
        favorite_ids=set(session.get("favorites", [])),
        filters={
            "category": normalized_category,
            "location": location,
            "min_price": min_price,
            "max_price": max_price,
            "date": date_filter,
        },
    )


@photographers_bp.route("/<photographer_id>")
def detail(photographer_id: str):
    service = current_app.extensions["services"]["photographers"]
    try:
        photographer, open_slots = service.get_public_profile(photographer_id)
    except NotFoundError:
        abort(404)

    slots_by_date: dict[str, list[str]] = {}
    for s in open_slots:
        slots_by_date.setdefault(s.date, []).append(s.time_slot)

    sample_packages = PhotographerService.build_sample_packages(photographer)
    is_favorite = photographer_id in set(session.get("favorites", []))

    return render_template(
        "photographers/detail.html",
        photographer=photographer,
        open_slots=open_slots,
        slots_by_date=slots_by_date,
        sample_packages=sample_packages,
        is_favorite=is_favorite,
    )
