"""Field definitions and validation for the reusable patient profile."""

from datetime import date
import re


PROFILE_SECTIONS = (
    ("Personal information", (
        ("first_name", "Legal first name", "text", True, "given-name"),
        ("middle_name", "Legal middle name", "text", False, "additional-name"),
        ("last_name", "Legal last name", "text", True, "family-name"),
        ("preferred_name", "Preferred name", "text", False, "nickname"),
        ("date_of_birth", "Date of birth", "date", True, "bday"),
        ("sex_assigned_at_birth", "Sex assigned at birth", "select", False, "off"),
        ("gender_identity", "Gender identity", "text", False, "off"),
        ("pronouns", "Preferred pronouns", "text", False, "off"),
    )),
    ("Contact information", (
        ("email", "Contact email address", "email", True, "email"),
        ("phone", "Phone number", "tel", True, "tel"),
        ("street", "Street address", "text", True, "address-line1"),
        ("unit", "Apartment or unit", "text", False, "address-line2"),
        ("city", "City", "text", True, "address-level2"),
        ("state", "State", "text", True, "address-level1"),
        ("zip_code", "ZIP code", "text", True, "postal-code"),
    )),
    ("Emergency contact (optional)", (
        ("emergency_name", "Full name", "text", False, "off"),
        ("emergency_relationship", "Relationship", "text", False, "off"),
        ("emergency_phone", "Phone number", "tel", False, "off"),
    )),
    ("Insurance (optional, fictional information only)", (
        ("insurance_company", "Insurance company", "text", False, "off"),
        ("insurance_plan", "Insurance plan name", "text", False, "off"),
        ("member_id", "Member ID", "text", False, "off"),
        ("group_number", "Group number", "text", False, "off"),
        ("policyholder_name", "Policyholder name", "text", False, "off"),
        ("policyholder_relationship", "Relationship to policyholder", "text", False, "off"),
    )),
)
PROFILE_FIELDS = tuple(field for _, fields in PROFILE_SECTIONS for field in fields)


def age_on(birth_date, today):
    """Calculate completed years on today, or raise ValueError for an invalid date."""
    birthday = date.fromisoformat(birth_date)
    if birthday > today or birthday.isoformat() != birth_date:
        raise ValueError("Invalid date of birth")
    return today.year - birthday.year - ((today.month, today.day) < (birthday.month, birthday.day))


def profile_form(form, sex_options, email_is_valid, today):
    """Return whitelisted profile values and field-specific validation errors."""
    values, errors = {}, {}
    for name, _, kind, required, _ in PROFILE_FIELDS:
        value = form.get(name, "").strip()
        values[name] = value or None
        if not value and required:
            errors[name] = "This field is required."
        elif len(value) > 254:
            errors[name] = "Enter 254 characters or fewer."
        elif value and kind == "email" and not email_is_valid(value):
            errors[name] = "Enter a valid email address."
        elif value and kind == "tel" and not re.fullmatch(r"\+?[0-9(). -]{7,24}", value):
            errors[name] = "Enter a valid phone number."
        elif value and kind == "date":
            try:
                if age_on(value, today) > 120:
                    raise ValueError("Age out of range")
            except ValueError:
                errors[name] = "Enter a valid date of birth."
        elif value and kind == "select" and value not in sex_options:
            errors[name] = "Select one of the listed options."
        elif value and name == "zip_code" and not re.fullmatch(r"[0-9]{5}(?:-[0-9]{4})?", value):
            errors[name] = "Enter a five-digit ZIP code or ZIP+4."
    return values, errors
