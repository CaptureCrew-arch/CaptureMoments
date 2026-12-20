from flask import Blueprint, current_app, jsonify, render_template

from app.models.domain import SHOWCASE_CATEGORIES

main_bp = Blueprint("main", __name__)

HOW_IT_WORKS_STEPS = [
    {
        "step": 1,
        "title": "Choose a Photography Category",
        "description": "Pick Birthday, Wedding, Pre-Wedding, Maternity, Graduation, Event, Portrait, or Family.",
    },
    {
        "step": 2,
        "title": "Explore Photographers",
        "description": "View approved photographers who offer the photography category you need.",
    },
    {
        "step": 3,
        "title": "Compare Profiles & Packages",
        "description": "Review their bio, portfolio images, hourly rate, and sample package estimates.",
    },
    {
        "step": 4,
        "title": "Select a Date & Time",
        "description": "Choose from open time slots in the photographer's local timezone.",
    },
    {
        "step": 5,
        "title": "Submit Your Booking",
        "description": "Confirm your details and track approval updates in My Bookings.",
    },
]

WHY_CHOOSE_ITEMS = [
    {
        "icon": "bi-search-heart",
        "title": "Easy Photographer Discovery",
        "description": "Filter approved photographers by category, city, hourly budget, and open dates.",
    },
    {
        "icon": "bi-calendar2-check",
        "title": "Convenient Booking Process",
        "description": "Simple two-step booking review with atomic slot locking to prevent double bookings.",
    },
    {
        "icon": "bi-images",
        "title": "Photographer Portfolios",
        "description": "Browse each photographer's showcase gallery, specialties, and experience before booking.",
    },
    {
        "icon": "bi-bell",
        "title": "Booking Status Updates",
        "description": "Track Pending, Confirmed, Rejected, Cancelled, and Completed statuses in real time.",
    },
    {
        "icon": "bi-kanban",
        "title": "Organized Booking Management",
        "description": "Dedicated Customer and Photographer dashboards keep sessions and requests organized.",
    },
]

SAMPLE_TESTIMONIALS = [
    {
        "quote": "Ananya captured every candid emotion of our wedding without ever feeling intrusive. The lighting and storytelling were unforgettable.",
        "author": "Rhea & Siddharth (Sample)",
        "category": "Wedding — Mumbai",
    },
    {
        "quote": "Clear slot availability and zero guesswork on pricing. Our corporate summit photos arrived within 48 hours.",
        "author": "Vikram Malhotra (Sample)",
        "category": "Corporate Event — Delhi",
    },
    {
        "quote": "Kabir directed our lookbook shoot effortlessly. Booking took two minutes and the studio timeline stayed right on track.",
        "author": "Neha Deshmukh (Sample)",
        "category": "Fashion & Portrait — Bengaluru",
    },
]


@main_bp.route("/")
def home():
    repos = current_app.extensions["repos"]
    approved = repos.photographers.list_photographers(approval_status="approved")
    featured = sorted(approved, key=lambda p: p.sample_rating, reverse=True)[:3]
    return render_template(
        "main/home.html",
        featured_photographers=featured,
        showcase_categories=SHOWCASE_CATEGORIES,
        how_it_works=HOW_IT_WORKS_STEPS,
        why_choose=WHY_CHOOSE_ITEMS,
        testimonials=SAMPLE_TESTIMONIALS,
    )


@main_bp.route("/health")
def health():
    return jsonify({"status": "ok", "env": current_app.config["APP_ENV"]}), 200
