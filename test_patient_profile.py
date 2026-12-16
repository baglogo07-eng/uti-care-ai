"""Patient demographics, reason selection, and Google sign-in route tests."""

from types import SimpleNamespace
from unittest.mock import Mock, patch

from test_clinician_auth import AuthTestCase, BASE_URL, FICTIONAL_SESSION
from test_patient_auth import PATIENT_ID


class PatientEnhancementTests(AuthTestCase):
    def setUp(self):
        super().setUp()
        self.user = SimpleNamespace(id=PATIENT_ID, email_confirmed_at="confirmed",
                                    email="fictional@example.test", app_metadata={})
        self.password_auth.get_user.return_value = SimpleNamespace(user=self.user)
        self.profile_db = Mock(auth=self.password_auth)
        self.profile_table = self.profile_db.table.return_value
        self.profile_read = self.profile_table.select.return_value.eq.return_value.limit.return_value
        self.profile_read.execute.return_value.data = []
        self.module.create_client.return_value = self.profile_db

    def patient_cookie(self):
        self.browser.set_cookie(self.module.PATIENT_COOKIE, FICTIONAL_SESSION.access_token)

    def post(self, path, form, csrf_page):
        return self.browser.post(path, base_url=BASE_URL,
                                 data={"csrf_token": self.csrf_token(csrf_page), **form})

    def test_unsupported_guest_reasons_never_create_encounter(self):
        for reason in ("sore_throat", "cold_flu", "other", "unsure"):
            with self.subTest(reason=reason):
                token = self.csrf_token("/")
                with self.browser.session_transaction(base_url=BASE_URL) as client_session:
                    intake_id = client_session["guest_intake_id"]
                page = self.browser.post("/submit", base_url=BASE_URL, data={
                    "csrf_token": token, "guest_intake_id": intake_id, "visit_reason": reason,
                })
                self.assertEqual(page.status_code, 200)
                self.assertIn(b"This screening pathway is not yet available", page.data)
        self.database.rpc.assert_not_called()

    def test_unsupported_patient_reason_never_creates_encounter(self):
        self.patient_cookie()
        token = self.csrf_token("/patient/intake")
        with self.browser.session_transaction(base_url=BASE_URL) as client_session:
            intake_id = client_session["patient_intake_id"]
        page = self.browser.post("/patient/intake", base_url=BASE_URL, data={
            "csrf_token": token, "intake_request_id": intake_id, "visit_reason": "sore_throat",
        })
        self.assertIn(b"This screening pathway is not yet available", page.data)
        self.profile_db.rpc.assert_not_called()

    def test_profile_uses_verified_owner_for_reads_and_upserts(self):
        self.patient_cookie()
        form = {"first_name": "Fictional", "last_name": "Example", "date_of_birth": "1990-06-15",
                "email": "fictional@example.test", "phone": "212-555-0100", "street": "123 Example St",
                "city": "Sample City", "state": "NY", "zip_code": "10001", "member_id": "DEMO-123",
                "user_id": "untrusted-other-user"}
        for first_name in ("Fictional", "Updated"):
            form["first_name"] = first_name
            response = self.post("/patient/profile", form, "/patient/profile")
            self.assertEqual(response.status_code, 303)
            values = self.profile_table.upsert.call_args.args[0]
            self.assertEqual(values["user_id"], PATIENT_ID)
            self.assertEqual(values["first_name"], first_name)
            self.assertEqual(values["member_id"], "DEMO-123")
        self.profile_table.select.return_value.eq.assert_called_with("user_id", PATIENT_ID)
        self.profile_db.postgrest.auth.assert_called_with(FICTIONAL_SESSION.access_token)
        self.database.rpc.assert_not_called()

    def test_profile_rejects_missing_required_fields_and_impossible_dates(self):
        self.patient_cookie()
        response = self.post("/patient/profile", {"date_of_birth": "2999-04-02"}, "/patient/profile")
        self.assertEqual(response.status_code, 400)
        self.assertIn(b"This field is required", response.data)
        self.assertIn(b"Enter a valid date of birth", response.data)
        self.profile_table.upsert.assert_not_called()

    def test_guest_and_staff_cannot_load_patient_profile(self):
        for role in (None, "clinician"):
            if role:
                self.patient_cookie()
                self.user.app_metadata = {"role": role}
            self.assertEqual(self.browser.get("/patient/profile", base_url=BASE_URL).location, "/patient/login")
        self.profile_db.table.assert_not_called()

    def test_intake_prefills_only_the_saved_clinical_fields(self):
        self.patient_cookie()
        self.profile_read.execute.return_value.data = [{
            "first_name": "Fictional", "last_name": "Example", "date_of_birth": "1990-06-15",
            "sex_assigned_at_birth": None, "member_id": "DEMO-PRIVATE",
        }]
        page = self.browser.get("/patient/intake", base_url=BASE_URL)
        self.assertIn(b'value="Fictional"', page.data)
        self.assertIn(b'value="prefer_not_to_answer" selected', page.data)
        self.assertNotIn(b"DEMO-PRIVATE", page.data)
        self.profile_db.rpc.assert_not_called()

    def test_two_screenings_reuse_profile_but_have_independent_encounter_ids(self):
        self.patient_cookie()
        self.profile_read.execute.return_value.data = [{
            "first_name": "Fictional", "last_name": "Example", "date_of_birth": "1990-06-15",
            "preferred_name": "Sample", "sex_assigned_at_birth": None,
        }]
        self.profile_table.select.return_value.eq.return_value.order.return_value.order.return_value.range.return_value.execute.return_value.data = []
        dashboard = self.browser.get("/patient/dashboard", base_url=BASE_URL)
        self.assertIn(b"Welcome, Sample", dashboard.data)
        visits = {}

        def start(name, args):
            self.assertEqual(name, "start_patient_encounter")
            encounter = visits.setdefault(args["p_request_id"], {
                "encounter_id": f"fictional-encounter-{len(visits) + 1}", "visit_status": "in_progress",
                "screening_status": None, "symptoms_complete": False,
            })
            return Mock(execute=Mock(return_value=SimpleNamespace(data=[encounter])))

        self.profile_db.rpc.side_effect = start
        for expected_id in ("fictional-encounter-1", "fictional-encounter-2"):
            page = self.browser.get("/patient/intake", base_url=BASE_URL)
            self.assertIn(b'value="Fictional"', page.data)
            with self.browser.session_transaction(base_url=BASE_URL) as state:
                request_id, csrf = state["patient_intake_id"], state["csrf_token"]
            form = {"csrf_token": csrf, "intake_request_id": request_id, "visit_reason": "uti",
                    "first_name": "Fictional", "last_name": "Example", "age": "36",
                    "sex_assigned_at_birth": "prefer_not_to_answer", "allergy_status": "unknown", "allergies_current": "1"}
            for _ in range(2):
                self.assertEqual(self.browser.post("/patient/intake", base_url=BASE_URL, data=form).status_code, 303)
                with self.browser.session_transaction(base_url=BASE_URL) as state:
                    self.assertEqual(state["encounter_id"], expected_id)
        self.assertEqual(len(visits), 2)
        self.profile_table.upsert.assert_not_called()

    def test_google_start_uses_sdk_pkce_and_callback_preserves_existing_identity(self):
        self.start_patch(patch.dict("os.environ", {
            "U_SCREEN_GOOGLE_CALLBACK_URL": "https://localhost/patient/google/callback",
        }))
        self.start_patch(patch.object(self.module, "create_client", wraps=self.module.create_client))
        self.module.create_client.side_effect = None
        from supabase import create_client
        self.module.create_client.side_effect = create_client
        for page in ("/patient/login", "/patient/register"):
            self.assertIn(b"Continue with Google", self.browser.get(page, base_url=BASE_URL).data)
        response = self.post("/patient/google", {}, "/patient/login")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"code_challenge_method=s256", response.data)
        self.assertIn(b"prompt=select_account", response.data)
        self.assertIn(b"google_continue.js", response.data)
        self.assertIn("form-action 'self'", response.headers["Content-Security-Policy"])
        with self.browser.session_transaction(base_url=BASE_URL) as client_session:
            verifier = client_session["patient_google_flow"]["verifier"]
            client_session["patient_encounter_owner"] = PATIENT_ID
            client_session["encounter_id"] = "existing-encounter"
        auth = Mock()
        auth.exchange_code_for_session.return_value = SimpleNamespace(user=self.user, session=FICTIONAL_SESSION)
        with patch.object(self.module, "google_auth_client", return_value=auth):
            callback = self.browser.get("/patient/google/callback?code=fictional", base_url=BASE_URL)
            self.assertEqual(callback.location, "/patient/dashboard")
            self.assertEqual(self.browser.get("/patient/google/callback?code=fictional", base_url=BASE_URL).status_code, 400)
        auth.exchange_code_for_session.assert_called_once_with({"auth_code": "fictional", "code_verifier": verifier})
        with self.browser.session_transaction(base_url=BASE_URL) as client_session:
            self.assertEqual(client_session["encounter_id"], "existing-encounter")

    def test_google_callback_denies_staff_and_requests_without_browser_state(self):
        self.start_patch(patch.dict("os.environ", {
            "U_SCREEN_GOOGLE_CALLBACK_URL": "https://localhost/patient/google/callback",
        }))
        self.user.app_metadata = {"role": "admin"}
        auth = Mock()
        auth.exchange_code_for_session.return_value = SimpleNamespace(user=self.user, session=FICTIONAL_SESSION)
        callback = "/patient/google/callback?code=fictional"
        with patch.object(self.module, "google_auth_client", return_value=auth), patch.object(self.module, "time", return_value=1000):
            self.assertEqual(self.browser.get(callback, base_url=BASE_URL).status_code, 400)
            auth.exchange_code_for_session.assert_not_called()
            with self.browser.session_transaction(base_url=BASE_URL) as client_session:
                client_session["patient_google_flow"] = {"started_at": 999, "verifier": "fictional-verifier"}
            self.assertEqual(self.browser.get(callback, base_url=BASE_URL).status_code, 403)
        self.assertIsNone(self.browser.get_cookie(self.module.PATIENT_COOKIE))
        self.assertIsNone(self.browser.get_cookie(self.module.STAFF_COOKIE, path="/clinician"))

    def test_saved_allergies_are_prefilled_and_confirmation_is_required(self):
        self.patient_cookie()
        self.profile_read.execute.return_value.data = [{
            "first_name": "Fictional", "last_name": "Example", "date_of_birth": "1990-06-15",
            "sex_assigned_at_birth": None,
            "drug_allergies": {"status": "known", "medications": ["Fictional A", "Fictional B"]},
        }]
        page = self.browser.get("/patient/intake", base_url=BASE_URL)
        self.assertIn(b'Fictional A\nFictional B', page.data)
        self.assertIn(b'confirm these saved allergies', page.data)
        with self.browser.session_transaction(base_url=BASE_URL) as state:
            form = {"csrf_token": state["csrf_token"], "intake_request_id": state["patient_intake_id"],
                    "first_name": "Fictional", "last_name": "Example", "age": "36",
                    "sex_assigned_at_birth": "prefer_not_to_answer"}
        for values in ({}, {"allergy_status": "unknown"},
                       {"allergy_status": "known", "allergies_current": "1"}):
            response = self.browser.post("/patient/intake", base_url=BASE_URL, data={**form, **values})
            self.assertEqual(response.status_code, 400)
        self.profile_db.rpc.assert_not_called()
        self.profile_db.rpc.return_value.execute.return_value.data = [{
            "encounter_id": "fixture", "visit_status": "in_progress", "screening_status": None,
            "symptoms_complete": False,
        }]
        for status, expected in (("known", ["Fictional A", "Fictional B"]), ("nkda", []), ("unknown", [])):
            response = self.browser.post("/patient/intake", base_url=BASE_URL, data={
                **form, "allergy_status": status, "allergies_current": "1",
                "allergy_medications": "Fictional A\nFictional B",
            })
            self.assertEqual(response.status_code, 303)
            self.assertEqual(self.profile_db.rpc.call_args.args[1]["p_drug_allergies"], {
                "status": status, "medications": expected,
            })
