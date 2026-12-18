"""Patient authentication and guest regression tests with fictional accounts."""

import re
from types import SimpleNamespace
from unittest.mock import Mock

from supabase_auth.errors import AuthApiError

from test_clinician_auth import AuthTestCase, BASE_URL, FICTIONAL_SESSION


EMAIL = "patient@example.test"
PASSWORD = "fictional-patient-password"
REGISTER = "/patient/register"
LOGIN = "/patient/login"
CONFIRM = "/patient/confirm"
LOGOUT = "/patient/logout"
FORGOT_PASSWORD = "/patient/forgot-password"
RESET_PASSWORD = "/patient/reset-password"
DASHBOARD = "/patient/dashboard"
PATIENT_INTAKE = "/patient/intake"
PATIENT_ID = "aaaaaaaa-aaaa-4aaa-aaaa-aaaaaaaaaaaa"
ENCOUNTER_ID = "bbbbbbbb-bbbb-4bbb-bbbb-bbbbbbbbbbbb"


class PatientAuthTests(AuthTestCase):
    def post_form(self, path, fields, token_page=None):
        """Submit fields to path with a CSRF token from the chosen token page."""
        return self.browser.post(path, base_url=BASE_URL, data={
            **fields, "csrf_token": self.csrf_token(token_page or path)
        })

    def patient(self, role=None, confirmed=True):
        """Build a fictional Supabase user with the supplied role and confirmation state."""
        return SimpleNamespace(
            id=PATIENT_ID,
            email_confirmed_at="2026-11-30T12:00:00Z" if confirmed else None,
            app_metadata={"role": role} if role else {},
            user_metadata={"role": "admin"},
        )

    def configure_login(self, user):
        """Configure the mocked Supabase login and token lookup for user."""
        self.password_auth.sign_in_with_password.return_value = SimpleNamespace(
            session=FICTIONAL_SESSION, user=user
        )
        self.password_auth.get_user.return_value = SimpleNamespace(user=user)

    def test_registration_sends_signup_request_without_role_and_requires_confirmation(self):
        """Verify that registration sends signup request without role and requires confirmation."""
        self.password_auth.sign_up.return_value = SimpleNamespace(session=None, user=self.patient(confirmed=False))
        response = self.post_form(REGISTER, {
            "email": EMAIL, "password": PASSWORD, "confirm_password": PASSWORD, "role": "admin"
        })
        self.assertEqual((response.status_code, response.location), (303, CONFIRM))
        self.password_auth.sign_up.assert_called_once_with({
            "email": EMAIL,
            "password": PASSWORD,
            "options": {"email_redirect_to": "http://127.0.0.1:5051/patient/confirm"},
        })
        self.assertIsNone(self.browser.get_cookie(self.module.PATIENT_COOKIE))

    def test_existing_registration_gets_same_confirmation_redirect(self):
        """Verify that existing registration gets same confirmation redirect."""
        self.password_auth.sign_up.side_effect = AuthApiError("provider detail", 422, "user_already_exists")
        response = self.post_form(REGISTER, {"email": EMAIL, "password": PASSWORD, "confirm_password": PASSWORD})
        self.assertEqual((response.status_code, response.location), (303, CONFIRM))
        self.assertNotIn(b"provider detail", response.data)

    def test_registration_rejects_mismatched_passwords(self):
        """Verify that registration rejects mismatched passwords."""
        response = self.post_form(REGISTER, {
            "email": EMAIL, "password": PASSWORD, "confirm_password": "different-fictional-password"
        })
        self.assertEqual(response.status_code, 400)
        self.password_auth.sign_up.assert_not_called()

    def test_confirmation_uses_supabase_code_without_signing_in(self):
        """Verify that confirmation uses supabase code without signing in."""
        self.password_auth.verify_otp.return_value = SimpleNamespace(session=FICTIONAL_SESSION, user=self.patient())
        response = self.post_form(CONFIRM, {"email": EMAIL, "code": "123456"})
        self.assertEqual((response.status_code, response.location), (303, LOGIN))
        self.password_auth.verify_otp.assert_called_once_with({"email": EMAIL, "token": "123456", "type": "email"})
        self.assertIsNone(self.browser.get_cookie(self.module.PATIENT_COOKIE))
        self.assertIn(b"Email confirmed", self.browser.get(LOGIN, base_url=BASE_URL).data)

    def test_expired_confirmation_code_does_not_sign_in(self):
        """Verify that expired confirmation code does not sign in."""
        self.password_auth.verify_otp.side_effect = AuthApiError("provider detail", 403, "otp_expired")
        response = self.post_form(CONFIRM, {"email": EMAIL, "code": "123456"})
        self.assertEqual(response.status_code, 400)
        self.assertNotIn(b"provider detail", response.data)
        self.assertIsNone(self.browser.get_cookie(self.module.PATIENT_COOKIE))

    def test_patient_sign_in_uses_separate_cookie_and_cannot_open_staff_dashboard(self):
        """Verify that patient sign in uses separate cookie and cannot open staff dashboard."""
        self.configure_login(self.patient())
        response = self.post_form(LOGIN, {"email": EMAIL, "password": PASSWORD})
        self.assertEqual((response.status_code, response.location), (303, DASHBOARD))
        self.password_auth.sign_in_with_password.assert_called_once_with({"email": EMAIL, "password": PASSWORD})
        cookie = self.browser.get_cookie(self.module.PATIENT_COOKIE)
        self.assertTrue(cookie.secure and cookie.http_only)
        self.assertEqual(cookie.same_site, "Lax")
        self.assertIsNone(self.browser.get_cookie(self.module.STAFF_COOKIE, path="/clinician"))
        self.assertIn(b"Patient dashboard", self.browser.get("/", base_url=BASE_URL).data)
        self.password_auth.get_user.assert_called_once_with(FICTIONAL_SESSION.access_token)
        response = self.browser.get("/clinician", base_url=BASE_URL)
        self.assertEqual((response.status_code, response.location), (302, "/clinician/login"))
        self.database.table.assert_not_called()

    def test_staff_and_unconfirmed_users_cannot_sign_in_as_patients(self):
        """Verify that staff and unconfirmed users cannot sign in as patients."""
        for user in (self.patient(role="clinician"), self.patient(role="admin"), self.patient(confirmed=False)):
            with self.subTest(role=user.app_metadata, confirmed=bool(user.email_confirmed_at)):
                self.configure_login(user)
                response = self.post_form(LOGIN, {"email": EMAIL, "password": PASSWORD, "role": "patient"})
                self.assertEqual(response.status_code, 403)
                self.assertIsNone(self.browser.get_cookie(self.module.PATIENT_COOKIE))

    def test_expired_patient_cookie_falls_back_to_guest(self):
        """Verify that expired patient cookie falls back to guest."""
        self.browser.set_cookie(self.module.PATIENT_COOKIE, "fictional-expired-session")
        self.password_auth.get_user.side_effect = AuthApiError("provider detail", 401, "bad_jwt")
        response = self.browser.get("/", base_url=BASE_URL)
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Continue as guest", response.data)
        self.assertNotIn(b"Signed in as a patient", response.data)

    def test_patient_logout_requires_csrf_and_preserves_staff_cookie_and_intake_progress(self):
        """Verify that patient logout requires CSRF and preserves staff cookie and intake progress."""
        self.configure_login(self.patient())
        self.assertEqual(self.post_form(LOGIN, {"email": EMAIL, "password": PASSWORD}).status_code, 303)
        self.browser.set_cookie(self.module.STAFF_COOKIE, "fictional-staff-session", path="/clinician")
        with self.browser.session_transaction(base_url=BASE_URL) as state:
            state["encounter_id"] = "fictional-encounter"
        self.assertEqual(self.browser.post(LOGOUT, base_url=BASE_URL).status_code, 400)
        self.password_auth.admin.sign_out.assert_not_called()

        response = self.post_form(LOGOUT, {}, token_page="/")
        self.assertEqual((response.status_code, response.location), (303, "/"))
        self.password_auth.admin.sign_out.assert_called_once_with(FICTIONAL_SESSION.access_token, scope="local")
        self.assertIsNone(self.browser.get_cookie(self.module.PATIENT_COOKIE))
        self.assertIsNotNone(self.browser.get_cookie(self.module.STAFF_COOKIE, path="/clinician"))
        with self.browser.session_transaction(base_url=BASE_URL) as state:
            self.assertEqual(state["encounter_id"], "fictional-encounter")

    def test_guest_can_start_intake_without_authentication(self):
        """Verify that guest can start intake without authentication."""
        page = self.browser.get("/", base_url=BASE_URL)
        self.assertIn(b"Continue as guest", page.data)
        self.database.rpc.return_value.execute.return_value = SimpleNamespace(data=ENCOUNTER_ID)
        with self.browser.session_transaction(base_url=BASE_URL) as state:
            guest_intake_id = state["guest_intake_id"]
            csrf = state["csrf_token"]
        response = self.browser.post("/submit", base_url=BASE_URL, data={
            "csrf_token": csrf,
            "first_name": "Fictional", "last_name": "Patient", "age": "34",
            "guest_intake_id": guest_intake_id, "sex_assigned_at_birth": "female",
            "allergy_status": "unknown", "allergies_current": "1",
        })
        self.assertEqual((response.status_code, response.location), (303, "/screening/resume"))
        self.database.rpc.assert_called_once_with("start_guest_screening", {
            "p_request_id": guest_intake_id, "p_first_name": "Fictional",
            "p_last_name": "Patient", "p_age": 34, "p_sex_assigned_at_birth": "female",
            "p_drug_allergies": {"status": "unknown", "medications": []},
        })
        self.password_auth.get_user.assert_not_called()
        self.password_auth.sign_in_with_password.assert_not_called()

    def test_login_links_to_patient_recovery(self):
        """Verify that login links to patient recovery."""
        response = self.browser.get(LOGIN, base_url=BASE_URL)
        self.assertIn(b'href="/patient/forgot-password"', response.data)
        self.assertIn(b"Forgot Password?", response.data)

    def test_patient_recovery_request_uses_its_own_callback_and_generic_confirmation(self):
        """Verify that patient recovery request uses its own callback and generic confirmation."""
        success = self.post_form(FORGOT_PASSWORD, {"email": EMAIL})
        self.assertEqual(success.status_code, 200)
        self.assertIn(b"If recovery is available", success.data)
        self.password_auth.reset_password_for_email.assert_called_once_with(
            EMAIL, {"redirect_to": "http://127.0.0.1:5051/patient/reset-password"}
        )
        self.password_auth.reset_password_for_email.side_effect = AuthApiError("provider detail", 404, "user_not_found")
        with self.assertNoLogs():
            unknown_account = self.post_form(FORGOT_PASSWORD, {"email": "unknown@example.test"})
        self.assertEqual(unknown_account.status_code, success.status_code)
        self.assertEqual(unknown_account.data, success.data)

    def recovery_form(self, token="fictional-recovery-hash", password=PASSWORD):
        """Build the patient reset form payload for the supplied fictional token and password."""
        return {
            "token_hash": token, "password": password, "confirm_password": password,
        }

    def test_patient_reset_clears_only_patient_session_and_redirects_to_login(self):
        """Verify that patient reset clears only patient session and redirects to login."""
        self.password_auth.verify_otp.return_value = SimpleNamespace(session=FICTIONAL_SESSION, user=self.patient())
        self.browser.set_cookie(self.module.PATIENT_COOKIE, "fictional-existing-patient-session")
        self.browser.set_cookie(self.module.STAFF_COOKIE, "fictional-existing-staff-session", path="/clinician")
        with self.browser.session_transaction(base_url=BASE_URL) as state:
            state["encounter_id"] = ENCOUNTER_ID
            state["patient_encounter_owner"] = PATIENT_ID

        with self.assertNoLogs():
            response = self.post_form(RESET_PASSWORD, self.recovery_form())
        self.assertEqual((response.status_code, response.location), (303, LOGIN))
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        self.assertEqual(response.headers["Referrer-Policy"], "no-referrer")
        self.assertNotIn(b"fictional-recovery-hash", response.data)
        self.assertNotIn(PASSWORD.encode(), response.data)
        self.password_auth.verify_otp.assert_called_once_with({
            "token_hash": "fictional-recovery-hash", "type": "recovery",
        })
        self.password_auth.update_user.assert_called_once_with({"password": PASSWORD})
        self.password_auth.sign_out.assert_called_once_with({"scope": "local"})
        self.assertIsNone(self.browser.get_cookie(self.module.PATIENT_COOKIE))
        self.assertIsNotNone(self.browser.get_cookie(self.module.STAFF_COOKIE, path="/clinician"))
        with self.browser.session_transaction(base_url=BASE_URL) as state:
            self.assertNotIn("encounter_id", state)
            self.assertNotIn("patient_encounter_owner", state)
        self.assertIn(b"Password updated", self.browser.get(LOGIN, base_url=BASE_URL).data)

    def test_invalid_expired_and_reused_patient_links_get_a_safe_retry(self):
        """Verify that invalid expired and reused patient links get a safe retry."""
        for token, error_code in (
            ("fictional-invalid-hash", "validation_failed"),
            ("fictional-expired-hash", "otp_expired"),
            ("fictional-used-hash", "otp_expired"),
        ):
            with self.subTest(case=token):
                self.password_auth.verify_otp.side_effect = AuthApiError("provider detail", 403, error_code)
                with self.assertNoLogs():
                    response = self.post_form(RESET_PASSWORD, self.recovery_form(token=token))
                self.assertEqual(response.status_code, 400)
                self.assertIn(b"Request a new link", response.data)
                self.assertNotIn(token.encode(), response.data)
                self.assertNotIn(b"provider detail", response.data)
        self.password_auth.update_user.assert_not_called()

    def test_patient_reset_rejects_staff_recovery_session(self):
        """Verify that patient reset rejects staff recovery session."""
        self.password_auth.verify_otp.return_value = SimpleNamespace(
            session=FICTIONAL_SESSION, user=self.patient(role="admin"),
        )
        response = self.post_form(RESET_PASSWORD, self.recovery_form())
        self.assertEqual(response.status_code, 403)
        self.password_auth.update_user.assert_not_called()
        self.assertIsNone(self.browser.get_cookie(self.module.PATIENT_COOKIE))

    def test_invalid_password_or_missing_form_token_never_consumes_recovery_link(self):
        """Verify that invalid password or missing form token never consumes recovery link."""
        no_csrf = self.browser.post(RESET_PASSWORD, base_url=BASE_URL, data=self.recovery_form())
        self.assertEqual(no_csrf.status_code, 400)
        for fields in (
            self.recovery_form(token=""),
            self.recovery_form(password="short"),
            self.recovery_form(password="🟣" * 19),
            {**self.recovery_form(), "confirm_password": "different-fictional-password"},
        ):
            self.assertEqual(self.post_form(RESET_PASSWORD, fields).status_code, 400)
        self.password_auth.verify_otp.assert_not_called()


