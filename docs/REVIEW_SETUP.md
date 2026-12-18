# Reviewer setup

## Local configuration

Copy `.env.example` to `.env`. The example contains placeholders and loopback URLs.

| Variable | Value |
| --- | --- |
| `SUPABASE_URL` | Your test project's Supabase URL |
| `SUPABASE_KEY` | Server-only secret or legacy service-role key for guarded database operations |
| `SUPABASE_AUTH_KEY` | Public project key for authentication and user-scoped database requests |
| `FLASK_SECRET_KEY` | A signing secret generated for your local installation |
| `OPENAI_API_KEY` | A server-side OpenAI credential with access to the configured models |
| `U_SCREEN_LOCAL_HTTP` | Set to `1` for the local loopback HTTP demo |
| `U_SCREEN_PATIENT_CONFIRM_URL` | Patient email confirmation URL |
| `U_SCREEN_PATIENT_RECOVERY_URL` | Patient password recovery URL |
| `U_SCREEN_RECOVERY_URL` | Staff password recovery URL |
| `U_SCREEN_GOOGLE_CALLBACK_URL` | Optional Flask callback for Google sign-in |

Keep secrets in the ignored local `.env`. Use the same loopback hostname throughout sign-in so the browser preserves the session cookies and Google sign-in verifier.

## Database

The repository starts with incremental changes. The original project already had these tables in the `public` schema:

- `patient_id`
- `encounters`
- `safety_screenings`
- `uti_symptoms`
- `interview_messages`
- `soap_notes`

For the live demo, use a dedicated Supabase test project with a verified copy of the original schema. Ask the project owner for a schema-only baseline or a provisioned reviewer environment. Once the base schema is present, apply the files in [`supabase/migrations/`](../supabase/migrations/) in filename order, starting with `20261130000000_patient_dashboard.sql` and ending with `20261216000100_screening_results_drug_allergies.sql`. In an existing project, apply only migrations that are missing. Several later files replace function signatures and rely on grants and objects from earlier files.

## Authentication

1. Enable email/password authentication in Supabase. Create and confirm a fictional patient account through U Screen. The registration form expects a confirmation code from the email template.
2. Configure the listed confirmation and recovery URLs in the Supabase Auth redirect allowlist. The app's reset page expects the recovery hash in the URL fragment as `#token_hash=...`. In a Supabase recovery email template, this can be built from the configured redirect URL and token hash as `{{ .RedirectTo }}#token_hash={{ .TokenHash }}`.
3. Create a separate fictional staff account. A project administrator assigns its trusted `app_metadata.role` value as `clinician` or `admin`. Sign in through the staff page. An admin can assign a reviewable encounter to a clinician.
4. For optional Google sign-in, create a Google Web OAuth client using the Supabase provider callback as its redirect URI. Enter the client ID and secret in the Supabase Google provider settings. Add the Flask callback to the Supabase redirect allowlist, then set `U_SCREEN_GOOGLE_CALLBACK_URL` locally. Use a fictional tester account. [Supabase Google setup](https://supabase.com/docs/guides/auth/social-sign-in/auth-google)

## Manual walkthrough

1. Open the homepage, select UTI, enter fictional demographics, and record an explicit drug allergy status. Try a known allergy with two fictional medication names.
2. Complete preliminary screening. On a routine guest encounter, sign in as a patient at the checkpoint and continue the active visit. On a separate urgent or emergency fixture, check that escalation guidance appears and the routine flow stops.
3. Complete and submit a fictional voice interview. Confirm that patient Results shows the submitted status while the draft remains private.
4. Open the same visit in the assigned clinician's workspace. Check the allergy panel and SOAP allergy box. Save a decision and verify that simulated prescribing requires allergy acknowledgment at approval.
5. Reopen the patient Results page and verify the approved summary, directions, and simulated prescription label if applicable. Verify a second patient cannot view that encounter.

Use the mocked suite in the README for offline review. A reviewer without a prepared Supabase project or configured provider account can still install the dependencies and run the suite.

## Submission verification

The capstone verification run reported **95 passed, 0 failed, and 0 skipped** in the mocked Flask suite. The standalone safety example also reported the expected emergency status. The manual OpenAI connectivity script, hosted Supabase, Google sign-in, email delivery, and live browser audio were outside this verification run. These results do not establish clinical accuracy.

The current tracked source and configuration were scanned for common credential patterns and matches to local credential values. The working `.env` is ignored. Older commits in Git history previously tracked an environment file. The project owner reported rotating and revoking the exposed keys.
