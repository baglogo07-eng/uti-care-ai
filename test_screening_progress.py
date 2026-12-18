"""Screening navigation tests with fictional records and simulated providers."""

from types import SimpleNamespace
from unittest.mock import Mock, patch

from test_clinician_auth import AuthTestCase, BASE_URL, FICTIONAL_SESSION
from test_patient_auth import ENCOUNTER_ID, PATIENT_ID


class ScreeningProgressTests(AuthTestCase):
    def setUp(self):
        """Prepare the Flask test client and mock provider state needed by this group of tests."""
        super().setUp()
        self.progress = {
            "owner": None, "encounter_id": ENCOUNTER_ID, "drafts": {},
            "intake": {"first_name": "Fictional", "last_name": "Patient", "age": 33},
            "safety": None, "symptoms": None, "interview_started": False,
            "stopped": False, "submitted": False,
        }
        self.database.rpc.side_effect = self.rpc
        self.saved_events = set()
        self.claim = None
        with self.browser.session_transaction(base_url=BASE_URL) as state:
            state.update(encounter_id=ENCOUNTER_ID, csrf_token="fictional-form-token")

    def rpc(self, name, args):
        """Dispatch the named mocked RPC to fictional test data and capture calls for assertions."""
        if name == "start_guest_screening":
            value = ENCOUNTER_ID
        elif name == "screening_progress":
            value = self.progress
        elif name == "claim_guest_screening":
            self.progress["owner"] = args["p_patient_user_id"]
            value = True
        elif name == "save_owned_screening_step":
            self.assertEqual(args["p_expected_owner"], self.progress["owner"])
            step, data = args["p_step"], args["p_data"]
            if step.startswith("draft_"):
                self.progress["drafts"][step] = data
            elif step == "messages":
                self.saved_events.update((row["source_event_id"], row["role"]) for row in data)
                self.progress["interview_started"] = True
            elif step == "intake":
                self.progress["drug_allergies"] = data["drug_allergies"]
                self.progress["intake"] = {key: value for key, value in data.items() if key != "drug_allergies"}
            else:
                self.progress[step] = data
                self.progress["drafts"].pop("draft_" + step, None)
                if step == "safety":
                    self.progress["stopped"] = data["status"] in ("URGENT", "EMERGENCY")
            value = True
        elif name == "claim_screening_submission":
            if self.progress["submitted"]:
                value = {"status": "submitted"}
            elif not self.progress["interview_started"] or self.progress["drafts"]:
                value = {"status": "blocked"}
            elif self.claim:
                value = {"status": "pending"}
            else:
                self.claim = "fictional-claim"
                value = {"status": "claimed", "claim_id": self.claim}
        elif name == "finish_screening_submission":
            self.claim = None
            self.progress["submitted"] = args["p_note"] is not None
            value = True
        else:
            raise AssertionError(name)
        return Mock(execute=Mock(return_value=SimpleNamespace(data=value)))

    def form(self, path, **fields):
        """Post form fields to path with the current fixture’s form and encounter tokens."""
        return self.browser.post(path, base_url=BASE_URL, data={
            "csrf_token": "fictional-form-token", "screening_id": ENCOUNTER_ID, **fields,
        })

    def api(self, path, **fields):
        """Post JSON fields to path with the current fixture’s request headers."""
        if path == "/generate-soap":
            return self.form(path, **{"guest_follow_up_email": "guest@example.test", **fields})
        return self.browser.post(path, base_url=BASE_URL, json=fields, headers={
            "X-CSRF-Token": "fictional-form-token", "X-Screening-Id": ENCOUNTER_ID,
        })

    def get(self, path):
        """Return the test client response for path using the fixture’s origin."""
        return self.browser.get(path, base_url=BASE_URL)

    def advanced(self):
        """Populate fictional workflow progress through the prerequisites for the interview."""
        self.progress["safety"] = {"status": "CONTINUE", **dict.fromkeys(self.module.SAFETY_FIELDS, False)}
        self.progress["symptoms"] = dict.fromkeys(self.module.SYMPTOM_FIELDS, False)

    def test_continue_and_back_restore_saved_intake_and_answers(self):
        """Verify that continue and back restore saved intake and answers."""
        self.assertIn(b"Safety Screening", self.get("/questionnaire").data)
        safety = dict.fromkeys(self.module.SAFETY_FIELDS, "No")
        self.assertEqual(self.form("/screening", **safety).location, "/uti-assessment")
        symptoms = {"dysuria": "Yes", "nocturia": "No", "cloudy_urine": "Yes"}
        self.assertEqual(self.form("/uti-symptoms", **symptoms).location, "/history")
        self.assertIn(b"Back to Symptoms", self.get("/history").data)
        self.assertIn(b'name="dysuria" value="Yes" checked', self.get("/uti-assessment").data)
        self.assertRegex(self.get("/questionnaire").data, rb'name="fever"[\s\S]*?value="No"\s+checked')
        page = self.get("/screening/intake")
        self.assertIn(b'value="Fictional"', page.data)
        self.assertEqual(self.form("/screening/intake", first_name="Fictional", last_name="Updated",
                                   age="33", sex_assigned_at_birth="female", allergy_status="unknown", allergies_current="1").location, "/questionnaire")
        self.assertIn(b'value="Updated"', self.get("/screening/intake").data)

    def test_back_saves_partial_answers_and_disables_forward_navigation_until_reviewed(self):
        """Verify that back saves partial answers and disables forward navigation until reviewed."""
        self.advanced()
        result = self.form("/screening", navigation="back", fever="Yes")
        self.assertEqual(result.location, "/screening/intake")
        self.assertEqual(self.progress["drafts"]["draft_safety"], {"fever": True})
        self.assertEqual(self.get("/screening/resume").location, "/questionnaire")
        self.assertEqual(self.api("/voice-session").status_code, 403)

    def test_existing_safety_stop_blocks_back_continue_direct_posts_and_submission(self):
        """Verify that existing safety stop blocks back continue direct posts and submission."""
        for flag, status, headline in (
            ("fever", "URGENT", b"Prompt Medical Evaluation Recommended"),
            ("confusion", "EMERGENCY", b"Emergency Medical Evaluation"),
        ):
            with self.subTest(status=status):
                self.progress.update(stopped=False, submitted=False)
                answers = dict.fromkeys(self.module.SAFETY_FIELDS, "No")
                answers[flag] = "Yes"
                self.assertEqual(self.form("/screening", **answers).location, "/screening/stopped")
                self.assertEqual(self.progress["safety"]["status"], status)
                self.assertIn(headline, self.get("/screening/stopped").data)
                for url in ("/screening/intake", "/questionnaire", "/uti-assessment", "/history", "/submission"):
                    self.assertEqual(self.get(url).location, "/screening/stopped")
                self.assertEqual(self.form("/screening", **dict.fromkeys(self.module.SAFETY_FIELDS, "No")).location,
                                 "/screening/stopped")
                self.assertEqual(self.api("/generate-soap").status_code, 403)

    def test_patient_resumes_saved_interview_after_browser_session_is_lost(self):
        """Verify that patient resumes saved interview after browser session is lost."""
        self.advanced()
        self.progress.update(owner=PATIENT_ID, interview_started=True)
        patient_auth = SimpleNamespace(get_user=Mock(return_value=SimpleNamespace(user=SimpleNamespace(
            id=PATIENT_ID, email_confirmed_at="confirmed", app_metadata={}))))
        patient_db = Mock(auth=patient_auth)
        patient_db.table.return_value.select.return_value.eq.return_value.eq.return_value.eq.return_value.limit.return_value.execute.return_value = (
            SimpleNamespace(data=[{"encounter_id": ENCOUNTER_ID}])
        )
        self.module.create_client.return_value = patient_db
        self.browser = self.module.app.test_client()
        self.browser.set_cookie(self.module.PATIENT_COOKIE, FICTIONAL_SESSION.access_token)
        self.assertEqual(self.get(f"/patient/resume/{ENCOUNTER_ID}").location, "/screening/resume")
        self.assertEqual(self.get("/screening/resume").location, "/history")
        self.assertIn(b"Resume Interview", self.get("/history").data)
        patient_db.postgrest.auth.assert_called_once_with(FICTIONAL_SESSION.access_token)

    def test_replayed_transcript_event_keeps_one_message_and_old_tab_is_rejected(self):
        """Verify that replayed transcript event keeps one message and old tab is rejected."""
        self.sign_in_as_owner()
        self.advanced()
        for _ in range(2):
            self.assertEqual(self.api("/save-voice-message", message_id="fictional-item", role="user",
                                      content="Fictional answer").status_code, 200)
        self.assertEqual(self.saved_events, {("voice:fictional-item", "user")})
        self.assertEqual(self.form("/uti-symptoms", screening_id="old-encounter").status_code, 409)

    def test_submission_requires_patient_interview_and_repeated_submission_generates_once(self):
        """Verify that submission requires patient interview and repeated submission generates once."""
        self.sign_in_as_owner()
        self.advanced()
        self.assertEqual(self.get("/submission").location, "/screening/resume")
        self.assertEqual(self.api("/generate-soap").status_code, 409)
        self.progress["interview_started"] = True
        self.assertIn(b"Submit Screening", self.get("/submission").data)
        with patch.object(self.module, "get_interview_transcript", return_value="USER: Fictional answer"), \
                patch.object(self.module, "generate_soap_note", return_value={"hpi": "Fictional"}) as generate:
            self.claim = "parallel-worker"
            self.assertEqual(self.api("/generate-soap").status_code, 409)
            generate.assert_not_called()
            self.claim = None
            self.assertTrue(self.api("/generate-soap").json["saved"])
            self.assertTrue(self.api("/generate-soap").json["saved"])
            generate.assert_called_once()
        self.assertIn(b"Screening submitted", self.get("/submission").data)
        self.assertNotIn(b"Fictional", self.get("/submission").data)
        self.assertIn(b"Return to patient dashboard", self.get("/submission").data)

    def test_failed_soap_generation_releases_claim_for_retry(self):
        """Verify that failed SOAP generation releases claim for retry."""
        self.sign_in_as_owner()
        self.advanced()
        self.progress["interview_started"] = True
        with patch.object(self.module, "get_interview_transcript", return_value="USER: Fictional answer"), \
                patch.object(self.module, "generate_soap_note", side_effect=[RuntimeError(), {"hpi": "Fictional"}]):
            self.assertEqual(self.api("/generate-soap").status_code, 503)
            self.assertIsNone(self.claim)
            self.assertTrue(self.api("/generate-soap").json["saved"])

    def sign_in_as_owner(self):
        """Bind an authenticated test patient to the active encounter."""
        self.progress["owner"] = PATIENT_ID
        self.sign_in_patient()
        with self.browser.session_transaction(base_url=BASE_URL) as state:
            state["patient_encounter_owner"] = PATIENT_ID

    def sign_in_patient(self):
        """Install a verified patient cookie without changing encounter ownership."""
        user = SimpleNamespace(id=PATIENT_ID, email_confirmed_at="confirmed", app_metadata={})
        self.password_auth.get_user.return_value = SimpleNamespace(user=user)
        self.browser.set_cookie(self.module.PATIENT_COOKIE, FICTIONAL_SESSION.access_token)

    def test_guest_can_complete_preliminary_steps_but_cannot_submit_or_interview(self):
        self.advanced()
        self.progress["interview_started"] = True
        self.assertIn(b"verified patient account", self.get("/history").data)
        self.assertIn(b"Patient sign-in", self.get("/submission").data)
        for path in ("/voice-session", "/save-voice-message", "/chat", "/generate-soap"):
            self.assertEqual(self.api(path).status_code, 403)
        self.assertFalse(any(call.args[0] == "claim_screening_submission"
                             for call in self.database.rpc.call_args_list))

    def test_guest_transfer_uses_signed_screening_and_is_retry_safe(self):
        self.advanced()
        request_id = "fictional-original-form"
        with self.browser.session_transaction(base_url=BASE_URL) as state:
            state["active_guest_intake_id"] = request_id
            state["guest_intake_id"] = "a-different-form"
        path = "/patient/continue-guest-screening"
        self.assertEqual(self.form(path).location, "/patient/login")
        self.sign_in_patient()
        self.assertIn(b"Continue with my account", self.get("/history").data)
        for _ in range(2):
            result = self.form(path, screening_id="injected-encounter", patient_user_id="injected-user")
            self.assertEqual(result.location, "/screening/resume")
        claims = [call.args for call in self.database.rpc.call_args_list if call.args[0] == "claim_guest_screening"]
        self.assertEqual(claims, [("claim_guest_screening", {
            "p_encounter_id": ENCOUNTER_ID, "p_guest_request_id": request_id,
            "p_patient_user_id": PATIENT_ID,
        })])
        self.assertIn(b"Start Interview", self.get("/history").data)
        self.assertEqual(self.progress["symptoms"], dict.fromkeys(self.module.SYMPTOM_FIELDS, False))

    def test_signed_in_patient_cannot_claim_encounter_from_request_body(self):
        self.sign_in_patient()
        with self.browser.session_transaction(base_url=BASE_URL) as state:
            state.pop("encounter_id")
        result = self.form("/patient/continue-guest-screening", guest_intake_id="forged")
        self.assertEqual(result.status_code, 409)
        self.database.rpc.assert_not_called()

    def test_authenticated_submission_does_not_collect_guest_contact(self):
        """Verify that authenticated submission does not collect guest contact."""
        self.advanced()
        self.progress.update(owner=PATIENT_ID, interview_started=True)
        with self.browser.session_transaction(base_url=BASE_URL) as state:
            state["patient_encounter_owner"] = PATIENT_ID
        patient = SimpleNamespace(id=PATIENT_ID, email_confirmed_at="confirmed", app_metadata={})
        self.password_auth.get_user.return_value = SimpleNamespace(user=patient)
        self.browser.set_cookie(self.module.PATIENT_COOKIE, FICTIONAL_SESSION.access_token)
        self.assertNotIn(b'guest_follow_up_email', self.get("/submission").data)
        with patch.object(self.module, "get_interview_transcript", return_value="USER: Fictional answer"), \
                patch.object(self.module, "generate_soap_note", return_value={"hpi": "Fictional"}):
            self.assertTrue(self.form("/generate-soap").json["saved"])
        self.database.rpc.assert_any_call("claim_screening_submission", {"p_encounter_id": ENCOUNTER_ID})

    def test_signed_out_visitors_cannot_skip_intake(self):
        """Verify that signed out visitors cannot skip intake."""
        self.browser = self.module.app.test_client()
        for path in ("/questionnaire", "/uti-assessment", "/history", "/submission"):
            self.assertEqual(self.get(path).location, "/")

    def test_guest_intake_retry_uses_same_signed_screening_and_can_resume(self):
        """Verify that guest intake retry uses same signed screening and can resume."""
        self.browser = self.module.app.test_client()
        self.get("/")
        with self.browser.session_transaction(base_url=BASE_URL) as state:
            csrf = state["csrf_token"]
            guest_id = state["guest_intake_id"]
        form = {"csrf_token": csrf, "guest_intake_id": guest_id, "first_name": "Fictional",
                "last_name": "Patient", "age": "33", "sex_assigned_at_birth": "male", "allergy_status": "unknown", "allergies_current": "1"}
        for _ in range(2):
            response = self.browser.post("/submit", base_url=BASE_URL, data=form)
            self.assertEqual(response.location, "/screening/resume")
        self.assertEqual(self.database.rpc.call_count, 2)
        self.database.rpc.assert_called_with("start_guest_screening", {
            "p_request_id": guest_id, "p_first_name": "Fictional", "p_last_name": "Patient", "p_age": 33, "p_sex_assigned_at_birth": "male",
            "p_drug_allergies": {"status": "unknown", "medications": []},
        })
        self.assertIn(b"Resume Guest Screening", self.get("/").data)
        self.assertEqual(self.get("/screening/resume").location, "/questionnaire")

    def test_resumed_voice_session_keeps_model_and_transcription_settings(self):
        """Verify that resumed voice session keeps model and transcription settings."""
        self.sign_in_as_owner()
        self.advanced()
        self.progress["interview_started"] = True
        provider = Mock()
        provider.json.return_value = {"value": "fictional-ephemeral-credential"}
        with patch.dict("os.environ", {"OPENAI_API_KEY": "fictional-key"}), \
                patch.object(self.module, "get_interview_transcript", return_value="USER: Fictional answer"), \
                patch.object(self.module.requests, "post", return_value=provider) as create:
            response = self.api("/voice-session")
            self.assertEqual(response.status_code, 200)
            self.assertIsNone(response.json["welcome"])
        realtime = create.call_args.kwargs["json"]["session"]
        self.assertEqual(realtime["model"], "gpt-realtime-mini")
        self.assertEqual(realtime["audio"]["input"]["transcription"]["model"], "gpt-4o-mini-transcribe")
        self.assertIn("USER: Fictional answer", realtime["instructions"])

    def test_new_voice_session_uses_only_current_structured_briefing(self):
        """Verify that new voice session uses only current structured briefing."""
        self.sign_in_as_owner()
        self.advanced()
        self.progress["intake"]["sex_assigned_at_birth"] = "prefer_not_to_answer"
        provider = Mock()
        provider.json.return_value = {"value": "fictional-ephemeral-credential"}
        with patch.dict("os.environ", {"OPENAI_API_KEY": "fictional-key"}), \
                patch.object(self.module, "get_interview_transcript") as transcript, \
                patch.object(self.module.requests, "post", return_value=provider) as create:
            response = self.api("/voice-session")
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json["welcome"], {
                "text": ("Hi! Welcome to U Screen. I'm sorry you're not feeling well today. "
                         "Let's get your medical history documented so your clinician has the information they need "
                         "to help you feel better. First, can you tell me a little about what's been going on?"),
                "audio_url": "/static/audio/interview-welcome.m4a",
            })
        instructions = create.call_args.kwargs["json"]["session"]["instructions"]
        transcript.assert_not_called()
        self.assertIn('"sex_assigned_at_birth": "Prefer not to answer"', instructions)
        self.assertIn('"urinary_symptoms":', instructions)
        self.assertIn("Do not infer reproductive anatomy", instructions)
        self.assertIn("Please click Finish Interview and Continue", instructions)
        self.assertNotIn('"first_name"', instructions)
        self.assertIn(b'data-resuming="false"', self.get("/history").data)

    def test_two_guest_forms_in_same_browser_choose_different_visits(self):
        """Verify that two guest forms in same browser choose different visits."""
        self.browser = self.module.app.test_client()
        fresh_encounter = "eeeeeeee-eeee-4eee-eeee-eeeeeeeeeeee"
        requests = {}

        def guest_rpc(name, args):
            """Simulate guest encounter creation and reuse by request ID within this test."""
            if name == "start_guest_screening":
                encounter = requests.setdefault(args["p_request_id"],
                                                fresh_encounter if requests else ENCOUNTER_ID)
                return Mock(execute=Mock(return_value=SimpleNamespace(data=encounter)))
            self.progress["encounter_id"] = args["p_encounter_id"]
            return self.rpc(name, args)

        self.database.rpc.side_effect = guest_rpc
        def open_guest_form(name):
            """Open a fresh guest form and submit fictional intake with the supplied name."""
            page = self.get("/")
            self.assertNotIn(b'value="Prior fictional patient"', page.data)
            with self.browser.session_transaction(base_url=BASE_URL) as state:
                return {"csrf_token": state["csrf_token"], "guest_intake_id": state["guest_intake_id"],
                        "first_name": name, "last_name": "Guest", "age": "33", "sex_assigned_at_birth": "female", "allergy_status": "unknown", "allergies_current": "1"}

        first = open_guest_form("Prior fictional patient")
        self.assertEqual(self.browser.post("/submit", base_url=BASE_URL, data=first).status_code, 303)
        self.progress["submitted"] = True
        self.assertEqual(self.get("/screening/resume").location, "/submission")
        second = open_guest_form("Second fictional patient")
        self.assertEqual(self.browser.post("/submit", base_url=BASE_URL, data=first).status_code, 409)
        for _ in range(2):
            self.assertEqual(self.browser.post("/submit", base_url=BASE_URL, data=second).status_code, 303)
        self.assertEqual(set(requests.values()), {ENCOUNTER_ID, fresh_encounter})
        with self.browser.session_transaction(base_url=BASE_URL) as state:
            self.assertEqual(state["encounter_id"], fresh_encounter)
        stale = self.browser.post("/screening", base_url=BASE_URL, data={
            "csrf_token": second["csrf_token"], "screening_id": ENCOUNTER_ID,
        })
        self.assertEqual(stale.status_code, 409)
