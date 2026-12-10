"""Exercise staff authentication without loading .env or contacting services."""

import importlib.util
import os
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch


BASE_URL = "https://localhost"
LOGIN = "/clinician/login"
LOGOUT = "/clinician/logout"
STAFF_PAGES = ("/clinician", "/clinician/patients", "/clinician/encounter/example")
FICTIONAL_SESSION = SimpleNamespace(access_token="simulated-session", expires_in=300)


class AuthTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        """Import and configure an isolated Flask application while credential loading and external clients are mocked."""
        spec = importlib.util.spec_from_file_location(
            "u_screen_auth_test_app", Path(__file__).with_name("app.py")
        )
        cls.module = importlib.util.module_from_spec(spec)
        with (
            patch.dict(os.environ, {
                "SUPABASE_URL": "https://supabase.invalid",
                "SUPABASE_KEY": "simulated-data-client",
                "FLASK_SECRET_KEY": "simulated-test-only-signing-key",
            }, clear=True),
            patch("dotenv.load_dotenv"),
            patch("supabase.create_client"),
            patch("openai.OpenAI"),
        ):
            spec.loader.exec_module(cls.module)
        cls.module.app.config.update(TESTING=True)

    def setUp(self):
        """Prepare the Flask test client and mock provider state needed by this group of tests."""
        self.browser = self.module.app.test_client()
        self.database = Mock()
        self.database.table.return_value.select.return_value.order.return_value.execute.return_value = (
            SimpleNamespace(data=[])
        )
        self.database.table.return_value.select.return_value.execute.return_value = (
            SimpleNamespace(data=[])
        )
        self.password_auth = Mock()
        self.start_patch(patch.object(self.module, "supabase", self.database))
        self.start_patch(
            patch.object(self.module, "create_client", return_value=SimpleNamespace(auth=self.password_auth))
        )
        self.start_patch(patch.dict(os.environ, {"SUPABASE_AUTH_KEY": "simulated-auth-client"}))

    def start_patch(self, patcher):
        # unittest.TestCase.enterContext was introduced in Python 3.11.
        """Start patcher now and register its cleanup for the end of the test."""
        self.addCleanup(patcher.stop)
        patcher.start()

    def csrf_token(self, page):
        """Load page and return its current form token from the test client’s signed session."""
        response = self.browser.get(page, base_url=BASE_URL)
        self.assertEqual(response.status_code, 200)
        with self.browser.session_transaction(base_url=BASE_URL) as session:
            return session["csrf_token"]


