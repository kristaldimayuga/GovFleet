"""People's names: validation and how staff see who made a request.

Users and Schedulers set their first and last name (My account page, the
sign-up form, or `create_user`). Admins and Schedulers then see the name
of whoever made a request, with the email beside it. Names of reviewers
are never shown to requesters (see reservations/api/serializers.py).

Names are stored on Django's User.first_name / last_name.
"""

MAX_NAME_LENGTH = 50
# Besides letters (any alphabet, e.g. ñ): "Ma. Clara", "Dela Cruz", "O'Brien", "Anne-Marie".
ALLOWED_PUNCTUATION = " .'-"


class InvalidName(ValueError):
    """The name can't be saved; the message is safe to show the user."""


def clean_name(value, label):
    """Trimmed, single-spaced name, or InvalidName. `label` is e.g. "First name"."""
    name = " ".join((value or "").split())
    if not name:
        raise InvalidName(f"{label} is required.")
    if len(name) > MAX_NAME_LENGTH:
        raise InvalidName(f"{label} can be at most {MAX_NAME_LENGTH} characters.")
    if not all(ch.isalpha() or ch in ALLOWED_PUNCTUATION for ch in name) or not any(ch.isalpha() for ch in name):
        raise InvalidName(f"{label} can only contain letters, spaces, periods, apostrophes and hyphens.")
    return name


def set_name(user, first_name, last_name):
    """Validate and save both names (raises InvalidName, saving nothing)."""
    first = clean_name(first_name, "First name")
    last = clean_name(last_name, "Last name")
    user.first_name, user.last_name = first, last
    user.save(update_fields=["first_name", "last_name"])
    return user


def full_name(user):
    """'Juan Dela Cruz', or '' if not set."""
    if user is None:
        return ""
    return " ".join(part for part in (user.first_name, user.last_name) if part)


def person_label(user):
    """The name if set, otherwise the email: for staff-facing lists."""
    if user is None:
        return ""
    return full_name(user) or user.email or user.get_username()
