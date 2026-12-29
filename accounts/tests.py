import re
from unittest.mock import patch

from django.core import mail
from django.test import TestCase, override_settings

from accounts import authz

from .jwt import COOKIE_NAME, issue_token
from .models import User

CSRF = {"HTTP_X_REQUESTED_WITH": "swiftpass"}


@override_settings(DEBUG=True)
class SessionCookieTests(TestCase):
    def register(self):
        return self.client.post(
            "/v1/auth/register",
            {"fullName": "Test User", "identifier": "cookie@example.com", "password": "S3cure-pass-phrase"},
            content_type="application/json",
        )

    def test_login_sets_httponly_samesite_cookie(self):
        res = self.register()
        self.assertEqual(res.status_code, 201)
        cookie = res.cookies[COOKIE_NAME]
        self.assertTrue(cookie["httponly"])
        self.assertEqual(cookie["samesite"], "Lax")

    def test_cookie_authenticates_reads(self):
        self.register()
        self.assertEqual(self.client.get("/v1/auth/me").status_code, 200)

    def test_cookie_post_without_csrf_header_is_rejected(self):
        self.register()
        self.assertEqual(self.client.post("/v1/auth/agent-token", content_type="application/json").status_code, 401)
        self.assertEqual(self.client.post("/v1/auth/agent-token", content_type="application/json", **CSRF).status_code, 200)

    def test_agent_token_is_a_working_bearer(self):
        self.register()
        token = self.client.post("/v1/auth/agent-token", content_type="application/json", **CSRF).json()["token"]
        fresh = self.client_class()
        self.assertEqual(fresh.get("/v1/auth/me", HTTP_AUTHORIZATION=f"Bearer {token}").status_code, 200)

    def test_bearer_still_works_without_cookie(self):
        token = self.register().json()["token"]
        fresh = self.client_class()
        self.assertEqual(fresh.get("/v1/auth/me", HTTP_AUTHORIZATION=f"Bearer {token}").status_code, 200)

    def test_logout_clears_cookie_and_revokes(self):
        token = self.register().json()["token"]
        res = self.client.post("/v1/auth/logout", content_type="application/json", **CSRF)
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.cookies[COOKIE_NAME].value, "")
        self.assertEqual(self.client_class().get("/v1/auth/me", HTTP_AUTHORIZATION=f"Bearer {token}").status_code, 401)

    def test_stale_cookie_is_a_guest_on_cart_routes(self):
        self.register()
        User.objects.update(token_version=99)  # revoke
        res = self.client.post("/v1/carts", {}, content_type="application/json", HTTP_X_GUEST_KEY="g" * 24, **CSRF)
        self.assertEqual(res.status_code, 201)


class GuestMeTests(TestCase):
    def test_no_session_is_a_guest_not_an_error(self):
        res = self.client_class().get("/v1/auth/me")
        self.assertEqual((res.status_code, res.json()), (200, {"user": None}))


class StaffLookupTests(TestCase):
    """OpenFGA rejects more than 100 contextual tuples, so the staff lookup must send none."""

    def test_admin_gets_every_provider_without_contextual_tuples(self):
        with patch("accounts.authz.is_admin", return_value=True), patch("accounts.authz._all_provider_ids", return_value=["p"] * 450), \
                patch("accounts.authz._request") as request:
            self.assertEqual(len(authz._staff_provider_ids("u")), 450)
        request.assert_not_called()

    def test_staff_gets_direct_grants_only(self):
        with patch("accounts.authz.is_admin", return_value=False), patch("accounts.authz.store_id", return_value="s"), \
                patch("accounts.authz._request", return_value={"objects": ["provider:a"]}) as request:
            self.assertEqual(authz._staff_provider_ids("u"), ["a"])
        for call in request.call_args_list:
            self.assertNotIn("contextual_tuples", call.args[2])


class PasswordResetTests(TestCase):
    def setUp(self):
        self.user = User(email="reset@example.com", full_name="Reset User")
        self.user.set_password("Old-pass-phrase-1")
        self.user.save()

    def post(self, path, **body):
        return self.client.post(f"/v1/auth/{path}", body, content_type="application/json")

    def code(self):
        self.post("forgot-password", identifier="Reset@example.com")
        return re.search(r"\d{6}", mail.outbox[-1].body).group()

    def test_code_sets_a_new_password_once_and_revokes_old_tokens(self):
        old = issue_token(self.user)
        code = self.code()
        res = self.post("reset-password", identifier="reset@example.com", code=code, password="New-pass-phrase-2")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(self.client_class().get("/v1/auth/me", HTTP_AUTHORIZATION=f"Bearer {old}").status_code, 401)
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password("New-pass-phrase-2"))
        again = self.post("reset-password", identifier="reset@example.com", code=code, password="Third-pass-phrase-3")
        self.assertEqual(again.status_code, 400)

    def test_unknown_email_gets_the_same_answer_and_no_mail(self):
        res = self.post("forgot-password", identifier="nobody@example.com")
        self.assertEqual((res.status_code, res.json(), len(mail.outbox)), (200, {"ok": True}, 0))

    def test_guessing_is_limited_per_account_from_any_address(self):
        statuses = [
            self.client.post("/v1/auth/reset-password", {"identifier": "reset@example.com", "code": "x", "password": "p"},
                             content_type="application/json", REMOTE_ADDR=f"10.0.0.{i}").status_code
            for i in range(6)
        ]
        self.assertEqual(statuses, [400] * 5 + [429])