class ClinicianAuthTests(AuthTestCase):
    def login(self, role):
        """Stub the supplied staff role and submit a sign-in form through the Flask test client."""
        user = SimpleNamespace(app_metadata={"role": role}, user_metadata={"role": "admin"})
        self.password_auth.sign_in_with_password.return_value = SimpleNamespace(
            user=user, session=FICTIONAL_SESSION
        )
        self.database.auth.get_user.return_value = SimpleNamespace(user=user)
        return self.browser.post(LOGIN, base_url=BASE_URL, data={
            "email": "staff@example.test",
            "password": "fictional-password",
            "role": "admin",
            "csrf_token": self.csrf_token(LOGIN),
        })

    def test_staff_can_sign_in_and_open_dashboard(self):
        """Verify that staff can sign in and open dashboard."""
        for role in ("clinician", "admin"):
            with self.subTest(role=role):
                self.browser = self.module.app.test_client()
                response = self.login(role)
                self.assertEqual((response.status_code, response.location), (302, "/clinician"))
                cookie = next(
                    header for header in response.headers.getlist("Set-Cookie")
                    if header.startswith(f"{self.module.STAFF_COOKIE}=")
                )
                for attribute in ("Secure", "HttpOnly", "SameSite=Lax", "Path=/clinician"):
                    self.assertIn(attribute, cookie)
                dashboard = self.browser.get(response.location, base_url=BASE_URL)
                self.assertEqual(dashboard.status_code, 200)
                self.database.auth.get_user.assert_called_with(FICTIONAL_SESSION.access_token)

    def test_failed_login_does_not_set_staff_cookie_or_display_provider_error(self):
        """Verify that failed login does not set staff cookie or display provider error."""
        self.password_auth.sign_in_with_password.side_effect = RuntimeError("provider error marker")
        response = self.login("clinician")
        self.assertEqual(response.status_code, 401)
        self.assertNotIn(b"provider error marker", response.data)
        self.assertIsNone(self.browser.get_cookie(self.module.STAFF_COOKIE, path="/clinician"))
        self.database.table.assert_not_called()

    def test_stale_login_form_returns_a_fresh_form_without_calling_supabase(self):
        """Verify that stale login form returns a fresh form without calling supabase."""
        response = self.browser.post(LOGIN, base_url=BASE_URL, data={
            "csrf_token": "stale-form",
            "email": "staff@example.test",
            "password": "fictional-password",
        })
        self.assertEqual(response.status_code, 400)
        self.assertIn(b"try this fresh form", response.data)
        self.assertIsNotNone(self.browser.get_cookie("u_screen_session"))
        self.password_auth.sign_in_with_password.assert_not_called()
        self.assertEqual(self.login("admin").status_code, 302)

    def test_unauthenticated_clinician_requests_redirect_but_intake_is_public(self):
        """Verify that unauthenticated clinician requests redirect but intake is public."""
        for method, path in [("GET", path) for path in STAFF_PAGES] + [("POST", LOGOUT)]:
            with self.subTest(method=method, path=path):
                response = self.browser.open(path, method=method, base_url=BASE_URL)
                self.assertEqual((response.status_code, response.location), (302, LOGIN))
        self.assertEqual(self.browser.get("/", base_url=BASE_URL).status_code, 200)
        self.database.auth.get_user.assert_not_called()
        self.database.table.assert_not_called()

    def test_untrusted_role_values_do_not_grant_access(self):
        """Verify that untrusted role values do not grant access."""
        response = self.login("patient")
        self.assertEqual(response.status_code, 403)
        self.assertIsNone(self.browser.get_cookie(self.module.STAFF_COOKIE, path="/clinician"))
        self.browser.set_cookie(self.module.STAFF_COOKIE, FICTIONAL_SESSION.access_token, path="/clinician")
        for path in STAFF_PAGES:
            with self.subTest(path=path):
                response = self.browser.get(f"{path}?role=admin", base_url=BASE_URL)
                self.assertEqual(response.status_code, 403)
        self.database.table.assert_not_called()

    def test_invalid_staff_token_redirects_without_querying_records(self):
        """Verify that invalid staff token redirects without querying records."""
        self.browser.set_cookie(self.module.STAFF_COOKIE, "simulated-expired-session", path="/clinician")
        self.database.auth.get_user.side_effect = RuntimeError("verification failed")
        response = self.browser.get("/clinician/encounter/example", base_url=BASE_URL)
        self.assertEqual((response.status_code, response.location), (302, LOGIN))
        self.database.table.assert_not_called()

    def test_logout_requires_csrf_and_clears_staff_cookie(self):
        """Verify that logout requires CSRF and clears staff cookie."""
        self.assertEqual(self.login("clinician").status_code, 302)
        token = self.csrf_token("/clinician")
        self.assertEqual(self.browser.post(LOGOUT, base_url=BASE_URL).status_code, 400)
        self.assertIsNotNone(self.browser.get_cookie(self.module.STAFF_COOKIE, path="/clinician"))

        response = self.browser.post(LOGOUT, base_url=BASE_URL, data={"csrf_token": token})
        self.assertEqual((response.status_code, response.location), (302, LOGIN))
        self.assertIsNone(self.browser.get_cookie(self.module.STAFF_COOKIE, path="/clinician"))
        response = self.browser.get("/clinician", base_url=BASE_URL)
        self.assertEqual((response.status_code, response.location), (302, LOGIN))

    def submit_recovery(self, token_hash="simulated-recovery-link"):
        """Submit the fictional recovery token and matching password through the staff reset form."""
        path = "/clinician/reset-password"
        password = "fictional-new-password"
        return self.browser.post(path, base_url=BASE_URL, data={
            "csrf_token": self.csrf_token(path),
            "token_hash": token_hash,
            "password": password,
            "confirm_password": password,
        })

    def test_recovery_email_uses_the_local_callback_and_generic_response(self):
        """Verify that recovery email uses the local callback and generic response."""
        path = "/clinician/forgot-password"
        data = {"email": "staff@example.test", "csrf_token": self.csrf_token(path)}
        response = self.browser.post(path, base_url=BASE_URL, data=data)
        self.assertEqual(response.status_code, 200)
        self.password_auth.reset_password_for_email.assert_called_once_with(
            "staff@example.test", {"redirect_to": "http://127.0.0.1:5051/clinician/reset-password"}
        )
        self.password_auth.reset_password_for_email.side_effect = RuntimeError("provider marker")
        failed_response = self.browser.post(path, base_url=BASE_URL, data=data)
        self.assertEqual(failed_response.data, response.data)

    def test_valid_recovery_link_updates_password_without_signing_staff_in(self):
        """Verify that valid recovery link updates password without signing staff in."""
        user = SimpleNamespace(app_metadata={"role": "admin"})
        self.password_auth.verify_otp.return_value = SimpleNamespace(
            session=FICTIONAL_SESSION, user=user
        )
        response = self.submit_recovery()
        self.assertEqual((response.status_code, response.location),
                         (303, "/clinician/login?password_updated=1"))
        self.password_auth.verify_otp.assert_called_once_with({
            "token_hash": "simulated-recovery-link", "type": "recovery"
        })
        self.password_auth.update_user.assert_called_once_with({"password": "fictional-new-password"})
        self.assertIsNone(self.browser.get_cookie(self.module.STAFF_COOKIE, path="/clinician"))
        self.assertEqual(self.browser.get("/clinician", base_url=BASE_URL).location, LOGIN)
        self.assertEqual(response.headers["Referrer-Policy"], "no-referrer")
        self.assertEqual(response.headers["Cache-Control"], "no-store")

    def test_expired_and_invalid_recovery_links_never_update_password(self):
        """Verify that expired and invalid recovery links never update password."""
        from supabase_auth.errors import AuthApiError

        for code in ("otp_expired", "validation_failed"):
            with self.subTest(code=code):
                self.password_auth.verify_otp.side_effect = AuthApiError("provider marker", 403, code)
                response = self.submit_recovery()
                self.assertEqual(response.status_code, 400)
                self.assertIn(b"invalid or expired", response.data)
                self.assertNotIn(b"provider marker", response.data)
                self.assertNotIn(b"simulated-recovery-link", response.data)
        self.password_auth.update_user.assert_not_called()

    def test_missing_recovery_token_never_contacts_supabase(self):
        """Verify that missing recovery token never contacts supabase."""
        response = self.submit_recovery(token_hash="")
        self.assertEqual(response.status_code, 400)
        self.password_auth.verify_otp.assert_not_called()
        self.password_auth.update_user.assert_not_called()

    def test_non_staff_recovery_session_cannot_update_password(self):
        """Verify that non staff recovery session cannot update password."""
        self.password_auth.verify_otp.return_value = SimpleNamespace(
            session=FICTIONAL_SESSION, user=SimpleNamespace(app_metadata={"role": "patient"})
        )
        self.assertEqual(self.submit_recovery().status_code, 403)
        self.password_auth.update_user.assert_not_called()

    def test_recovery_post_requires_csrf(self):
        """Verify that recovery post requires CSRF."""
        response = self.browser.post("/clinician/reset-password", base_url=BASE_URL)
        self.assertEqual(response.status_code, 400)
        self.password_auth.verify_otp.assert_not_called()
