# U Screen

U Screen is an educational capstone that demonstrates AI-assisted urinary symptom intake and clinician review using fictional patients. It guides patients through structured screening, uses an AI interview to collect history, and gives clinicians a workspace to review and approve patient-facing results.

## What to evaluate

| Patient workflow | Clinician workflow |
| --- | --- |
| Sign in by email or optionally with Google. Save demographics and reuse them across separate visits. | Sign in with a trusted staff role. Assign encounters and review screening answers, transcripts, and AI-drafted SOAP notes. |
| Choose a reason for the visit. UTI is the supported pathway. Guests can complete preliminary screening and transfer the active visit to a verified patient account. | Review the separate Drug Allergies section, edit the draft, and approve a summary with or without a simulated prescription. Simulated prescribing requires explicit allergy acknowledgment. |
| Complete safety screening, symptoms, the voice interview, and submission. Safety stops show escalation guidance. | Use encounter-specific messages and review the audit trail for approval and portal delivery. |
| Resume unfinished visits and read owned results, approved summaries, and messages. | Approved simulated prescriptions are labeled **Non-dispensable — Demonstration Only**. |

## Architecture

Flask serves Jinja pages and browser JavaScript. Supabase Auth verifies patient and staff sessions. PostgreSQL stores profiles, encounters, review revisions, messages, and audit records. Row-level security and guarded database functions enforce patient ownership and clinician assignment. The browser connects to OpenAI Realtime over WebRTC using a temporary credential minted by Flask. Flask separately requests a structured SOAP draft for clinician review.

## Install and run

Use Python 3.10 or later. The package versions were tested with Python 3.10.11. Live review requires a configured Supabase test project, an OpenAI API key with access to the configured models, and a microphone-capable browser for the voice interview. The offline tests need only the Python dependencies.

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
cp .env.example .env
```

Fill in `.env` using [the setup guide](docs/REVIEW_SETUP.md). It explains the required Supabase base schema, migration order, and Auth setup. Generate your own Flask signing secret with `python -c "import secrets; print(secrets.token_hex(32))"`. Keep the resulting value in your local `.env`.

```sh
python app.py
```

Open [U Screen](http://127.0.0.1:5051/), [patient sign-in](http://127.0.0.1:5051/patient/login), or [clinician sign-in](http://127.0.0.1:5051/clinician/login).

## Automated tests

```sh
python -m unittest -v test_clinician_auth test_clinician_navigation test_patient_auth test_patient_profile test_screening_progress test_visit_approval test_visit_messages
python Test_safety.py
```

The first command runs **95 test cases** using Flask’s test client, fictional fixtures, and mocked Supabase and OpenAI calls. The second command prints a separate fictional safety example. Use the explicit module list. Unrestricted discovery can import `test_interview.py`, a manual smoke script that calls OpenAI at import time.

The automated suite checks application behavior, including role gates, encounter ownership, safety routing, submission, allergy validation, approval, and messaging. Live provider credentials, email delivery, browser WebRTC behavior, and the hosted database need separate integration checks. Clinical accuracy requires independent evaluation.

## Directory structure

| Path | Contents |
| --- | --- |
| `app.py` | Flask routes, authentication, workflow guards, database and OpenAI calls |
| `services/` | Deterministic safety rules, profile validation, and drug allergy validation |
| `templates/` | Patient and clinician Jinja pages |
| `static/` | Browser scripts, stylesheet, branding, and interview welcome audio |
| `supabase/migrations/` | Incremental Supabase schema updates, authorization policies, and database functions |
| `test_*.py`, `Test_safety.py` | Route tests and standalone smoke scripts |
| `docs/REVIEW_SETUP.md` | Reviewer environment, database, authentication, and manual walkthrough |

## Limitations and future work

- Use fictional data. U Screen is a capstone prototype and has not undergone clinical validation.
- The repository migrations depend on an existing base schema. A verified schema-only baseline is needed for an independent fresh database install.
- Unsupported visit reasons show an availability notice. Prescriptions remain simulations, and insurance information is for demonstration.
- Future work includes a reproducible database bootstrap, automated browser and hosted integration checks, and independent clinical assessment.
