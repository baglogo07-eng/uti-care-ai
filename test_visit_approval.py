"""Clinician approval and patient summary route tests with fictional data."""

from types import SimpleNamespace
from unittest.mock import Mock

from postgrest.exceptions import APIError

from test_clinician_auth import AuthTestCase, BASE_URL
from test_patient_auth import ENCOUNTER_ID, PATIENT_ID


REVIEW = f"/clinician/encounter/{ENCOUNTER_ID}/review"
SUMMARY = f"/patient/encounter/{ENCOUNTER_ID}/summary"
REVISION = "cccccccc-cccc-4ccc-cccc-cccccccccccc"


class VisitApprovalTests(AuthTestCase):
    def setUp(self):
        """Prepare the Flask test client and mock provider state needed by this group of tests."""
        super().setUp()
        self.user_db = Mock(auth=self.password_auth)
        self.module.create_client.return_value = self.user_db
        self.user_db.rpc.side_effect = self.rpc
        self.details = {"review": None, "safety": "CONTINUE",
                        "ai_note": {"hpi": "Fictional AI draft"}}
        self.summary = None
        self.results = None
        self.calls = []
        self.allowed = True
        self.save_error = None

    def rpc(self, name, params=None):
        """Dispatch the named mocked RPC to fictional test data and capture calls for assertions."""
        self.calls.append((name, params))
        if not self.allowed:
            raise APIError({"code": "42501", "message": "Fictional private database error"})
        if name == "save_clinician_visit_review" and self.save_error:
            raise self.save_error
        if (name == "approve_clinician_visit_review" and self.details.get("review")
                and self.details["review"]["decision"] == "simulated_prescription"
                and not params["p_allergies_reviewed"]):
            raise APIError({"code": "22023", "message": "Acknowledge the drug allergy review before approving"})
        values = {"clinician_visit_review": self.details, "save_clinician_visit_review": REVISION,
                  "approve_clinician_visit_review": True,
                  "patient_approved_visit": self.summary, "patient_screening_results": self.results}
        return Mock(execute=Mock(return_value=SimpleNamespace(data=values[name])))

    def staff_sign_in(self, role="clinician"):
        """Install a fictional staff token and configure its verified role in the mock."""
        self.database.auth.get_user.return_value = SimpleNamespace(user=SimpleNamespace(
            id="dddddddd-dddd-4ddd-dddd-dddddddddddd", app_metadata={"role": role},
        ))
        self.browser.set_cookie(self.module.STAFF_COOKIE, "fictional-staff-token", path="/clinician")

    def patient_sign_in(self):
        """Install a fictional patient token and configure its verified identity in the mock."""
        self.password_auth.get_user.return_value = SimpleNamespace(user=SimpleNamespace(
            id=PATIENT_ID, email_confirmed_at="confirmed", app_metadata={},
        ))
        self.browser.set_cookie(self.module.PATIENT_COOKIE, "fictional-patient-token")

    def post(self, **data):
        """Submit supplied fields through the fixture’s form endpoint with a valid CSRF token."""
        return self.browser.post(REVIEW, base_url=BASE_URL, data={"csrf_token": self.csrf_token("/"), "allergy_status": "unknown", **data})

    def test_hosted_decision_form_shows_human_editing_and_no_prescription_option(self):
        """Verify that hosted decision form shows human editing and no prescription option."""
        self.staff_sign_in()
        response = self.browser.get(REVIEW, base_url=BASE_URL)
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Fictional AI draft", response.data)
        self.assertIn(b"Do Not Prescribe Medication", response.data)
        self.assertIn(b"Prescribe Medication</option>", response.data)
        self.assertNotIn(b"disabled>Prescribe Medication", response.data)
        self.assertRegex(response.data, rb'id="simulated-rx-fields" hidden disabled')
        self.assertNotIn(b"Approve &amp; Complete Visit", response.data)
        self.user_db.postgrest.auth.assert_called_once_with("fictional-staff-token")

    def test_all_soap_fields_prefill_and_legacy_assessment_includes_evidence(self):
        """Verify that all SOAP fields prefill and legacy assessment includes evidence."""
        self.staff_sign_in("admin")
        note = {name: f"Fictional {name}" for name, _ in self.module.REVIEW_NOTE_FIELDS}
        legacy = "Pending clinician evaluation; no AI diagnosis established."
        note["assessment"] = legacy
        self.details["ai_note"] = note
        page = self.browser.get(REVIEW, base_url=BASE_URL).data
        self.assertIn(b"View original AI SOAP draft", page)
        self.assertNotIn(b"Fictional visit designation", page)
        for name, value in note.items():
            self.assertIn(f'id="review-{name}" name="{name}" rows="2" maxlength="8000">{value}'.encode(), page)
        self.assertIn(b"AI-drafted interview evidence for review:\nFictional hpi</textarea>", page)
        self.assertEqual(note["assessment"], legacy)
        self.assertIn(b'id="patient-summary" name="patient_summary" rows="4" maxlength="4000" required></textarea>', page)

    def test_saved_clinician_edits_take_precedence_over_ai_draft(self):
        """Verify that saved clinician edits take precedence over ai draft."""
        self.staff_sign_in()
        note = {name: "" for name, _ in self.module.REVIEW_NOTE_FIELDS}
        note["hpi"] = "Fictional clinician edit"
        self.details["review"] = {
            "approved_at": None, "revision_id": REVISION, "edited_note": note,
            "decision": "no_prescription", "patient_summary": "Fictional summary", "prescription": None,
        }
        page = self.browser.get(REVIEW, base_url=BASE_URL).data
        self.assertIn(b'name="hpi" rows="2" maxlength="8000">Fictional clinician edit</textarea>', page)
        self.assertIn(b"Fill empty SOAP fields from AI draft", page)

    def test_dashboard_shows_both_actions_for_submitted_linked_encounter(self):
        """Verify that dashboard shows both actions for submitted linked encounter."""
        self.staff_sign_in("admin")
        self.database.table.return_value.select.return_value.order.return_value.execute.return_value = (
            SimpleNamespace(data=[{"encounter_id": ENCOUNTER_ID, "patient_user_id": PATIENT_ID,
                                   "visit_status": "submitted", "first_name": "Fictional", "patient_age": 34}])
        )
        response = self.browser.get("/clinician", base_url=BASE_URL)
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Connect with Patient", response.data)
        self.assertIn(b"Prescription &amp; Complete Visit", response.data)
        self.assertIn(REVIEW.encode(), response.data)

    def test_save_and_approve_are_distinct_and_approval_requires_checkbox(self):
        """Verify that save and approve are distinct and approval requires checkbox."""
        self.staff_sign_in()
        saved = self.post(action="save_review", decision="no_prescription", hpi="Fictional edits",
                          patient_summary="Fictional clinician summary", patient_directions="Fictional follow-up",
                          item="Ignored stale medication")
        self.assertEqual((saved.status_code, saved.location), (303, REVIEW))
        self.assertEqual(self.calls[-1][0], "save_clinician_visit_review")
        self.assertIsNone(self.calls[-1][1]["p_prescription"])
        self.assertEqual(self.calls[-1][1]["p_patient_directions"], "Fictional follow-up")
        self.assertNotIn("approve_clinician_visit_review", [name for name, _ in self.calls])
        self.assertEqual(self.post(action="approve", revision_id=REVISION).status_code, 400)
        self.assertEqual(self.post(action="approve", revision_id=REVISION, approved="1").status_code, 303)
        self.assertEqual(self.calls[-1], ("approve_clinician_visit_review", {
            "p_encounter_id": ENCOUNTER_ID, "p_revision_id": REVISION, "p_approved": True, "p_allergies_reviewed": False,
        }))

    def test_escalated_form_offers_only_escalation(self):
        """Verify that escalated form offers only escalation."""
        self.staff_sign_in("admin")
        self.details.update(safety="URGENT")
        response = self.browser.get(REVIEW, base_url=BASE_URL)
        self.assertIn(b"Document escalation", response.data)
        self.assertNotIn(b"Do Not Prescribe Medication", response.data)
        self.assertNotIn(b"Simulation only", response.data)

    def test_simulated_prescription_requires_complete_fields_and_separate_approval(self):
        """Verify that simulated prescription requires complete fields and separate approval."""
        self.staff_sign_in()
        page = self.browser.get(REVIEW, base_url=BASE_URL).data
        for name in ("Macrobid", "Macrodantin", "Bactrim, Septra", "Monurol", "Keflex",
                     "Augmentin", "Vantin", "Omnicef", "Ceftin", "Cipro", "Levaquin",
                     "Primsol", "Amoxil", "Principen", "manual medication entry"):
            self.assertIn(name.encode(), page)
        self.assertIn(b"Select a medication", page)
        inputs = {"action": "save_review", "decision": "simulated_prescription",
                  "patient_summary": "Fictional summary", "patient_directions": "Fictional follow-up"}
        self.assertEqual(self.post(**inputs).status_code, 400)
        self.assertNotIn("save_clinician_visit_review", [name for name, _ in self.calls])
        prescription = {"item": "Fictional item", "dose": "Fictional dose", "route": "Simulated route",
                        "frequency": "Demo frequency", "duration": "Demo duration", "quantity": "1",
                        "refills": "0"}
        self.assertEqual(self.post(**inputs, **prescription).status_code, 303)
        self.assertEqual(self.calls[-1][1]["p_prescription"], prescription)
        self.assertEqual(self.calls[-1][1]["p_patient_directions"], "Fictional follow-up")
        self.details["review"] = {"revision_id": REVISION, "decision": "simulated_prescription",
                                  "prescription": prescription, "patient_summary": "Fictional summary",
                                  "drug_allergies": {"status": "unknown", "medications": [], "verified": False},
                                  "edited_note": {name: "" for name, _ in self.module.REVIEW_NOTE_FIELDS}}
        page = self.browser.get(REVIEW, base_url=BASE_URL).data
        self.assertIn(b"Approve &amp; Complete Visit", page)
        self.assertIn(b"reviewed the Drug Allergies section", page)
        refused = self.post(action="approve", revision_id=REVISION, approved="1")
        self.assertEqual(refused.status_code, 400)
        self.assertIn(b"Acknowledge the drug allergy review", refused.data)
        self.assertEqual(self.post(action="approve", revision_id=REVISION, approved="1",
                                   allergies_reviewed="1").status_code, 303)
        self.assertTrue(self.calls[-1][1]["p_allergies_reviewed"])
        for value in prescription.values():
            self.assertIn(value.encode(), page)
        self.summary = {"summary": "Fictional approved summary", "decision": "simulated_prescription",
                        "approved_at": "2026-11-30T14:00:00+00:00", "prescription": prescription}
        self.patient_sign_in()
        patient_page = self.browser.get(SUMMARY, base_url=BASE_URL).data
        self.assertIn(b"Fictional approved summary", patient_page)
        for value in prescription.values():
            self.assertIn(value.encode(), patient_page)

    def test_approved_review_shows_portal_delivery_log(self):
        """Verify that approved review shows portal delivery log."""
        self.staff_sign_in()
        self.details["review"] = {"decision": "no_prescription", "patient_summary": "Fictional summary",
                                  "approved_at": "2026-11-30T14:00:00+00:00",
                                  "edited_note": {name: "" for name, _ in self.module.REVIEW_NOTE_FIELDS}}
        self.details["notification"] = {"sent_at": "2026-11-30T14:00:00+00:00", "read_at": None}
        page = self.browser.get(REVIEW, base_url=BASE_URL).data
        self.assertIn(b"Patient portal message sent", page)
        self.assertIn(b"Unread", page)
        self.assertIn(b"View message in conversation", page)

    def test_save_with_old_designation_rule_preserves_form_and_explains_migration(self):
        """Verify that save with old designation rule preserves form and explains migration."""
        self.staff_sign_in()
        self.save_error = APIError({
            "code": "22023",
            "message": "Only designated fictional encounters support simulated prescriptions",
            "details": "Private database details",
        })
        response = self.post(action="save_review", decision="simulated_prescription",
                             patient_summary="Fictional edited summary", patient_directions="Demo follow-up",
                             item="Fictional item", dose="Demo", route="Demo", frequency="Demo",
                             duration="Demo", quantity="1", refills="0")
        self.assertEqual(response.status_code, 400)
        for text in (b"remove_simulation_designation", b"Fictional edited summary", b"Fictional item",
                     b"Demo follow-up"):
            self.assertIn(text, response.data)
        self.assertNotIn(b"Private database details", response.data)
        self.assertNotIn("approve_clinician_visit_review", [name for name, _ in self.calls])

    def test_approved_directions_without_prescription_require_patient_access(self):
        """Verify that approved directions without prescription require patient access."""
        self.assertEqual(self.browser.get(SUMMARY, base_url=BASE_URL).location, "/patient/login")
        self.patient_sign_in()
        self.assertEqual(self.browser.get(SUMMARY, base_url=BASE_URL).status_code, 404)
        self.summary = {"summary": "Fictional approved summary", "decision": "no_prescription",
                        "approved_at": "2026-11-30T14:00:00+00:00", "prescription": None,
                        "directions": "Fictional individualized follow-up"}
        page = self.browser.get(SUMMARY, base_url=BASE_URL).data
        self.assertIn(b"Directions to Patient", page)
        self.assertIn(b"Fictional individualized follow-up", page)
        self.assertIn(b"No prescription recorded", page)

    def test_access_denied_for_unassigned_clinician(self):
        """Verify that access denied for unassigned clinician."""
        self.staff_sign_in()
        self.allowed = False
        response = self.browser.get(REVIEW, base_url=BASE_URL)
        self.assertEqual(response.status_code, 403)
        self.assertNotIn(b"Fictional private database error", response.data)
        self.assertIn(b"Ask a U Screen admin", response.data)
        self.assertNotIn(b"Assign to me and open review", response.data)

    def test_unassigned_admin_must_explicitly_assign_before_opening_review(self):
        """Verify that unassigned admin must explicitly assign before opening review."""
        self.staff_sign_in("admin")
        self.allowed = False
        response = self.browser.get(REVIEW, base_url=BASE_URL)
        self.assertEqual(response.status_code, 403)
        self.assertIn(b"Assign to me and open review", response.data)
        self.assertNotIn(b"Fictional AI draft", response.data)
        self.assertEqual([name for name, _ in self.calls], ["clinician_visit_review"])

    def test_portal_only_renders_approved_summary_and_non_dispensable_label(self):
        """Verify that portal only renders approved summary and non dispensable label."""
        self.assertEqual(self.browser.get(SUMMARY, base_url=BASE_URL).location, "/patient/login")
        self.patient_sign_in()
        self.assertEqual(self.browser.get(SUMMARY, base_url=BASE_URL).status_code, 404)
        self.summary = {"summary": "Fictional approved summary", "decision": "simulated_prescription",
                        "approved_at": "2026-11-30T14:00:00+00:00",
                        "prescription": {"item": "Fictional Demo Item", "directions": "Fictional directions"},
                        "edited_note": "Fictional private note"}
        response = self.browser.get(SUMMARY, base_url=BASE_URL)
        self.assertIn(b"Fictional approved summary", response.data)
        self.assertIn(b"Non-dispensable", response.data)
        self.assertNotIn(b"Fictional private note", response.data)

    def test_drug_allergies_visible_and_clinical_edits_are_structured(self):
        self.staff_sign_in()
        self.details["drug_allergies"] = {"status": "known", "medications": ["Fictional A", "Fictional B"]}
        page = self.browser.get(REVIEW, base_url=BASE_URL).data
        self.assertLess(page.index(b"Medication Allergies"), page.index(b"Review and edit SOAP note"))
        self.assertIn(b"Patient-reported", page)
        self.assertIn(b"Fictional B", page)
        draft_box = page.split(b'View original AI SOAP draft', 1)[1].split(b'</details>', 1)[0]
        for value in (b'Drug Allergies', b'From intake', b'Fictional A', b'Fictional B'):
            self.assertIn(value, draft_box)
        response = self.post(action="save_review", decision="no_prescription", patient_summary="Demo summary",
                             allergy_status="known", allergy_medications="Fictional C", allergy_verified="1")
        self.assertEqual(response.status_code, 303)
        self.assertEqual(self.calls[-1][1]["p_drug_allergies"], {
            "status": "known", "medications": ["Fictional C"], "verified": True,
        })

    def test_results_require_patient_session_and_render_only_approved_details(self):
        path = SUMMARY.replace("/summary", "/results")
        self.assertEqual(self.browser.get(path, base_url=BASE_URL).location, "/patient/login")
        self.patient_sign_in()
        self.assertEqual(self.browser.get(path, base_url=BASE_URL).status_code, 404)
        self.results = {"reason": "uti", "created_at": "2026-12-16T12:00:00Z",
                        "status": "submitted", "safety": "CONTINUE", "approved_visit": None,
                        "ai_note": "Private fictional draft"}
        page = self.browser.get(path, base_url=BASE_URL).data
        self.assertIn(b"Awaiting clinician review", page)
        self.assertIn(b"2026-12-16", page)
        self.assertIn(b"Urinary tract infection", page)
        self.assertNotIn(b"Private fictional draft", page)
        self.results.update(status="completed", approved_visit={
            "decision": "simulated_prescription", "approved_at": "2026-12-16T12:00:00Z",
            "summary": "Fictional approved summary", "directions": "Fictional follow-up",
            "prescription": {"item": "Fictional medication"},
        })
        page = self.browser.get(path, base_url=BASE_URL).data
        for label in (b"Fictional approved summary", b"Fictional follow-up", b"Fictional medication",
                      b"Demonstration Only", b"Visit completed"):
            self.assertIn(label, page)

    def test_stopped_results_show_safety_guidance_without_submission(self):
        self.patient_sign_in()
        path = SUMMARY.replace("/summary", "/results")
        for safety, heading in (("URGENT", b"Prompt Medical Evaluation Recommended"),
                                ("EMERGENCY", b"Emergency Medical Evaluation")):
            self.results = {"safety": safety, "status": "screening_stopped", "approved_visit": None}
            page = self.browser.get(path, base_url=BASE_URL).data
            self.assertIn(heading, page)
            self.assertNotIn(b"Submit Screening", page)
