from decimal import Decimal

from flask_wtf import FlaskForm
from wtforms import (
    DecimalField,
    IntegerField,
    PasswordField,
    SelectField,
    StringField,
    SubmitField,
    TextAreaField,
)
from wtforms.validators import DataRequired, Email, EqualTo, Length, NumberRange, Optional

from app.models.domain import ALLOWED_CATEGORIES


def _strip_value(value):
    return value.strip() if isinstance(value, str) else value


class LoginForm(FlaskForm):
    email = StringField(
        "Email Address",
        filters=[_strip_value],
        validators=[DataRequired(), Email(), Length(max=120)],
    )
    password = PasswordField(
        "Password",
        validators=[DataRequired(), Length(min=1, max=128)],
    )
    submit = SubmitField("Sign In")


class RegisterForm(FlaskForm):
    name = StringField(
        "Full Name",
        filters=[_strip_value],
        validators=[DataRequired(), Length(min=2, max=80)],
    )
    email = StringField(
        "Email Address",
        filters=[_strip_value],
        validators=[DataRequired(), Email(), Length(max=120)],
    )
    role = SelectField(
        "Account Type",
        choices=[
            ("customer", "Customer — Book photographers"),
            ("photographer", "Photographer — Offer photography services (requires admin approval)"),
        ],
        validators=[DataRequired()],
    )
    password = PasswordField(
        "Password",
        validators=[DataRequired(), Length(min=8, max=128)],
    )
    confirm_password = PasswordField(
        "Confirm Password",
        validators=[
            DataRequired(),
            EqualTo("password", message="Passwords must match."),
        ],
    )

    # Photographer-specific fields (validated when role == 'photographer')
    primary_category = SelectField(
        "Primary Specialization",
        choices=[(cat, cat) for cat in ALLOWED_CATEGORIES],
        default="Portrait",
        validators=[Optional()],
    )
    location = StringField(
        "City / Location",
        validators=[Optional(), Length(max=80)],
    )
    experience_years = IntegerField(
        "Years of Experience",
        default=2,
        validators=[Optional(), NumberRange(min=0, max=60)],
    )
    price_per_hour = DecimalField(
        "Hourly Rate (INR)",
        default=Decimal("2500.00"),
        places=2,
        validators=[Optional(), NumberRange(min=1, max=500000)],
    )
    bio = TextAreaField(
        "Short Bio",
        validators=[Optional(), Length(max=600)],
    )
    submit = SubmitField("Create Account")


class ChangePasswordForm(FlaskForm):
    current_password = PasswordField(
        "Current Password",
        validators=[DataRequired(), Length(min=1, max=128)],
    )
    new_password = PasswordField(
        "New Password",
        validators=[DataRequired(), Length(min=8, max=128)],
    )
    confirm_new_password = PasswordField(
        "Confirm New Password",
        validators=[
            DataRequired(),
            EqualTo("new_password", message="New passwords must match."),
        ],
    )
    submit = SubmitField("Update Password")


class ForgotPasswordForm(FlaskForm):
    email = StringField(
        "Registered Email Address",
        filters=[_strip_value],
        validators=[DataRequired(), Email(), Length(max=120)],
    )
    submit = SubmitField("Request Password Reset")


class ResetPasswordForm(FlaskForm):
    new_password = PasswordField(
        "New Password",
        validators=[DataRequired(), Length(min=8, max=128)],
    )
    confirm_new_password = PasswordField(
        "Confirm New Password",
        validators=[
            DataRequired(),
            EqualTo("new_password", message="New passwords must match."),
        ],
    )
    submit = SubmitField("Reset Password")
