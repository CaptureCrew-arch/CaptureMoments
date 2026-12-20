from decimal import Decimal

from flask_wtf import FlaskForm
from wtforms import (
    DecimalField,
    IntegerField,
    SelectField,
    StringField,
    SubmitField,
    TextAreaField,
)
from wtforms.validators import DataRequired, Length, NumberRange, Optional

from app.models.domain import ALLOWED_CATEGORIES, ALLOWED_TIME_SLOTS


class PhotographerProfileForm(FlaskForm):
    name = StringField("Display Name", validators=[DataRequired(), Length(min=2, max=80)])
    primary_category = SelectField(
        "Primary Specialization",
        choices=[(c, c) for c in ALLOWED_CATEGORIES],
        validators=[DataRequired()],
    )
    extra_categories = StringField(
        "All Categories (comma-separated)",
        validators=[Optional(), Length(max=200)],
    )
    location = StringField("City / Location", validators=[DataRequired(), Length(min=2, max=80)])
    timezone = StringField(
        "Local Timezone (IANA)",
        default="Asia/Kolkata",
        validators=[DataRequired(), Length(min=3, max=60)],
    )
    experience_years = IntegerField(
        "Years of Experience",
        validators=[DataRequired(), NumberRange(min=0, max=60)],
    )
    price_per_hour = DecimalField(
        "Hourly Price (INR)",
        places=2,
        validators=[DataRequired(), NumberRange(min=1, max=500000)],
    )
    profile_image = StringField(
        "Profile Image Path or URL",
        validators=[Optional(), Length(max=300)],
    )
    portfolio_images = TextAreaField(
        "Portfolio Image Paths or URLs (one per line)",
        validators=[Optional(), Length(max=2000)],
    )
    bio = TextAreaField("Bio", validators=[DataRequired(), Length(min=10, max=600)])
    submit = SubmitField("Save Profile")


class AvailabilityForm(FlaskForm):
    date = StringField(
        "Date (YYYY-MM-DD)",
        validators=[DataRequired(), Length(min=10, max=10)],
    )
    time_slot = SelectField(
        "Time Slot",
        choices=[(s, s) for s in ALLOWED_TIME_SLOTS],
        validators=[DataRequired()],
    )
    submit = SubmitField("Add Available Slot")


class CustomerProfileForm(FlaskForm):
    name = StringField(
        "Full Name",
        filters=[lambda v: v.strip() if isinstance(v, str) else v],
        validators=[DataRequired(), Length(min=2, max=80)],
    )
    submit = SubmitField("Save Changes")
