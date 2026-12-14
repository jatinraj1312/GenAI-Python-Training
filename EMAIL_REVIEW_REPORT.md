# Firstfolio: optional email automation and Review navigation

## What changed

Firstfolio still validates the original six spreadsheet fields, generates only eligible letters, and publishes the same ZIP, summaries and downloads. An optional `email` column and an explicit, per-batch approval add email **after** publication. No provider, payment plan, or new public deployment was configured.

| Area | Implementation |
|---|---|
| Email transport | Python `email`, `smtplib` and `ssl`; independent text and autoescaped HTML body templates. TLS with verified certificates and SMTP authentication for external relays. No new Python dependency. |
| Dispatch controls | Operator environment switch plus dry-run mode; a live configuration requires the shared password gate, an allowlist and a successful, session-specific SMTP check. The check never sends mail. The operator verifies the displayed recipients and approves the current roster/letter revision. |
| Attachment integrity | Exactly one published, size-bounded `.txt` per addressed employee. Validation checks the eligible row, server-generated path, manifest association and personalized text bytes. Invalid employees, shared/bad/missing addresses and failed document writes are not sent. |
| Status and recovery | An opted-in job has a private SQLite outbox and attempt history; it is deleted with the job. A single background dispatcher claims and records each attempt before connecting. Outcome, timestamps, Message-ID and safe failure reason are shown in Results. The Activity inbox shows batch counts without exposing recipient addresses. |
| Duplicate prevention | Refreshing, Back/Next, repeated generation and normal queue resume never replay a completed send. Safe retries require an explicit action and the current attempt number. An interrupted or uncertain submission requires operator reconciliation and a separately confirmed resend. If an already-started ledger disappears, automatic reconstruction/replay is refused. |
| Compatibility | No analytics schema migration, new service, frontend framework, CSS redesign, or modification of existing employee data. Existing jobs without email fields or intake fingerprints remain readable. Mail is disabled by default. |

**Status meanings:** pending setup, queued, sending, simulated (no network), accepted (SMTP acknowledged DATA), failed (definite failure), skipped, or uncertain. Acceptance does not establish mailbox delivery or opening. The frozen ZIP describes document generation; subsequent private email history is deliberately separate.

## Review: observed cause and repair

The original intake posted to create a new job, but the preceding browser-history entry was an unbound `/jobs/new` form. Review had no Prepare link for its existing job. In the baseline Chromium check, browser Back returned to `/jobs/new`; the browser happened to retain a selected file, but resubmitting the old intake had no reference to the already validated batch.

An owned intake token now associates that browser form with the saved batch. **Back to Prepare**, **Continue to Review**, the Review step control, and native browser Back (with JavaScript) use that job's private validation snapshot. The saved filename and editable template are restored; a replacement upload is optional. This preserves the *usable* uploaded roster without storing raw workbook bytes or attempting to set a browser file input programmatically.

Same-content uploads are identified by digest, size and format. For a changed spreadsheet the parser checks its headers and bounds, reuses unchanged per-row validations, and reevaluates duplicate IDs across the full dataset. Inputs are saved under the job lock with a new revision. A stale browser cannot authorize generation. A structural replacement failure blocks generation until corrected or the previous validated roster is explicitly restored. Browsing alone never generates a document, adds an employee, or dispatches email.

Two related issues were addressed: preserving an intentional leading newline in the letter on the Prepare round trip, and preventing a socket-close failure **after** SMTP acceptance from incorrectly classifying a send as safe to retry.

## Verification

- **Final combined result: 88 passed, 0 failed, 1 skipped** on Windows/Python 3.13. The skip was the Linux/Unix Gunicorn startup test; both browser workflows and both local authenticated TLS tests passed.
- The baseline run before code changes had 66 passes, one Chromium smoke failure, and one Unix-only skip. The observed failure was a navigation-canceled request for the local favicon, not an SMTP or application HTTP error. The smoke check now independently verifies the favicon's status and exact bytes and distinguishes that specific cancellation from an actual asset failure.
- Tests cover malformed/shared/missing addresses, disallowed domains, disabled/unconfigured email, recipient approval, cross-session access, CSRF, simulations, MIME text/HTML and isolated attachments, failed writes, mismatched contents, size limits, timeout, rejection, retries, resends, lost acknowledgments, missing ledgers, interrupted workers, and durable queue recovery.
- A controlled local SMTP receiver actually accepted two reserved-address messages. Tests also exercised both **STARTTLS and implicit TLS with authentication and hostname/certificate verification** against that receiver. Its certificate and credentials are generated temporarily for the tests. The test certificate generator requires an OpenSSL executable; no private key or credential is committed.
- Intake tests verify same-job Back/Next, unchanged uploads without a second parse, changed-row-only field validation, dataset-wide duplicate correction, blocked replacements, stale generation rejection and post-publication immutability. Edge and WebKit drive native Back, retained file context, template preservation, simulation, inbox, settings, exports and the existing document workflow.
- Ruff, ty, compilation, `pip check`, and the Render Blueprint schema check were run. The production-configured WSGI entry point was exercised in temporary storage with a generated signing key, password gate, secure cookies, Back/Next, simulated dispatch, actual ZIP and analytics. The actual Gunicorn process needs Unix and is not certified by the Windows run.

## Setup, rollback and limits

Follow [the exact Python/PowerShell setup and mail runbook](README.md#optional-onboarding-email). **Use simulation first.** For live delivery supply real operator credentials in the host secret manager, confirm relay access in Session settings, and test with your own controlled recipient before approving employee addresses. Render Free blocks the standard outbound SMTP ports. No external provider login, production employee message, bounce receipt, open tracking, or public deployment was tested.

The local Git backup branch is `backup/pre-email-review-20261214` (commit `b4e6c080c3c7d9c7ad58090427f91e70d728c687`), including the preexisting staged environment-file changes. No remote branch was replaced. Stop the worker and back up private data before changing versions on a deployed host. New job snapshots and delivery ledgers belong to this version: do not feed a newer snapshot to an older binary. Leave existing private directories intact and use a separate job root for a rollback trial.

**Source inventory:** added `onboarding/addresses.py`, `mailer.py`, `delivery.py`, email body templates, `templates/mail_activity.html`, and the new intake and SMTP test files. Updated the existing model, validator, catalog, generation, jobs, routes, application factory, workspace/inbox, relevant Jinja templates, intake JavaScript, sample roster, environment example, browser smoke and README. No changes were required to the pinned runtime dependencies.
