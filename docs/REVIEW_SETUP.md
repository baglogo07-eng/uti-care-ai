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

### Initialize a fresh Supabase project

1. Create a dedicated Supabase test project. Keep the project database password private. Supabase provisions the managed Auth schema and database roles when it creates the project.
2. From the repository root, run [`supabase/bootstrap.sql`](../supabase/bootstrap.sql) **first** using the new project's SQL Editor. Run it once in a project with no U Screen tables.
3. In the same project, run the SQL files in [`supabase/migrations/`](../supabase/migrations/) **once each**, in this order. Stop at the first error and resolve it before proceeding.

| Order | Migration |
| ---: | --- |
| 1 | `20261130000000_patient_dashboard.sql` |
| 2 | `20261130000100_screening_progress.sql` |
| 3 | `20261130000200_clinician_messaging.sql` |
| 4 | `20261130000300_visit_approval.sql` |
| 5 | `20261130000400_clinician_navigation.sql` |
| 6 | `20261202000000_fresh_screening_and_intake.sql` |
| 7 | `20261202000100_guest_follow_up_email.sql` |
| 8 | `20261202000200_structured_simulated_prescription.sql` |
| 9 | `20261202000300_visit_patient_directions.sql` |
| 10 | `20261202000400_remove_simulation_designation.sql` |
| 11 | `20261202000500_approved_visit_notification.sql` |
| 12 | `20261215000000_patient_profiles_visit_reason.sql` |
| 13 | `20261216000000_guest_screening_account_transfer.sql` |
| 14 | `20261216000100_screening_results_drug_allergies.sql` |

With `psql`, use the connection details shown in the new project's **Connect** dialog. Export `PGHOST`, `PGPORT`, `PGUSER`, `PGDATABASE`, and the connection's `PGSSLMODE` value in your terminal. Run the following from the repository root and enter the database password at the prompt.

```sh
(
  set -- -f supabase/bootstrap.sql
  for migration in supabase/migrations/*.sql; do
    set -- "$@" -f "$migration"
  done
  psql -X -W -v ON_ERROR_STOP=1 "$@"
)
```

Each file commits its own transaction. If a later file fails, keep track of the last completed file and resume from the failed file after resolving the issue. For an existing U Screen database, apply only the missing migrations. Finally, add the new project's keys to your local `.env` and continue with Authentication below.

### What the baseline contains

The six base table definitions were verified against the hosted PostgreSQL catalogs for column types, defaults, nullability, primary and foreign keys, and the symptom identity sequence. The hosted `encounters.patient_id` column has no declared foreign key. Child screening, symptom, transcript, and SOAP tables have cascading foreign keys to the encounter. The bootstrap preserves those definitions.

The versioned migrations supply the application policies, additional constraints, indexes, triggers, and workflow functions. Supabase-managed Auth objects and project-specific settings are provisioned separately. The bootstrap contains schema definitions only. Create fictional patient and staff accounts through the setup below.

The baseline and all 14 migrations ran in order on an isolated PostgreSQL instance with minimal Supabase Auth roles and identity fixtures. The check included row-level security flags, function grants, one fictional encounter, and denial of that encounter's results to a different patient. The complete sequence was not applied to a fresh hosted Supabase project during verification.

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
