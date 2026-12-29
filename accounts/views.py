import functools
import logging
import re
import time
from datetime import timedelta

from django.conf import settings
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.mail import send_mail
from django.db import IntegrityError
from django.db.models import Q
from django.db.models import F
from django.http import JsonResponse
from django.utils.crypto import constant_time_compare, salted_hmac
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods

from swiftpass.http import error, parse_body

from . import authz
from .jwt import clear_session_cookie, decode_user, issue_token, request_token, set_session_cookie
from .models import User
from .throttle import throttle

log = logging.getLogger(__name__)

EMAIL_RE = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")
PHONE_RE = re.compile(r"^\+?\d{7,15}$")


def is_valid_email(value):
    return len(value or "") <= 254 and bool(EMAIL_RE.match(value or ""))


def is_valid_phone(value):
    return bool(PHONE_RE.match(value or ""))


def _login_key(request):
    ident = (parse_body(request) or {}).get("identifier")
    return ident.strip().lower()[:100] if isinstance(ident, str) else ""


def require_auth(view):
    @functools.wraps(view)
    def wrapped(request, *args, **kwargs):
        token, _ = request_token(request)
        if not token:
            return error(401, "unauthorised", "Sign in required.")
        user = decode_user(token)
        if not user:
            return error(401, "unauthorised", "Session expired — sign in again.")
        request.user_id, request.auth_user = user.id, user
        return view(request, *args, **kwargs)

    return wrapped


def require_admin(view):
    @functools.wraps(view)
    @require_auth
    def wrapped(request, *args, **kwargs):
        user = request.auth_user
        if not authz.is_admin(user.id):
            return error(403, "unauthorised", "Admin access required.")
        request.admin_user = user
        return view(request, *args, **kwargs)

    return wrapped


def require_staff(view):
    """Anyone who can operate at least one provider (admins can operate all). Sets
    request.staff_provider_ids; views still check the specific occurrence they touch."""

    @functools.wraps(view)
    @require_auth
    def wrapped(request, *args, **kwargs):
        user = request.auth_user
        provider_ids = authz.staff_provider_ids(user.id)
        if not provider_ids:
            return error(403, "unauthorised", "Staff access required.")
        request.admin_user = user
        request.staff_provider_ids = provider_ids
        return view(request, *args, **kwargs)

    return wrapped


def require_company(view):
    """A company's own staff. Sets request.company_ids; views must filter everything by it."""

    @functools.wraps(view)
    @require_auth
    def wrapped(request, *args, **kwargs):
        company_ids = authz.operator_provider_ids(request.auth_user.id)
        if not company_ids:
            return error(403, "unauthorised", "Company access required.")
        request.company_ids = company_ids
        return view(request, *args, **kwargs)

    return wrapped


@csrf_exempt
@require_http_methods(["POST"])
@throttle("register", limit=10, window=3600)
def register(request):
    body = parse_body(request) or {}
    full_name = body.get("fullName")
    identifier = body.get("identifier")
    identifier = identifier.strip() if isinstance(identifier, str) else ""
    password = body.get("password")

    if not full_name or not isinstance(full_name, str) or len(full_name.strip()) < 2:
        return error(400, "validation_failed", "Full name is required.")
    if not password or not isinstance(password, str) or len(password) < 8:
        return error(400, "validation_failed", "Password must be at least 8 characters.")

    is_email = is_valid_email(identifier)
    is_phone = is_valid_phone(identifier)
    if not is_email and not is_phone:
        return error(400, "validation_failed", "Enter a valid email or phone number.")

    if is_email:
        identifier = identifier.lower()
    lookup = Q(email__iexact=identifier) if is_email else Q(phone_e164=identifier)
    if User.objects.filter(lookup).exists():
        return error(409, "idempotency_conflict", "An account with that email or phone already exists.")

    user = User(
        email=identifier if is_email else None,
        phone_e164=identifier if is_phone else None,
        full_name=full_name.strip(),
    )
    try:
        validate_password(password, user=user)
    except ValidationError as e:
        return error(400, "validation_failed", " ".join(e.messages))
    user.set_password(password)
    try:
        user.save()
    except IntegrityError:  # a double submit won the race between the check above and this save
        return error(409, "idempotency_conflict", "An account with that email or phone already exists.")

    token = issue_token(user)
    return set_session_cookie(JsonResponse({"token": token, "user": user.to_public_dict()}, status=201), token)


