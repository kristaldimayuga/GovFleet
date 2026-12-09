"""Names: Users and Schedulers set theirs; staff see requesters' names;
requesters never see who reviewed their request."""

from io import StringIO
from unittest import mock

import pytest
from django.contrib.auth import get_user_model
from django.core.management import CommandError, call_command
from django.test import Client
from django.urls import reverse

from accounts.models import Role
from accounts.services.names import InvalidName, clean_name, full_name, person_label, set_name

from .conftest import USER_EMAIL

pytestmark = pytest.mark.django_db
User = get_user_model()
ACCOUNT_URL = reverse("account")
SESSION_URL = reverse("session-login")


def make(email, role=Role.USER, first="", last=""):
    user = User.objects.create_user(username=email, email=email, first_name=first, last_name=last)
    user.profile.role = role
    user.profile.save()
    if role == Role.ADMIN:
        user.is_staff = user.is_superuser = True
        user.save()
    return user


def signed_in(user):
    client = Client()
    client.force_login(user)
    return client


# --- Validation -----------------------------------------------------------------------

@pytest.mark.parametrize("raw, expected", [
    ("Juan", "Juan"),
    ("  Ma.   Clara ", "Ma. Clara"),
    ("Dela Cruz", "Dela Cruz"),
    ("O'Brien", "O'Brien"),
    ("Anne-Marie", "Anne-Marie"),
    ("Peña", "Peña"),
])
def test_valid_names(raw, expected):
    assert clean_name(raw, "First name") == expected


@pytest.mark.parametrize("raw", ["", "   ", "Juan2", "<b>x</b>", "J@n", "...", "x" * 51])
def test_invalid_names(raw):
    with pytest.raises(InvalidName):
        clean_name(raw, "First name")


def test_labels_fall_back_to_email():
    user = make("juandelacruz@dict.gov.ph")
    assert full_name(user) == "" and person_label(user) == "juandelacruz@dict.gov.ph"
    set_name(user, "Juan", "Dela Cruz")
    assert full_name(user) == person_label(user) == "Juan Dela Cruz"


# --- My account page ------------------------------------------------------------------

@pytest.mark.parametrize("role", [Role.USER, Role.SCHEDULER])
def test_users_and_schedulers_set_their_name(role):
    user = make("juandelacruz@dict.gov.ph", role)
    client = signed_in(user)
    assert client.get(ACCOUNT_URL).status_code == 200
    response = client.post(ACCOUNT_URL, {"first_name": " Juan ", "last_name": "Dela  Cruz"}, follow=True)
    user.refresh_from_db()
    assert (user.first_name, user.last_name) == ("Juan", "Dela Cruz")
    assert "Your name was saved." in response.content.decode()


def test_invalid_name_is_shown_and_not_saved():
    user = make("juandelacruz@dict.gov.ph", first="Juan", last="Cruz")
    response = signed_in(user).post(ACCOUNT_URL, {"first_name": "Juan", "last_name": "Cruz99"})
    assert response.status_code == 200
    assert "Last name can only contain letters" in response.content.decode()
    user.refresh_from_db()
    assert user.last_name == "Cruz"


def test_admins_have_no_account_page():
    admin = make("govfleetadmin01@dict.gov.ph", Role.ADMIN)
    assert signed_in(admin).get(ACCOUNT_URL).status_code == 403


def test_account_page_requires_sign_in():
    assert Client().get(ACCOUNT_URL).status_code == 302


def test_top_bar_links_to_account_and_nags_until_named():
    user = make("juandelacruz@dict.gov.ph")
    page = signed_in(user).get(reverse("reservations:my-requests")).content.decode()
    assert f'href="{ACCOUNT_URL}"' in page and "Your account has no name yet." in page
    set_name(user, "Juan", "Dela Cruz")
    page = signed_in(user).get(reverse("reservations:my-requests")).content.decode()
    assert "Juan Dela Cruz" in page and "Your account has no name yet." not in page


def test_admin_top_bar_has_no_account_link_or_nag():
    admin = make("govfleetadmin01@dict.gov.ph", Role.ADMIN)
    page = signed_in(admin).get(reverse("reservations:calendar")).content.decode()
    assert ACCOUNT_URL not in page and "Your account has no name yet." not in page


# --- Sign-up names (sent with the first sign-in) --------------------------------------

@pytest.fixture
def csrf_client():
    client = Client(enforce_csrf_checks=True)
    client.get(reverse("login"))
    return client


def post_session(client, **extra):
    return client.post(
        SESSION_URL, {"idToken": "good-token", **extra},
        content_type="application/json", HTTP_X_CSRFTOKEN=client.cookies["csrftoken"].value,
    )


def test_signup_name_is_saved_on_first_sign_in(csrf_client, firebase_token):
    with firebase_token():
        assert post_session(csrf_client, first_name="Juan", last_name="Dela Cruz").status_code == 200
    user = User.objects.get(email=USER_EMAIL)
    assert full_name(user) == "Juan Dela Cruz"


def test_signup_name_never_overwrites_an_existing_name(csrf_client, firebase_token):
    with firebase_token():
        post_session(csrf_client, first_name="Juan", last_name="Dela Cruz")
        post_session(csrf_client, first_name="Someone", last_name="Else")
    assert full_name(User.objects.get(email=USER_EMAIL)) == "Juan Dela Cruz"


def test_invalid_signup_name_does_not_block_sign_in(csrf_client, firebase_token):
    with firebase_token():
        assert post_session(csrf_client, first_name="<script>", last_name="x").status_code == 200
    assert full_name(User.objects.get(email=USER_EMAIL)) == ""


def test_signup_form_has_name_fields():
    page = Client().get(reverse("login")).content.decode()
    assert 'id="signup-first-name"' in page and 'id="signup-last-name"' in page


# --- create_user / admin / API ----------------------------------------------------------

def test_create_user_with_names():
    with mock.patch("accounts.services.account_service.AccountService.provision_user") as provision:
        user = make("mariaclara@dost.gov.ph")
        provision.return_value = (user, "https://example.test/link")
        call_command("create_user", "mariaclara@dost.gov.ph", "--first-name", "Maria", "--last-name", "Clara",
                     stdout=StringIO())
    assert full_name(User.objects.get(pk=user.pk)) == "Maria Clara"


@pytest.mark.parametrize("args", [["--first-name", "Maria"], ["--first-name", "M4ria", "--last-name", "Clara"]])
def test_create_user_rejects_bad_names_before_creating(args):
    with mock.patch("accounts.services.account_service.AccountService.provision_user") as provision:
        with pytest.raises(CommandError):
            call_command("create_user", "mariaclara@dost.gov.ph", *args, stdout=StringIO())
    provision.assert_not_called()


def test_me_api_returns_names():
    user = make("juandelacruz@dict.gov.ph", first="Juan", last="Dela Cruz")
    data = signed_in(user).get(reverse("api-me")).json()
    assert data["first_name"] == "Juan" and data["last_name"] == "Dela Cruz"


def test_admin_user_list_shows_and_edits_names():
    admin = make("govfleetadmin01@dict.gov.ph", Role.ADMIN)
    user = make("juandelacruz@dict.gov.ph", first="Juan", last="Dela Cruz")
    client = signed_in(admin)
    assert "Juan Dela Cruz" in client.get(reverse("admin:auth_user_changelist")).content.decode()
    change = client.get(reverse("admin:auth_user_change", args=[user.pk])).content.decode()
    assert 'name="first_name"' in change and 'name="last_name"' in change