class PatientDashboardTests(AuthTestCase):
    def setUp(self):
        """Prepare the Flask test client and mock provider state needed by this group of tests."""
        super().setUp()
        self.patient_db = Mock()
        self.patient_db.auth = self.password_auth
        self.module.create_client.return_value = self.patient_db
        self.patient = SimpleNamespace(
            id=PATIENT_ID, email_confirmed_at="2026-11-30T12:00:00Z", app_metadata={},
        )
        self.password_auth.get_user.return_value = SimpleNamespace(user=self.patient)

    def sign_in(self):
        """Set up a verified fictional patient session for dashboard route tests."""
        self.browser.set_cookie(self.module.PATIENT_COOKIE, FICTIONAL_SESSION.access_token)

    def encounter_list(self):
        """Return the mock database query used to configure patient encounter results."""
        return (
            self.patient_db.table.return_value.select.return_value.eq.return_value
            .order.return_value.order.return_value.range.return_value.execute
        )

    def intake_form(self):
        """Load the patient intake form and return the values needed to post it."""
        page = self.browser.get(PATIENT_INTAKE, base_url=BASE_URL)
        self.assertEqual(page.status_code, 200)
        key = re.search(rb'name="intake_request_id" value="([^"]+)"', page.data).group(1).decode()
        with self.browser.session_transaction(base_url=BASE_URL) as state:
            csrf = state["csrf_token"]
        return {"csrf_token": csrf, "intake_request_id": key,
                "first_name": "Fictional", "last_name": "Patient", "age": "33",
                "sex_assigned_at_birth": "prefer_not_to_answer", "allergy_status": "unknown", "allergies_current": "1"}

    def test_guest_and_staff_cannot_open_patient_dashboard_or_owned_intake(self):
        """Verify that guest and staff cannot open patient dashboard or owned intake."""
        for path in (DASHBOARD, PATIENT_INTAKE):
            response = self.browser.get(path, base_url=BASE_URL)
            self.assertEqual((response.status_code, response.location), (302, LOGIN))
        self.patient.app_metadata = {"role": "clinician"}
        self.sign_in()
        for path in (DASHBOARD, PATIENT_INTAKE):
            self.assertEqual(self.browser.get(path, base_url=BASE_URL).location, LOGIN)
        self.patient_db.table.assert_not_called()
        self.patient_db.rpc.assert_not_called()

    def test_dashboard_reads_only_summary_columns_with_verified_patient_identity(self):
        """Verify that dashboard reads only summary columns with verified patient identity."""
        self.sign_in()
        self.encounter_list().return_value = SimpleNamespace(data=[
            {"encounter_id": ENCOUNTER_ID, "created_at": "2026-11-30T12:00:00+00:00",
             "visit_status": "submitted", "plan": "fictional private draft"},
        ])
        response = self.browser.get(f"{DASHBOARD}?patient_user_id=another-patient", base_url=BASE_URL)
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Welcome to U Screen", response.data)
        self.assertIn(b"Start New Screening", response.data)
        self.assertIn(b"Submitted", response.data)
        self.assertIn(b"2026-11-30", response.data)
        self.assertNotIn(b"fictional private draft", response.data)
        self.patient_db.postgrest.auth.assert_called_once_with(FICTIONAL_SESSION.access_token)
        self.assertEqual([call.args for call in self.patient_db.table.call_args_list], [("encounters",), ("patient_profiles",)])
        self.patient_db.table.return_value.select.assert_any_call("encounter_id, created_at, visit_status")
        self.patient_db.table.return_value.select.return_value.eq.assert_any_call("patient_user_id", PATIENT_ID)
        self.database.table.assert_not_called()

    def test_empty_dashboard_and_intake_link_do_not_create_encounters(self):
        """Verify that empty dashboard and intake link do not create encounters."""
        self.sign_in()
        self.encounter_list().return_value = SimpleNamespace(data=[])
        response = self.browser.get(DASHBOARD, base_url=BASE_URL)
        self.assertIn(b"No screenings to show", response.data)
        self.assertIn(b'href="/patient/intake"', response.data)
        self.intake_form()
        self.patient_db.rpc.assert_not_called()

    def test_intake_retry_reuses_form_key_and_resumes_saved_step(self):
        """Verify that intake retry reuses form key and resumes saved step."""
        self.sign_in()
        form = self.intake_form()
        self.patient_db.rpc.return_value.execute.return_value = SimpleNamespace(data=[
            {"encounter_id": ENCOUNTER_ID, "visit_status": "in_progress",
             "screening_status": "CONTINUE", "symptoms_complete": True},
        ])
        for _ in range(2):
            response = self.browser.post(PATIENT_INTAKE, base_url=BASE_URL, data=form)
            self.assertEqual((response.status_code, response.location), (303, "/history"))
        self.assertEqual(self.patient_db.rpc.call_count, 2)
        for call in self.patient_db.rpc.call_args_list:
            self.assertEqual(call.args, ("start_patient_encounter", {
                "p_request_id": form["intake_request_id"], "p_first_name": "Fictional",
                "p_last_name": "Patient", "p_age": 33, "p_sex_assigned_at_birth": "prefer_not_to_answer",
                "p_drug_allergies": {"status": "unknown", "medications": []},
            }))
        with self.browser.session_transaction(base_url=BASE_URL) as state:
            self.assertEqual(state["encounter_id"], ENCOUNTER_ID)
            self.assertEqual(state["patient_encounter_owner"], PATIENT_ID)
        self.database.table.assert_not_called()

    def test_intake_replay_after_submission_returns_to_dashboard(self):
        """Verify that intake replay after submission returns to dashboard."""
        self.sign_in()
        form = self.intake_form()
        self.patient_db.rpc.return_value.execute.return_value = SimpleNamespace(data=[
            {"encounter_id": ENCOUNTER_ID, "visit_status": "submitted",
             "screening_status": "CONTINUE", "symptoms_complete": True},
        ])
        response = self.browser.post(PATIENT_INTAKE, base_url=BASE_URL, data=form)
        self.assertEqual((response.status_code, response.location), (303, DASHBOARD))

    def test_new_patient_intake_is_blank_and_uses_a_new_idempotency_key(self):
        """Verify that new patient intake is blank and uses a new idempotency key."""
        self.sign_in()
        first = self.intake_form()
        second = self.intake_form()
        self.assertNotEqual(first["intake_request_id"], second["intake_request_id"])
        self.assertEqual(self.browser.post(PATIENT_INTAKE, base_url=BASE_URL, data=first).status_code, 409)
        self.patient_db.rpc.return_value.execute.return_value = SimpleNamespace(data=[
            {"encounter_id": ENCOUNTER_ID, "visit_status": "in_progress",
             "screening_status": None, "symptoms_complete": False},
        ])
        response = self.browser.post(PATIENT_INTAKE, base_url=BASE_URL, data=second)
        self.assertEqual(response.location, "/questionnaire")
        self.patient_db.rpc.assert_called_once()

    def test_resume_binds_to_selected_unfinished_owned_encounter(self):
        """Verify that resume binds to selected unfinished owned encounter."""
        self.sign_in()
        query = self.patient_db.table.return_value.select.return_value
        query.eq.return_value.eq.return_value.eq.return_value.limit.return_value.execute.return_value = (
            SimpleNamespace(data=[{"encounter_id": ENCOUNTER_ID}])
        )
        self.database.rpc.return_value.execute.return_value = SimpleNamespace(data={
            "owner": "another-patient", "submitted": False, "stopped": False,
        })
        path = f"/patient/resume/{ENCOUNTER_ID}"
        self.assertEqual(self.browser.get(path, base_url=BASE_URL).status_code, 404)
        self.database.rpc.return_value.execute.return_value.data = {
            "owner": PATIENT_ID, "submitted": True, "stopped": False,
        }
        self.assertEqual(self.browser.get(path, base_url=BASE_URL).status_code, 404)
        self.assertEqual(query.eq.return_value.eq.call_args.args, ("encounter_id", ENCOUNTER_ID))
        self.database.rpc.return_value.execute.return_value.data["submitted"] = False
        self.assertEqual(self.browser.get(path, base_url=BASE_URL).location, "/screening/resume")
        with self.browser.session_transaction(base_url=BASE_URL) as state:
            self.assertEqual(state["encounter_id"], ENCOUNTER_ID)

    def test_intake_requires_an_allowed_sex_answer_without_creating_a_visit(self):
        """Verify that intake requires an allowed sex answer without creating a visit."""
        self.sign_in()
        form = self.intake_form()
        for invalid in ("", "unexpected"):
            response = self.browser.post(PATIENT_INTAKE, base_url=BASE_URL,
                                         data={**form, "sex_assigned_at_birth": invalid})
            self.assertEqual(response.status_code, 400)
        self.patient_db.rpc.assert_not_called()

    def test_missing_schema_fails_closed_and_preserves_form_key_on_retry(self):
        """Verify that missing schema fails closed and preserves form key on retry."""
        self.sign_in()
        self.encounter_list().side_effect = RuntimeError("service detail")
        response = self.browser.get(DASHBOARD, base_url=BASE_URL)
        self.assertEqual(response.status_code, 503)
        self.assertNotIn(b"service detail", response.data)
        form = self.intake_form()
        self.patient_db.rpc.return_value.execute.side_effect = RuntimeError("service detail")
        response = self.browser.post(PATIENT_INTAKE, base_url=BASE_URL, data=form)
        self.assertEqual(response.status_code, 503)
        self.assertIn(form["intake_request_id"].encode(), response.data)
        self.assertNotIn(b"service detail", response.data)
        self.database.table.assert_not_called()

    def test_switching_accounts_blocks_the_prior_screening_session(self):
        """Verify that switching accounts blocks the prior screening session."""
        self.sign_in()
        form = self.intake_form()
        with self.browser.session_transaction(base_url=BASE_URL) as state:
            state["encounter_id"] = ENCOUNTER_ID
            state["patient_encounter_owner"] = "another-patient"
        self.assertEqual(self.browser.get("/history", base_url=BASE_URL).location, LOGIN)
        response = self.browser.post("/generate-soap", base_url=BASE_URL,
                                     headers={"X-CSRF-Token": form["csrf_token"]})
        self.assertEqual(response.status_code, 403)
        self.database.table.assert_not_called()
