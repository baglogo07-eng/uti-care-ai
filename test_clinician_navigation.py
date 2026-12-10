"""Clinician workspace navigation with fictional identities and a mocked Data API."""

from types import SimpleNamespace
from unittest.mock import Mock

from postgrest.exceptions import APIError

from test_clinician_auth import AuthTestCase, BASE_URL
from test_patient_auth import ENCOUNTER_ID
from test_visit_approval import REVIEW
from test_visit_messages import STAFF_THREAD


class ClinicianNavigationTests(AuthTestCase):
    def setUp(self):
        """Prepare the Flask test client and mock provider state needed by this group of tests."""
        super().setUp()
        self.user_db = Mock(auth=self.password_auth)
        self.module.create_client.return_value = self.user_db
        self.user_db.rpc.side_effect = self.results
        self.inbox = []
        self.completed = []
        self.migration_available = True

    def results(self, function, params):
        """Return the configured mock RPC result for function and params or simulate a missing migration."""
        if not self.migration_available:
            raise APIError({"code": "PGRST202", "message": "Fictional provider details"})
        records = {"clinician_message_inbox": self.inbox, "clinician_completed_visits": self.completed,
                   "visit_message_thread": {"messages": [], "visit_status": "submitted", "can_send": True},
                   "clinician_visit_review": {"review": None, "safety": "CONTINUE", "fictional": False, "ai_note": None}}
        return Mock(execute=Mock(return_value=SimpleNamespace(data=records[function])))

    def staff_cookie(self, role="clinician"):
        """Install a fictional staff cookie accepted as role by the mocked provider."""
        self.database.auth.get_user.return_value = SimpleNamespace(user=SimpleNamespace(
            app_metadata={"role": role}, id="dddddddd-dddd-4ddd-dddd-dddddddddddd",
        ))
        self.browser.set_cookie(self.module.STAFF_COOKIE, "fictional-staff-token", path="/clinician")

    def get(self, path):
        """Return the test client response for path using the fixture’s origin."""
        return self.browser.get(path, base_url=BASE_URL)

    def test_menu_renders_the_same_links_across_the_clinician_portal(self):
        """Verify that menu renders the same links across the clinician portal."""
        self.staff_cookie()
        for path in ("/clinician", "/clinician/patients", "/clinician/messages", STAFF_THREAD,
                     "/clinician/completed", REVIEW):
            with self.subTest(path=path):
                response = self.get(path)
                self.assertEqual(response.status_code, 200)
                for link in ("/clinician", "/clinician/patients", "/clinician/messages", "/clinician/completed"):
                    self.assertIn(f'href="{link}"'.encode(), response.data)
                self.assertIn(b'aria-label="Clinician portal"', response.data)
                self.assertIn(b'action="/clinician/logout"', response.data)
                self.assertIn(b"Log Out", response.data)
        self.assertRegex(self.get("/clinician/messages").data, rb'href="/clinician/messages"\s+aria-current="page"')
        self.assertRegex(self.get(STAFF_THREAD).data, rb'href="/clinician/messages"\s+aria-current="location"')

    def test_signed_out_or_non_staff_users_cannot_open_navigation_lists(self):
        """Verify that signed out or non staff users cannot open navigation lists."""
        for path in ("/clinician/messages", "/clinician/completed"):
            self.assertEqual(self.get(path).location, "/clinician/login")
        self.staff_cookie("patient")
        for path in ("/clinician/messages", "/clinician/completed"):
            self.assertEqual(self.get(path).status_code, 403)
        self.user_db.rpc.assert_not_called()

    def test_lists_use_the_verified_staff_token_and_display_bounded_visit_details(self):
        """Verify that lists use the verified staff token and display bounded visit details."""
        self.staff_cookie()
        self.inbox = [{
            "encounter_id": ENCOUNTER_ID, "first_name": "Fictional", "last_name": "Patient",
            "visit_status": "submitted", "last_message_at": "2026-11-30T13:00:00+00:00", "unread_count": 2,
            "body": "Fictional private message",
        }]
        response = self.get("/clinician/messages?page=2&staff_id=not-the-current-account")
        self.assertIn(b"2 unread", response.data)
        self.assertIn(STAFF_THREAD.encode(), response.data)
        self.assertNotIn(b"Fictional private message", response.data)
        self.user_db.rpc.assert_called_once_with("clinician_message_inbox", {"p_offset": 20, "p_limit": 21})
        self.user_db.postgrest.auth.assert_called_once_with("fictional-staff-token")

        self.user_db.rpc.reset_mock()
        self.completed = [{
            "encounter_id": ENCOUNTER_ID, "first_name": "Fictional", "last_name": "Patient",
            "decision": "simulated_prescription", "approved_at": "2026-11-30T13:00:00+00:00",
            "patient_summary": "Fictional private summary",
        }]
        response = self.get("/clinician/completed")
        self.assertIn(b"View approved visit", response.data)
        self.assertIn(REVIEW.encode(), response.data)
        self.assertIn(b"Non-dispensable", response.data)
        self.assertNotIn(b"Fictional private summary", response.data)
        self.user_db.rpc.assert_called_once_with("clinician_completed_visits", {"p_offset": 0, "p_limit": 21})
        self.database.table.assert_not_called()

    def test_missing_migration_preserves_menu_and_does_not_use_privileged_fallback(self):
        """Verify that missing migration preserves menu and does not use privileged fallback."""
        self.staff_cookie()
        self.migration_available = False
        response = self.get("/clinician/messages")
        self.assertEqual(response.status_code, 503)
        self.assertIn(b"clinician navigation migration", response.data)
        self.assertNotIn(b"Fictional provider details", response.data)
        self.assertIn(b'aria-label="Clinician portal"', response.data)
        self.database.table.assert_not_called()

    def test_account_menu_logout_requires_csrf_and_returns_to_sign_in(self):
        """Verify that account menu logout requires CSRF and returns to sign in."""
        self.staff_cookie()
        page = self.get("/clinician/messages")
        self.assertIn(b"Log Out", page.data)
        response = self.browser.post("/clinician/logout", base_url=BASE_URL)
        self.assertEqual(response.status_code, 400)
        csrf = self.csrf_token("/clinician/messages")
        response = self.browser.post("/clinician/logout", base_url=BASE_URL, data={"csrf_token": csrf})
        self.assertEqual((response.status_code, response.location), (302, "/clinician/login"))
        self.assertIsNone(self.browser.get_cookie(self.module.STAFF_COOKIE, path="/clinician"))
        self.assertEqual(self.get("/clinician/completed").location, "/clinician/login")
