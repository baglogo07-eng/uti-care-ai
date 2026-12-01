"""Screening navigation tests with fictional records and simulated providers."""

from types import SimpleNamespace
from unittest.mock import Mock, patch

from test_clinician_auth import AuthTestCase, BASE_URL, FICTIONAL_SESSION
from test_patient_auth import ENCOUNTER_ID, PATIENT_ID


class ScreeningProgressTests(AuthTestCase):
    def setUp(self):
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
        if name == "start_guest_screening":
            value = ENCOUNTER_ID
        elif name == "screening_progress":
            value = self.progress
        elif name == "save_screening_step":
            step, data = args["p_step"], args["p_data"]
            if step.startswith("draft_"):
                self.progress["drafts"][step] = data
            elif step == "messages":
                self.saved_events.update((row["source_event_id"], row["role"]) for row in data)
                self.progress["interview_started"] = True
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
        return self.browser.post(path, base_url=BASE_URL, data={
            "csrf_token": "fictional-form-token", "screening_id": ENCOUNTER_ID, **fields,
        })

    def api(self, path, **fields):
        return self.browser.post(path, base_url=BASE_URL, json=fields, headers={
            "X-CSRF-Token": "fictional-form-token", "X-Screening-Id": ENCOUNTER_ID,
        })

    def get(self, path):
        return self.browser.get(path, base_url=BASE_URL)

    def advanced(self):
        self.progress["safety"] = {"status": "CONTINUE", **dict.fromkeys(self.module.SAFETY_FIELDS, False)}
        self.progress["symptoms"] = dict.fromkeys(self.module.SYMPTOM_FIELDS, False)

    def test_continue_and_back_restore_saved_intake_and_answers(self):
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
                                   age="33").location, "/questionnaire")
        self.assertIn(b'value="Updated"', self.get("/screening/intake").data)

    def test_back_saves_partial_answers_and_disables_forward_navigation_until_reviewed(self):
        self.advanced()
        result = self.form("/screening", navigation="back", fever="Yes")
        self.assertEqual(result.location, "/screening/intake")
        self.assertEqual(self.progress["drafts"]["draft_safety"], {"fever": True})
        self.assertEqual(self.get("/screening/resume").location, "/questionnaire")
        self.assertEqual(self.api("/voice-session").status_code, 403)

    def test_existing_safety_stop_blocks_back_continue_direct_posts_and_submission(self):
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
        self.advanced()
        self.progress.update(owner=PATIENT_ID, interview_started=True)
        patient_auth = SimpleNamespace(get_user=Mock(return_value=SimpleNamespace(user=SimpleNamespace(
            id=PATIENT_ID, email_confirmed_at="confirmed", app_metadata={}))))
        patient_db = Mock(auth=patient_auth)
        patient_db.table.return_value.select.return_value.eq.return_value.eq.return_value.limit.return_value.execute.return_value = (
            SimpleNamespace(data=[{"encounter_id": ENCOUNTER_ID}])
        )
        self.module.create_client.return_value = patient_db
        self.browser = self.module.app.test_client()
        self.browser.set_cookie(self.module.PATIENT_COOKIE, FICTIONAL_SESSION.access_token)
        self.assertEqual(self.get("/patient/resume").location, "/screening/resume")
        self.assertEqual(self.get("/screening/resume").location, "/history")
        self.assertIn(b"Resume Interview", self.get("/history").data)
        patient_db.postgrest.auth.assert_called_once_with(FICTIONAL_SESSION.access_token)

    def test_replayed_transcript_event_keeps_one_message_and_old_tab_is_rejected(self):
        self.advanced()
        for _ in range(2):
            self.assertEqual(self.api("/save-voice-message", message_id="fictional-item", role="user",
                                      content="Fictional answer").status_code, 200)
        self.assertEqual(self.saved_events, {("voice:fictional-item", "user")})
        self.assertEqual(self.form("/uti-symptoms", screening_id="old-encounter").status_code, 409)

    def test_submission_requires_patient_interview_and_repeated_submission_generates_once(self):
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
        self.assertEqual(self.form("/screening/new").location, "/")
        self.assertIn(b"Continue as guest", self.get("/").data)

    def test_failed_soap_generation_releases_claim_for_retry(self):
        self.advanced()
        self.progress["interview_started"] = True
        with patch.object(self.module, "get_interview_transcript", return_value="USER: Fictional answer"), \
                patch.object(self.module, "generate_soap_note", side_effect=[RuntimeError(), {"hpi": "Fictional"}]):
            self.assertEqual(self.api("/generate-soap").status_code, 503)
            self.assertIsNone(self.claim)
            self.assertTrue(self.api("/generate-soap").json["saved"])

    def test_signed_out_visitors_cannot_skip_intake(self):
        self.browser = self.module.app.test_client()
        for path in ("/questionnaire", "/uti-assessment", "/history", "/submission"):
            self.assertEqual(self.get(path).location, "/")

    def test_guest_intake_retry_uses_same_signed_screening_and_can_resume(self):
        self.browser = self.module.app.test_client()
        self.get("/")
        with self.browser.session_transaction(base_url=BASE_URL) as state:
            csrf = state["csrf_token"]
            guest_id = state["guest_intake_id"]
        form = {"csrf_token": csrf, "guest_intake_id": guest_id, "first_name": "Fictional",
                "last_name": "Patient", "age": "33"}
        for _ in range(2):
            response = self.browser.post("/submit", base_url=BASE_URL, data=form)
            self.assertEqual(response.location, "/screening/resume")
        self.database.rpc.assert_called_once_with("start_guest_screening", {
            "p_request_id": guest_id, "p_first_name": "Fictional", "p_last_name": "Patient", "p_age": 33,
        })
        self.assertIn(b"Resume Guest Screening", self.get("/").data)
        self.assertEqual(self.get("/screening/resume").location, "/questionnaire")

    def test_resumed_voice_session_keeps_model_and_transcription_settings(self):
        self.advanced()
        self.progress["interview_started"] = True
        provider = Mock()
        provider.json.return_value = {"value": "fictional-ephemeral-credential"}
        with patch.dict("os.environ", {"OPENAI_API_KEY": "fictional-key"}), \
                patch.object(self.module, "get_interview_transcript", return_value="USER: Fictional answer"), \
                patch.object(self.module.requests, "post", return_value=provider) as create:
            self.assertEqual(self.api("/voice-session").status_code, 200)
        realtime = create.call_args.kwargs["json"]["session"]
        self.assertEqual(realtime["model"], "gpt-realtime-mini")
        self.assertEqual(realtime["audio"]["input"]["transcription"]["model"], "gpt-4o-mini-transcribe")
        self.assertIn("USER: Fictional answer", realtime["instructions"])
