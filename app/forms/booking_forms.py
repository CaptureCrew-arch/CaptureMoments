from flask_wtf import FlaskForm
from wtforms import SelectField, StringField, SubmitField, TextAreaField
from wtforms.validators import DataRequired, Length, Optional

from app.models.domain import ALLOWED_CATEGORIES, ALLOWED_TIME_SLOTS


class BookingRequestForm(FlaskForm):
    category = SelectField(
        "Photography Category",
        choices=[(c, c) for c in ALLOWED_CATEGORIES],
        validators=[DataRequired()],
    )
    session_date = StringField(
        "Session Date (YYYY-MM-DD)",
        validators=[DataRequired(), Length(min=10, max=10)],
    )
    time_slot = SelectField(
        "Available Time Slot",
        choices=[(s, s) for s in ALLOWED_TIME_SLOTS],
        validators=[DataRequired()],
    )
    event_location = StringField(
        "Event / Shoot Location",
        validators=[DataRequired(), Length(min=2, max=160)],
    )
    requirements = TextAreaField(
        "Special Requirements / Notes",
        validators=[Optional(), Length(max=1000)],
    )
    submit = SubmitField("Review Booking")