@csrf_exempt
@require_http_methods(["POST"])
@throttle("login-ip", limit=30, window=900)
@throttle("login-id", limit=5, window=900, key_func=_login_key)
def login(request):
    body = parse_body(request) or {}
    identifier = body.get("identifier")
    identifier = identifier.strip() if isinstance(identifier, str) else ""
    password = body.get("password")

    if not identifier or not password:
        return error(400, "validation_failed", "Enter your email/phone and password.")

    user = User.objects.filter(Q(email__iexact=identifier) | Q(phone_e164=identifier)).first()
    if not user or not user.check_password(password):
        return error(401, "unauthorised", "Incorrect email/phone or password.")

    token = issue_token(user)
    return set_session_cookie(JsonResponse({"token": token, "user": user.to_public_dict()}), token)


RESET_WINDOW = 600  # a code works for 10 to 20 minutes


def _reset_code(user, bucket):
    """Derived, so nothing is stored. It stops working once the password (or token_version) changes."""
    digest = salted_hmac("password-reset", f"{user.id}:{user.password_hash}:{user.token_version}:{bucket}",
                         secret=settings.JWT_SECRET, algorithm="sha256").digest()
    return f"{int.from_bytes(digest[:8], 'big') % 1_000_000:06d}"


@csrf_exempt
@require_http_methods(["POST"])
@throttle("forgot-ip", limit=10, window=3600)
@throttle("forgot-id", limit=3, window=900, key_func=_login_key, per_ip=False)
def forgot_password(request):
    """Emails a reset code. The answer is the same whether or not the account exists."""
    identifier = (parse_body(request) or {}).get("identifier")
    identifier = identifier.strip().lower() if isinstance(identifier, str) else ""
    if not is_valid_email(identifier):
        return error(400, "validation_failed", "Enter the email of your account.")
    user = User.objects.filter(email__iexact=identifier).first()
    if user:
        code = _reset_code(user, int(time.time() // RESET_WINDOW))
        try:
            send_mail("Your Swiftpass password code",
                      f"Your code is {code}. It works for 10 minutes.\n\nIf you did not ask for it, ignore this email.",
                      None, [user.email])
        except Exception:  # an error here would show which emails have accounts
            log.exception("Could not send the password reset email")
    return JsonResponse({"ok": True})


@csrf_exempt
@require_http_methods(["POST"])
@throttle("reset-ip", limit=30, window=900)
@throttle("reset-id", limit=5, window=900, key_func=_login_key, per_ip=False)
def reset_password(request):
    body = parse_body(request) or {}
    identifier, code, password = (body.get(k) if isinstance(body.get(k), str) else "" for k in ("identifier", "code", "password"))
    user = User.objects.filter(email__iexact=identifier.strip()).first() if identifier.strip() else None
    now = int(time.time() // RESET_WINDOW)
    if not user or not any(constant_time_compare(code.strip(), _reset_code(user, b)) for b in (now, now - 1)):
        return error(400, "validation_failed", "That code is wrong or has expired.")
    if len(password) < 8:
        return error(400, "validation_failed", "Password must be at least 8 characters.")
    try:
        validate_password(password, user=user)
    except ValidationError as e:
        return error(400, "validation_failed", " ".join(e.messages))
    user.set_password(password)
    user.token_version += 1  # signs out every other device
    user.save(update_fields=["password_hash", "token_version"])

    token = issue_token(user)
    return set_session_cookie(JsonResponse({"token": token, "user": user.to_public_dict()}), token)


@csrf_exempt
@require_http_methods(["POST"])
@require_auth
def logout(request):
    """Revokes every token issued to this user so far."""
    User.objects.filter(id=request.user_id).update(token_version=F("token_version") + 1)
    return clear_session_cookie(JsonResponse({"ok": True}))


@csrf_exempt
@require_http_methods(["POST"])
@require_auth
def agent_token(request):
    """A 10-minute bearer token for the voice agent, which calls this API on the traveller's behalf.
    The browser never holds the long-lived session token: that one is an httpOnly cookie."""
    return JsonResponse({"token": issue_token(request.auth_user, ttl=timedelta(minutes=10))})


@require_http_methods(["GET"])
def me(request):
    """Who is signed in. A visitor with no session at all is a normal guest, so that is 200 with no user (a 401 in every guest's console);
    a session that is present but rejected is still 401."""
    if not request_token(request)[0]:
        return JsonResponse({"user": None})
    return _me(request)


@require_auth
def _me(request):
    return JsonResponse({"user": request.auth_user.to_public_dict()})


@require_http_methods(["GET"])
@require_auth
def preferences(request):
    return JsonResponse(request.auth_user.preferences or {})
