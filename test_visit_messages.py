"""Visit messaging route tests using fictional accounts and mocked Supabase calls."""

from types import SimpleNamespace
from unittest.mock import Mock

from postgrest.exceptions import APIError

from test_clinician_auth import AuthTestCase, BASE_URL
from test_patient_auth import ENCOUNTER_ID, PATIENT_ID


MESSAGE_ID = "cccccccc-cccc-4ccc-cccc-cccccccccccc"
STAFF_ID = "dddddddd-dddd-4ddd-dddd-dddddddddddd"
THREAD = f"/patient/encounter/{ENCOUNTER_ID}/messages"
STAFF_THREAD = f"/clinician/encounter/{ENCOUNTER_ID}/messages"
ASSIGN = f"/clinician/encounter/{ENCOUNTER_ID}/assignment"


class VisitMessageTests(AuthTestCase):
    def setUp(self):
        """Prepare the Flask test client and mock provider state needed by this group of tests."""
        super().setUp()
        self.user_db = Mock(auth=self.password_auth)
        self.module.create_client.return_value = self.user_db
        self.user_db.rpc.side_effect = self.rpc
        self.allowed = True
        self.status = "submitted"
        self.rpc_calls = []
        self.unread_count = 1
        self.approved_decision = None

    def rpc(self, name, params=None):
        """Dispatch the named mocked RPC to fictional test data and capture calls for assertions."""
        self.rpc_calls.append((name, params))
        if not self.allowed:
            raise APIError({"code": "42501", "message": "fictional provider details"})
        values = {
            "visit_message_thread": {
                "visit_status": self.status,
                "can_send": True,
                "messages": [{
                    "message_id": MESSAGE_ID, "sender_role": "clinician", "body": "Fictional follow-up",
                    "created_at": "2026-11-30T14:01:00+00:00", "recipient_read_at": None,
                    "approved_decision": self.approved_decision,
                }],
            },
            "send_visit_message": MESSAGE_ID,
            "mark_visit_messages_read": 1,
            "assign_encounter_clinician": True,
            "patient_unread_visits": [{"encounter_id": ENCOUNTER_ID, "unread_count": self.unread_count}],
        }
        return Mock(execute=Mock(return_value=SimpleNamespace(data=values[name])))

    def patient_sign_in(self):
        """Install a fictional patient token and configure its verified identity in the mock."""
        self.password_auth.get_user.return_value = SimpleNamespace(user=SimpleNamespace(
            id=PATIENT_ID, email_confirmed_at="confirmed", app_metadata={},
        ))
        self.browser.set_cookie(self.module.PATIENT_COOKIE, "fictional-patient-token")

    def staff_sign_in(self, role="clinician"):
        """Install a fictional staff token and configure its verified role in the mock."""
        self.database.auth.get_user.return_value = SimpleNamespace(user=SimpleNamespace(
            id=STAFF_ID, app_metadata={"role": role},
        ))
        self.browser.set_cookie(self.module.STAFF_COOKIE, "fictional-staff-token", path="/clinician")

    def post(self, path, **data):
        """Submit supplied fields through the fixture’s form endpoint with a valid CSRF token."""
        return self.browser.post(path, base_url=BASE_URL, data={"csrf_token": self.csrf_token("/"), **data})

    def test_guests_are_redirected_from_threads(self):
        """Verify that guests are redirected from threads."""
        self.assertEqual(self.browser.get(THREAD, base_url=BASE_URL).location, "/patient/login")
        self.assertEqual(self.browser.get(STAFF_THREAD, base_url=BASE_URL).location, "/clinician/login")
        self.user_db.rpc.assert_not_called()

    def test_patient_thread_renders_message_status_and_uses_signed_in_token(self):
        """Verify that patient thread renders message status and uses signed in token."""
        self.patient_sign_in()
        response = self.browser.get(THREAD, base_url=BASE_URL)
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Fictional follow-up", response.data)
        self.assertIn(b"Mark these messages as read", response.data)
        self.user_db.postgrest.auth.assert_called_once_with("fictional-patient-token")
        self.assertEqual(self.rpc_calls[-1], ("visit_message_thread", {
            "p_encounter_id": ENCOUNTER_ID, "p_side": "patient", "p_before": None,
        }))

    def test_approved_visit_message_shows_decision_and_links_to_private_summary(self):
        """Verify that approved visit message shows decision and links to private summary."""
        self.patient_sign_in()
        self.status = "completed"
        for decision, notice in (("simulated_prescription", b"Non-dispensable"),
                                 ("no_prescription", b"No prescription recorded"),
                                 ("escalation", b"Escalation documented")):
            with self.subTest(decision=decision):
                self.approved_decision = decision
                page = self.browser.get(THREAD, base_url=BASE_URL)
                self.assertIn(b"Approved visit summary", page.data)
                self.assertIn(notice, page.data)
                self.assertIn(f'/patient/encounter/{ENCOUNTER_ID}/summary'.encode(), page.data)

    def test_assigned_clinician_can_post_and_sender_cannot_be_spoofed(self):
        """Verify that assigned clinician can post and sender cannot be spoofed."""
        self.staff_sign_in()
        response = self.post(STAFF_THREAD, action="send", body="Fictional follow-up", client_message_id=MESSAGE_ID,
                             sender_role="patient", sender_user_id=PATIENT_ID)
        self.assertEqual((response.status_code, response.location), (303, STAFF_THREAD))
        self.assertEqual(self.rpc_calls[-1], ("send_visit_message", {
            "p_encounter_id": ENCOUNTER_ID, "p_side": "clinician", "p_body": "Fictional follow-up",
            "p_client_message_id": MESSAGE_ID,
        }))
        self.user_db.postgrest.auth.assert_called_once_with("fictional-staff-token")

    def test_cross_patient_and_unassigned_staff_denials_hide_provider_details(self):
        """Verify that cross patient and unassigned staff denials hide provider details."""
        self.allowed = False
        self.patient_sign_in()
        self.staff_sign_in()
        for path in (THREAD, STAFF_THREAD):
            with self.subTest(path=path):
                read = self.browser.get(path, base_url=BASE_URL)
                write = self.post(path, action="send", body="Fictional message", client_message_id=MESSAGE_ID)
                for response in (read, write):
                    self.assertEqual(response.status_code, 403)
                    self.assertNotIn(b"fictional provider details", response.data)

    def test_mark_read_is_csrf_protected_and_scoped_to_visible_message_ids(self):
        """Verify that mark read is CSRF protected and scoped to visible message ids."""
        self.patient_sign_in()
        rejected = self.browser.post(THREAD, base_url=BASE_URL, data={"action": "read", "message_id": MESSAGE_ID})
        self.assertEqual(rejected.status_code, 400)
        self.user_db.rpc.assert_not_called()
        response = self.post(THREAD, action="read", message_id=MESSAGE_ID)
        self.assertEqual(response.status_code, 303)
        self.assertEqual(self.rpc_calls[-1], ("mark_visit_messages_read", {
            "p_encounter_id": ENCOUNTER_ID, "p_side": "patient", "p_message_ids": [MESSAGE_ID],
        }))

    def test_assignment_requires_admin_and_uses_verified_identity_for_self_assignment(self):
        """Verify that assignment requires admin and uses verified identity for self assignment."""
        self.staff_sign_in()
        self.assertEqual(self.post(ASSIGN, assign_to_me="1").status_code, 403)
        self.user_db.rpc.assert_not_called()
        self.staff_sign_in("admin")
        response = self.post(ASSIGN, assign_to_me="1", clinician_uid=PATIENT_ID)
        self.assertEqual(response.status_code, 303)
        self.assertEqual(self.rpc_calls[-1], ("assign_encounter_clinician", {
            "p_encounter_id": ENCOUNTER_ID, "p_clinician_user_id": STAFF_ID,
        }))

    def test_admin_assignment_can_return_to_visit_review(self):
        """Verify that admin assignment can return to visit review."""
        self.staff_sign_in("admin")
        response = self.post(ASSIGN, assign_to_me="1", return_to="review")
        self.assertEqual((response.status_code, response.location),
                         (303, f"/clinician/encounter/{ENCOUNTER_ID}/review"))

    def test_patient_dashboard_shows_unread_count_for_owned_visit(self):
        """Verify that patient dashboard shows unread count for owned visit."""
        self.patient_sign_in()
        history = self.user_db.table.return_value.select.return_value.eq.return_value
        history.order.return_value.order.return_value.range.return_value.execute.return_value = SimpleNamespace(data=[
            {"encounter_id": ENCOUNTER_ID, "visit_status": "awaiting_patient", "created_at": "2026-11-30T11:00:00+00:00"},
        ])
        response = self.browser.get("/patient/dashboard", base_url=BASE_URL)
        self.assertIn(b"Awaiting patient", response.data)
        self.assertIn(b"1 unread", response.data)
        self.assertIn(THREAD.encode(), response.data)
