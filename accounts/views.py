"""Sign-in pages and endpoints. Verification and role rules live in services/."""

import logging

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import login, logout
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import HttpResponseRedirect
from django.shortcuts import redirect, render, resolve_url
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme, urlencode
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.decorators.http import require_POST
from rest_framework import status
from rest_framework.authentication import SessionAuthentication
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView

from .models import Role
from .services.account_service import AccountService, role_of
from .services.exceptions import AccountError
from .services.names import InvalidName, full_name, set_name

logger = logging.getLogger("govfleet.auth")

SESSION_BACKEND = "django.contrib.auth.backends.ModelBackend"


def _safe_next(request, value):
    if value and url_has_allowed_host_and_scheme(
        value, allowed_hosts={request.get_host()}, require_https=request.is_secure()
    ):
        return value
    return resolve_url(settings.LOGIN_REDIRECT_URL)


@ensure_csrf_cookie
def login_page(request):
    next_url = _safe_next(request, request.GET.get("next"))
    if request.user.is_authenticated and "signed_out" not in request.GET:
        return HttpResponseRedirect(next_url)
    context = {
        "next_url": next_url,
        "firebase_config": settings.FIREBASE_WEB_CONFIG,
        "firebase_configured": all(settings.FIREBASE_WEB_CONFIG.values()),
    }
    return render(request, "accounts/login.html", context)


class SessionLoginView(APIView):
    """POST /accounts/session/ {"idToken": "..."} -> Django session.

    The token must be fresh (signed in within the last 5 minutes). CSRF is
    enforced to prevent login CSRF. Rate-limited per client.
    """

    authentication_classes = []
    permission_classes = [AllowAny]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "auth_session"

    def post(self, request):
        SessionAuthentication().enforce_csrf(request)  # raises 403 on failure

        token = request.data.get("idToken") if isinstance(request.data, dict) else None
        if not isinstance(token, str) or not token:
            return Response(
                {"idToken": ["This field is required."]}, status=status.HTTP_400_BAD_REQUEST
            )
        try:
            user = AccountService.authenticate_token(token, require_recent_sign_in=True)
        except AccountError as exc:
            return Response({"detail": exc.message, "code": exc.code}, status=exc.status)

        login(request._request, user, backend=SESSION_BACKEND)
        _save_signup_name(user, request.data.get("first_name"), request.data.get("last_name"))
        next_url = _safe_next(request._request, request.data.get("next"))
        return Response({"redirect": next_url, "role": role_of(user)})


def _save_signup_name(user, first_name, last_name):
    """Names typed on the sign-up form arrive with the first sign-in. Saved
    only if the account has no name yet, and only for Users and Schedulers;
    an invalid name never blocks sign-in (it can be fixed on My account)."""
    if not first_name or not last_name or full_name(user) or role_of(user) == Role.ADMIN:
        return
    try:
        set_name(user, str(first_name), str(last_name))
    except InvalidName:
        logger.info("Ignored an invalid sign-up name for %s", user.email)


@login_required
def account_page(request):
    """My account: Users and Schedulers set the name staff see on their requests."""
    if role_of(request.user) == Role.ADMIN:
        raise PermissionDenied  # shared admin mailboxes have no personal name
    errors = {}
    values = {"first_name": request.user.first_name, "last_name": request.user.last_name}
    if request.method == "POST":
        values = {key: request.POST.get(key, "") for key in values}
        try:
            set_name(request.user, values["first_name"], values["last_name"])
        except InvalidName as exc:
            field = "last_name" if str(exc).startswith("Last name") else "first_name"
            errors[field] = str(exc)
        else:
            messages.success(request, "Your name was saved.")
            return redirect("account")
    return render(request, "accounts/account.html", {"values": values, "errors": errors})


@require_POST
def logout_view(request):
    logout(request)
    # The login page also signs the browser out of Firebase when it sees this flag.
    return redirect(f"{reverse('login')}?signed_out=1")


class MeView(APIView):
    """GET /api/me/ — the signed-in account and its role."""

    def get(self, request):
        user = request.user
        profile = getattr(user, "profile", None)
        return Response(
            {
                "email": user.email,
                "role": role_of(user),
                "agency": profile.agency if profile else "",
                "display_name": profile.display_name if profile else "",
                "first_name": user.first_name,
                "last_name": user.last_name,
            }
        )


def admin_login(request, extra_context=None):
    """Replaces the Django admin's password form: sign in with Firebase instead.

    Django admin sends signed-out visitors to /admin/login/?next=<page>, so
    the page to return to is that `next`, not this URL.
    """
    target = request.GET.get("next")
    if not (target and url_has_allowed_host_and_scheme(
        target, allowed_hosts={request.get_host()}, require_https=request.is_secure()
    )):
        target = reverse("admin:index")
    if request.user.is_authenticated:
        if request.user.is_active and request.user.is_staff:
            return redirect(target)  # an Admin who just signed in
        raise PermissionDenied  # signed in, but not an Admin
    # Encode the target so its own query string (e.g. ?q=x&o=1) survives.
    return redirect(f"{reverse('login')}?{urlencode({'next': target})}")
