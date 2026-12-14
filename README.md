# Firstfolio | Automated Employee Onboarding Document Processor

Firstfolio is an operations workspace for turning HR spreadsheets into downloadable onboarding packs. Operators can find a batch, see which rosters need review, and inspect actual generation outcomes. It shows corrections **before** creating any documents. An employee with a missing field, invalid date, or conflicting ID never gets a letter; valid colleagues in the same spreadsheet can still be processed.

**Stack:** Python, Flask, OpenPyXL, SQLite, and self-hosted Chart.js. [Run locally](#run-locally) · [Try the demo](#five-minute-evaluator-demonstration) · [Deployment guide](#publish-a-public-https-demo-on-render)

![Firstfolio validating its synthetic roster: 6 employee records, 2 eligible, 4 invalid, and 1 blank row skipped.](docs/firstfolio-review.png)

**What to try:** upload the [synthetic roster](sample_data/sample_employees.csv), inspect the four invalid rows, then generate the two eligible letters and download the ZIP. No external API or real employee data is needed.

**Deployment status:** verified locally and configured for Render Free. No public demo URL has been verified yet.

**HR management update:** the [HR implementation report](HR_MANAGEMENT_REPORT.md) covers employee tracking, conflict resolution, versioned templates and letters, named reviewer access, approvals, recovery, audit, reminders and department reports. The existing document studio and its original outputs remain available.

## Run locally

Use CPython **3.11 or newer**. The tested version and the version selected for hosting are 3.13.17. Run the commands from this project's root directory.

**Easy setup with Conda (Windows, macOS, or Linux):** extract the project ZIP or clone the full repository. Open a Conda-enabled terminal (for example, Miniforge Prompt) in the folder containing [environment.yml](environment.yml) and [requirements.txt](requirements.txt). The environment file installs Python 3.13 and uses the project's pinned dependencies.

```shell
conda env create -f environment.yml
conda activate firstfolio
python run.py
```

Open **http://127.0.0.1:5000**. Create the environment only once; on later runs, just activate it and start the app. No `.env` file, password, or database setup is required for local use. Without Conda, use one of the alternatives below.

**Windows PowerShell** (no activation or execution-policy change required):

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe run.py
```

In the delivered Windows workspace, the isolated `.venv` is **already installed**; run just the last command. The ignored `.runtime` supplies its base CPython on this machine because the system launcher provided only 3.10. Neither directory belongs in a deployment or source archive. On another machine, install Python first and recreate the environment.

**Linux:**

```bash
python3.13 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
python run.py
```

Visit **http://127.0.0.1:5000**, or go directly to **http://127.0.0.1:5000/analytics**. Stop the local server with Ctrl+C. This is a loopback-only development server, not a public deployment. Normal document generation and email simulation need no external service after installation. Live email is optional and requires a separately configured SMTP relay.

### Try the HR command centre

1. Start the app using the existing Python commands above. Choose **HR command centre** or open `http://127.0.0.1:5000/hr`. No new dependencies are required.
2. Upload the synthetic roster using **New batch**. In Review, **Inspect data quality and conflicts** opens the same authoritative batch. Search by employee name, ID, department, role, manager, date or status. Filter by department, joining date, outstanding task or issue severity. Use **Data quality** for per-field corrections and CSV/Excel exports.
3. Open an employee to correct a draft row, inspect conflicts, or explicitly exclude it without deleting its history. Exact IDs already used by another generated employee in this active workspace block generation until resolved. Matching mailboxes, matching details, or similar names are cautions, not automatic merges. A fresh spreadsheet replacement is authoritative; unchanged Back/Next navigation does not rerun validation.
4. Open **Templates**, create a named letter containing `{{name}}`, preview it, then choose it in batch Review. Alternatively, apply the current department/role assignments. Both fields matching wins, then role, then department, otherwise the existing batch template. Subsequent library edits or archival do not change the frozen batch letter or its email attachment.
5. Generate normally. From Results open the HR tracker. A generated letter is **pending review**, not complete. Progress counts three actual steps: validation, document generation and explicit approval. Use **Track this batch** from Review to monitor initial generation counts while it runs.
6. To approve in a private local demo, **set `ACCESS_PASSWORD` before starting and sign in before creating your batch**. Anonymous owners may prepare and generate in their private session but cannot approve. Named accounts below enable separate manager, assigned reviewer and read-only sessions.
7. Inspect an employee's current version and confirm approve/reject. Rejection needs a reason. Correcting a rejected letter or restoring an earlier version creates a new pending-review version. Select letters for ZIP download, or select failed rows of one batch to retry them without replacing successful outputs. HR corrections, recovery and restoration do **not** send or resend mail.
8. **Departments** reports current department counts, actual attempted/successful writes, completion and joining months. Its CSV and Excel exports respect the same filters. **Reminders** lists outstanding work once per employee, with a session visibility preference. **Audit history** provides searchable, filtered, read-only event details.

### Optional named workspaces and roles

Without `HR_ACCOUNTS_FILE`, the original session ownership and optional shared-password login still apply. Named mode is opt-in. For a private Windows demo, provision accounts using the project environment. The tool prompts for passwords without echoing them; only Werkzeug hashes are written.

```powershell
.\.venv\Scripts\python.exe -m onboarding.hr_accounts_cli --file .\instance\hr-accounts.json --user lead --workspace demo --role admin
.\.venv\Scripts\python.exe -m onboarding.hr_accounts_cli --file .\instance\hr-accounts.json --user hr --workspace demo --role manager
.\.venv\Scripts\python.exe -m onboarding.hr_accounts_cli --file .\instance\hr-accounts.json --user review --workspace demo --role reviewer
.\.venv\Scripts\python.exe -m onboarding.hr_accounts_cli --file .\instance\hr-accounts.json --user observer --workspace demo --role reader
$env:HR_ACCOUNTS_FILE = (Resolve-Path .\instance\hr-accounts.json).Path
# Generate ONCE for a new workspace. Retain the same key securely on later starts.
$env:SECRET_KEY = .\.venv\Scripts\python.exe -c "import secrets; print(secrets.token_hex(32))"
.\.venv\Scripts\python.exe run.py
```

In Linux, use the activated environment's `python -m onboarding.hr_accounts_cli` and export the same variables. For deployment, use private mounted secret files, a stable signing secret, HTTPS and restricted service-account filesystem permissions. Do not commit the account file or send it to evaluators. `--update` explicitly replaces a provisioned account's password/base policy. Restart after changing that file. Do not casually rotate the signing key or change a workspace identifier: private ownership is derived from both.

- **Admin:** manage templates, employee operations, assignments, approvals, audit, and operational roles for pre-provisioned non-admin accounts **in the same workspace**. Web role changes take effect on the next request.
- **Manager:** manage the same workspace's batches, templates, employee corrections, reviewer assignments, reviews, retries and reports; no privilege administration.
- **Reviewer:** can see, preview, export and decide **only explicitly assigned employee rows**. No batch-wide downloads, unrestricted analytics, roster editing, template management, or global audit.
- **Reader:** read-only access to permitted workspace employee data, documents and reports. Personal preferences and search do not grant any write or approval privilege.

In named mode the named login replaces the shared password gate; there is no shared-password bypass. Legacy private jobs are **not** automatically disclosed to a named workspace. Finish/download those jobs before switching an existing installation, or run the new mode with a different private `JOB_ROOT` and `SESSION_COOKIE_NAME`. Free-hosting storage is still ephemeral; this is not a permanent personnel system.

## Working in the workspace

- **Back to Prepare** reopens the same batch, not a blank upload form. The file picker stays empty by browser design; the **Saved roster** notice identifies the uploaded data already held by the server. Keep it and continue, edit just the letter, or replace the spreadsheet. Native browser Back from the first Review is supported with JavaScript; the explicit Back/Continue controls work without it. Neither navigation nor opening Results sends email.
- **Onboarding email** is off by default. When configured, Review lists the actual recipients and exclusions. Generating without the verification checkbox still produces documents only. Results and Activity inbox distinguish simulation, SMTP acceptance, explicit failures, and unknown outcomes. See [email setup](#optional-onboarding-email).

- **Overview** totals only this session's active batches. "Active" means unexpired and not deleted, not necessarily running. Letters generated counts successful writes, including partial batches; published batches counts batches with published reports. The roster-quality chart compares eligible and invalid rows, with blanks listed separately. Its tabs change the scope. The next-step card directs attention to generation failures, pending validation reviews, or available downloads.
- **Analytics** measures activity over time rather than the current queue. Apply filters, then switch the chart metric in place. **Save this view** remembers one applied range, interval, input format, comparison and metric in the signed session; **Open saved view** restores it and **Forget saved view** removes it. Relative ranges roll forward; custom dates remain fixed. Saving never stores filenames or rows and does not change API defaults. The interval table shows 24 rows per page; the chart, JSON and downloads still span the entire range. Selecting a chart point opens its contributing batches and the matching table page. The metric survives refresh and drill-down. An empty selection shows next steps without loading the chart library.
- **Batch library** lists all owned, unexpired batches, not just the five shown on Overview. Search the filename, full or partial batch ID, or status. Filter awaiting review, published, or batches with invalid rows; sort by activity or filename. Global search is available throughout the workspace; press `/` outside an input or dialog to focus it. Search text travels in a CSRF-protected POST body, not in URLs or query strings.
- **Activity inbox** shows one latest update per active batch, not a permanent event stream. Marking updates read does not change processing status. Subsequent generation produces a newer update. Expired and deleted batches disappear from the inbox, library, and totals.
- **Session settings** changes table spacing and the default inbox filter. The session menu identifies the actual access mode; it is not a personal or organizational account. Preferences and the read timestamp live in the signed session cookie; employee data and filenames do not.
- **Resource center** provides sample downloads, the input field guide and the retention policy. The desktop sidebar becomes a keyboard-accessible navigation menu on smaller screens. Tables scroll within their panels. All core forms, filters, confirmation pages and downloads also work without JavaScript.

## Five-minute evaluator demonstration

1. In **Resource center**, download the [synthetic roster](sample_data/sample_employees.csv) and [default letter](sample_data/sample_template.txt). Select **New batch** and drop the CSV into the upload area.
2. Edit the letter or import the TXT file. Open **Preview with example values**, or use **Restore default**. The editor content is what will be validated; without JavaScript, an attached TXT takes precedence.
3. Select **Validate records**. Expect **6 nonblank records, 2 eligible, 4 invalid, 1 blank skipped**. Choose **Invalid only**. Rows 4 and 5 share an ID, row 7 lacks a role, and row 8 contains February 31. The preview uses the first *actual eligible row*. Use **Edit welcome letter** to revise it without re-uploading. Save or discard edits before generating. Saving preserves the review filter and page; invalid text never replaces the saved letter. A stale browser tab cannot overwrite another tab's saved letter or generate a letter it has not reviewed. Editing is locked once generation starts.
4. Select **Generate documents**. Confirm that only **2** letters will be generated. The activity indicator reports that work is in progress, not an invented percentage.
5. On **Results**, download both individual letters, the processing summary (TXT/JSON), validation report and job log, or **Download ZIP**. Open the ZIP: it contains **two letters and four reports**. ID `0007` retains its leading zeros.
6. Return to **Overview**: one otherwise empty session now shows one published batch and two letters. Search for the filename in **Batch library** and mark its update read in **Activity inbox**. If desired, correct the original CSV and start a **new** batch. **Delete batch and start over** revokes the old batch's downloads. Download links require the originating browser session; they are not share links.

While editing the review letter, an ordinary link or row filter now asks before discarding an unsaved draft. **Cancel** keeps the draft on the current page; **Confirm** leaves the saved letter unchanged. No draft is written to browser storage. Browser-controlled warnings for reload or closing a tab depend on browser support.

Before deleting the demo batch, open **Analytics**. In an otherwise empty session, the current period shows **6 records, 2 letters, 4 invalid records, 1 validated batch**. Filtering to XLSX excludes this CSV. Select a chart point, inspect its underlying events, then download the Excel report. **Refresh** preserves the current interval detail and table page. A newly installed app has no trustworthy previous-period baseline; the dashboard says so rather than inventing growth.

## Input contract

| Required column | Rule |
|---|---|
| `employee_id` | Nonempty, unique after trimming, Unicode NFC normalization and case folding. Every conflicting row is invalid. |
| `name`, `department`, `role`, `manager` | Nonempty text. Unicode is retained in the letter. |
| `joining_date` | Actual calendar date. `YYYY-MM-DD`, `D/M/YYYY`, `DD/MM/YYYY`, or the equivalent day-first hyphen form. `03/04/2026` means **3 April**. Historical dates and Excel-native date cells are supported. Output is ISO. |

- UTF-8 comma-delimited CSV (optional BOM, standard quoting) or standard unencrypted XLSX. Supply column names in the first row. Case, spaces and underscores are normalized. Missing/repeated required columns block the upload. Extra header columns generate a warning; data beyond the header is a row error.
- XLSX reads **only the first worksheet** and warns about others. Formulas and spreadsheet error cells in required fields must be replaced with actual values. Use text cells for identifiers. Simple integer display masks such as `0000` are supported; zeros already lost by the spreadsheet cannot be inferred. No macro execution, formula evaluation, links, or date guessing.
- Completely blank rows are counted separately from records; the data-row limit includes blanks. CSV row numbers are the physical starting lines of records. Excel can omit unstored trailing empty rows.
- Fields are limited to 160 characters; embedded control characters are invalid. Very long invalid values are truncated for review, not silently turned into valid values.
- A UTF-8 TXT template can use `{{employee_id}}`, `{{name}}`, `{{department}}`, `{{role}}`, `{{joining_date}}`, `{{manager}}`. Unknown or incomplete tokens are rejected. Substitution is single-pass and literal, never Jinja or executable user code. Plain text without tokens is allowed. Limit: 16 KiB and 64 tokens.

## Architecture and deliverables

Flask/Jinja renders the workflow. Vanilla JavaScript enhances native forms with drag-and-drop, editable template import, previews, confirmations and busy states. The server independently validates every submission. CSS and icons are served locally. OpenPyXL reads workbooks in read-only mode; defusedxml is installed for defensive XML parsing. Werkzeug supplies HTTP errors and safe download helpers. pytest is the test runner; Gunicorn serves the Linux deployment. Direct external dependencies and their versions are in [requirements.txt](requirements.txt). CSV, date, path, logging, temporary storage, UUID and ZIP handling use the Python standard library.

```text
run.py                    Flask WSGI entry point and local launcher
onboarding/
  __init__.py             Application factory, configuration, CSRF, password gate, headers, errors
  models.py               Employee, Row, Validation and structured validation report
  reader.py               Bounded CSV/XLSX readers and content checks
  validation.py           Row normalization, dates and dataset-wide duplicate detection
  addresses.py            Validation of a single plain recipient mailbox and exact domains
  mailer.py               Email policy, MIME rendering, attachment verification and SMTP transport
  delivery.py             Job-private outbox, background dispatch, attempts and retry safety
  letters.py              Template validation and single-pass substitution
  jobs.py                 Ownership, expiry, generation claims, deletion and cleanup
  generation.py           Safe employee folders, staged files, per-job logging and ZIP
  reports.py              TXT/JSON reports and privacy-conscious server traceback formatting
  routes.py               Upload, review, confirmation, results and authorized downloads
  catalog.py              Compact batch projections, status labels, search/filter/order rules
  workspace.py            Overview, private batch library, inbox, settings, resources, pagination
  analytics.py            UTC windows, event aggregation, aligned comparisons, coverage and KPIs
  analytics_web.py        Shared report pipeline for HTML, JSON, CSV and XLSX
  history.py              Private SQLite archive, schema versioning, retention and coverage boundary
  hr_*.py                 HR authorization, provisioning, private metadata, templates, employee views,
                          workflow transitions, exports, audit pagination and HR routes
  templates/hr/           Command centre, employee/letter review, template library, permissions and audit
  templates/              Shared shell and UI macros; index, library, inbox, settings, resources,
                          compose, review, results, email activity, analytics, confirmation,
                          login and errors; mail/welcome.txt and mail/welcome.html
  static/                 Responsive styles, progressive JS, local SVGs and pinned Chart.js bundle
sample_data/              sample_employees.csv, sample_template.txt
tests/                    Processing, jobs, web, analytics, intake revisions, SMTP and Unix WSGI tests
checks/browser_smoke.py   Repeatable Playwright acceptance test on its own temporary server
checks/hr_smoke.py        Isolated named manager/reviewer approval, recovery-free revision and ZIP flow
tools/vendor_chart.py     Reproduce the pinned, integrity-checked Chart.js bundle and license
requirements.txt          Pinned direct runtime, test and deployment dependencies
requirements-dev.txt      Optional lint, type and browser-test dependencies
.env.example, .gitignore  Configuration reference and private/generated file exclusions
gunicorn.conf.py          Bind address, port, worker/thread count, timeout, restrictive umask
Procfile, render.yaml     Production launch and Render Free Blueprint
README.md                 Setup, architecture, demo, verification and deployment handover
```

**Participant interfaces.** Participant 1 owns the employee model, file reader, validator and letter renderer. `read_sheet(...)` produces numbered rows and warnings; `validate(...)` produces a `Validation`. Only eligible `Row` objects become `Employee` instances; `render_letter(...)` returns their UTF-8-ready personalized text. Participant 2 owns storage, packaging, logging, routes, UI, tests and deployment. The web layer persists the validated snapshot and checked template, not an eligibility list supplied by the browser.

**Generation contract.** Each new job receives a random UUID, owner token and private directory. An exclusive generation claim prevents duplicate work. Results become visible only after a staged directory is published. A row number in each folder name avoids collisions even when two names sanitize identically. A row write failure is counted separately from an invalid input; a ZIP failure leaves successfully published individual files and reports available. A fatal report failure publishes nothing. An interrupted, claimed job cannot overwrite partial work: start a new job.

```text
onboarding_documents.zip
  employees/r2_0007_Avery_Example/onboarding_0007.txt
  employees/r3_0012_Ren_Ito/onboarding_0012.txt
  reports/processing_summary.txt
  reports/processing_summary.json
  reports/validation_report.json
  reports/processing.log
```

The summary includes job ID, UTC time, source filename, row and document counts, warnings, failures and status. Results also show measured processing time through packaging. A status of `complete` means all **eligible** documents and reports were generated, not that every source row was valid.

**Catalog and migration.** New jobs write a small private `overview.json` containing only the uploaded filename, status and counts; generation publishes its final projection alongside the manifest. Workspace pages verify ownership and expiry *before reading those files*. They do not read employee rows or letter contents for indexed jobs. Older jobs without projections are read from their existing review/manifest files without rewriting them. To retain access across upgrades, preserve the private job directory **and** the existing signing key and cookie name.

### Analytics definitions, retention and migration

- **Metrics:** `records = eligible + invalid`; blank rows are separate. Validation contributes batches, eligible, invalid and blank counts at the validation timestamp. Publication contributes only letters, published batches and partial/failed outcomes at its own timestamp. A retry or download does not count as another publication. Invalid rows are not document-writing failures.
- **Periods:** calendar dates and boundaries are UTC. Today and in-progress periods end at request time, not tomorrow at midnight. The comparison shifts every boundary back by the selected range's number of days, so an incomplete day is compared at the same time of day. Weeks begin Monday; months and years use real calendar boundaries. First and last intervals may be partial calendar intervals.
- **Coverage:** outside observable history, missing values are null (displayed as a dash). A partial period can have a recorded count, but not a trustworthy percentage change. Growth is `(current - previous) / previous * 100`, rounded to one decimal place, only for two completely covered periods and a nonzero baseline. Tracking begins at installation; deleted pre-upgrade data cannot be recovered. The history boundary advances after pruning or an archive fault. Increasing retention cannot restore pruned history.
- **Storage:** live counts use the private job projections. At natural expiry, a small SQLite transaction records up to two events per batch before its files are revoked and removed. The archive stores format, timestamps, integer counts and high-entropy token fingerprints. It excludes names, filenames, original job/owner IDs, letter text and employee fields. These are **session-scoped pseudonymous** measures, not public telemetry. Deleting a live job excludes it from retained history. On archive failure, erasure still takes priority; the operator gets a private error log and affected comparisons lose complete coverage.
- **Deployment:** back up the private job directory before upgrading a persistent instance. No external database, SQL credentials or manual migrations are required. The app creates `analytics.sqlite3` under `JOB_ROOT` when history is enabled. Schema v2 adds retention-policy metadata to v1 without replacing event rows. Unknown versions or unrelated schemas are rejected; do **not** delete a database to resolve a version mismatch. On ephemeral hosting, both jobs and aggregate history can disappear on restart.
- **Retention:** `ANALYTICS_HISTORY_DAYS` defaults to 30. Set it to 0 for live-only reporting: no new events are archived and no historical totals are served. If a database already exists, normal cleanup continues under the last positive retention period; disabling does not immediately destroy past records. Re-enabling starts a new reliable coverage window. As with job cleanup, an idle process is not a wall-clock deletion scheduler. Losing or expiring the browser session loses access to its history.
- **Frontend dependency:** Chart.js 4.6.3 is served locally, only on the analytics page. The MIT license and bundled notices are included. No CDN, npm runtime, external analytics service, or client-side employee dataset is required. To reproduce the vendored assets, maintainers can run `python tools/vendor_chart.py` with network access; it verifies a pinned SHA-512 before extracting the two allowlisted files.

### HTTP surface

The UI uses server-rendered HTML, not a separate public REST API. `/healthz` is the unauthenticated JSON readiness endpoint. All other non-static routes follow the configured access gate, job routes additionally require the owner, and all POSTs require the current CSRF token.

| Route | Purpose |
|---|---|
| `GET /`, `GET /jobs/new`, `POST /jobs` | Session overview (optional `scope=all/review/published`), intake form, multipart validation upload |
| `GET/POST /jobs/<uuid>/prepare` | Reopen the owner's saved input; a POST carries the current `revision` and optionally a replacement `sheet`, a changed `template`, or explicit `keep_saved=yes` after a rejected replacement |
| `GET/POST /batches` | Library. Filters: `state=all/review/published/corrections`, `order=recent/oldest/name`, `page`. POST accepts `q` for free-text search. |
| `GET /activity`, `POST /activity/read` | Latest updates (`view=all/unread`) and mark the session's current updates read |
| `GET/POST /settings`, `GET /resources`, `GET /samples/<kind>` | Session preferences, documentation, and public-demo samples (`spreadsheet` or `template`) |
| `GET /jobs/<uuid>`, `POST /jobs/<uuid>/process`, `POST /jobs/<uuid>/discard` | Review (`filter=invalid` optional), confirmed generation, confirmed deletion |
| `POST /jobs/<uuid>/template` | Save checked `template` text before generation; invalid input returns 422, already-claimed batches return 409 |
| `POST /email/check`, `POST /jobs/<uuid>/email` | CSRF-protected connection check (no message); confirmed, owner-only `resume`, `retry` or `resend`. Per-row actions require `row` and the displayed `attempt` number. |
| `GET /jobs/<uuid>/results`, `GET /jobs/<uuid>/download/<item>` | Paginated letters and reports; `item` is a generated row number, allowlisted report name, or `bundle` |
| `GET/POST /login`, `POST /logout` | Shared-password gate when configured, and session sign-out |
| `GET /analytics`, `GET /analytics/data`, `GET /analytics/export/csv`, `GET /analytics/export/xlsx` | Filtered dashboard, aggregate JSON, and report attachments |
| `POST /analytics/saved-view` | CSRF-protected `action=save` or `clear`; accepts the applied report filters plus `metric=records/letters/invalid/batches`. Redirects to the same report. |
| `GET/POST /hr`, `POST /hr/reminders`, `GET /hr/batches/<uuid>/progress` | Scoped employee search, data quality, departments, action reminders and real initial-generation counts |
| `GET /hr/employees/<uuid>/<row>`, `POST …/<action>`, `GET …/versions/<version>` | Employee detail, confirmed and permission-checked transitions, historical/current preview and `?download=1` |
| `POST /hr/selected`, `POST /hr/validation/<fmt>`, `POST /hr/departments/<fmt>` | Selected ZIP or selected failed-row retry; CSV/XLSX issue and department reports |
| `GET /hr/templates`, `GET/POST /hr/templates/edit`, `GET/POST /hr/templates/<id>`, `POST /hr/batches/<uuid>/template` | Create/preview/update/archive/restore templates; freeze a selection or department/role rules into a draft |
| `GET/POST /hr/audit`, `GET/POST /hr/permissions` | Scoped event search and pagination; named administrator-only role management |

The HTML analytics page also accepts `metric` and one-based `page`; these do not narrow the JSON or exports. Review forms submit the current roster/letter `revision`. A mismatch returns HTTP 409. Legacy document-only submissions may omit it on an original batch; it is required once Prepare changes the inputs and for all email approvals. Unchanged bytes and a matching format reuse the validation snapshot. A replacement parses the new file, reuses unchanged per-row results, and recomputes dataset-wide duplicate IDs. If a replacement cannot be validated, generation is blocked until a correction or an explicit return to the saved roster. Raw uploads are not retained just to populate a file picker.

Analytics parameters: `range=today/7d/30d/365d/custom`; for custom ranges include `start` and `end` as inclusive `YYYY-MM-DD` dates (maximum 730 days, no future dates). `grain=auto/hour/day/week/month/year`, `format=all/csv/xlsx`, `compare=previous/off`; optional zero-based `bucket` selects the drill-down interval. Hourly requests are limited to 14 days and daily requests to 400 days. Use a coarser interval for longer ranges. The API returns `as_of`, `coverage_start`, period totals, KPI comparisons, and buckets containing their actual `[start, end_exclusive)` boundaries. It never includes batch filenames, drill-down keys, or employee fields. Invalid requests return 400; the JSON endpoint returns 401 when sign-in is required and 503 when reporting storage cannot be read. Every response is a fresh snapshot; changes between export and display are identifiable by `as_of`.

## Configuration and privacy

[.env.example](.env.example) is a reference, **not automatically loaded**. Set values in PowerShell (`$env:MAX_ROWS = '500'`), with Linux `export`, or in the hosting dashboard. Never put secrets in source control.

### Optional onboarding email

**Start safely: simulation on Windows, with no SMTP credentials.** From the project root in PowerShell, with the regular Python environment installed:

```powershell
$env:EMAIL_ENABLED = 'true'
$env:EMAIL_DRY_RUN = 'true'
.\.venv\Scripts\python.exe run.py
```

In **Session settings → Check email configuration**, simulation makes no network connection. Upload the [synthetic roster](sample_data/sample_employees.csv). Its optional `email` column contains reserved `.invalid` sample addresses. On **Review**, inspect recipients, tick the verification checkbox, and confirm **Generate documents**. In **Results → Email activity**, refresh to see **2 simulated**. No real email is sent. For an automated, controlled relay test run `python -m pytest -q tests/test_mail.py` from the activated environment. It uses a loopback capture server and temporary files.

**Live SMTP:** use a protected deployment, your provider's verified From address, and an organization-approved relay. First test with a roster containing only an address you control. Replace the illustrative host, sender, and domain below with values authorized by your organization; do not use real employee data in a public demo.

```powershell
$env:EMAIL_ENABLED = 'true'
$env:EMAIL_DRY_RUN = 'false'
$env:SMTP_HOST = 'smtp.your-provider.example'
$env:SMTP_PORT = '587'
$env:SMTP_SECURITY = 'starttls'
$env:SMTP_USERNAME = Read-Host 'SMTP username'
$env:SMTP_PASSWORD = [Net.NetworkCredential]::new('', (Read-Host 'SMTP app password' -AsSecureString)).Password
$env:SENDER_EMAIL = 'people@your-company.example'
$env:SENDER_NAME = 'People Operations'
$env:EMAIL_ALLOWED_DOMAINS = 'your-company.example'
$env:ACCESS_PASSWORD = [Net.NetworkCredential]::new('', (Read-Host 'Workspace access password' -AsSecureString)).Password
.\.venv\Scripts\python.exe run.py
```

For production, set the same values through the hosting secret manager, keep `APP_ENV=production` and a stable `SECRET_KEY`, serve behind HTTPS, and use the documented Gunicorn command. On Linux use `export` instead of `$env:`. Restart after configuration changes. **Check email configuration** verifies TLS, authentication and SMTP readiness, without issuing a mail transaction. The current session must pass this check before approving live sending or recovery. Verify every intended address in Review, opt in, and then confirm generation. `EMAIL_ENABLED=false` and a restart disable dispatch; a simulation batch cannot be promoted to live.

| Variable | Meaning |
|---|---|
| `EMAIL_ENABLED`, `EMAIL_DRY_RUN` | Defaults `false`, `true`. Accept `true`/`false`. Invalid settings prevent sending, not document generation. |
| `SMTP_HOST`, `SMTP_PORT`, `SMTP_SECURITY` | `starttls` (default, usually 587) or `ssl` (implicit TLS, usually 465); certificate and hostname verification are required. `loopback` is exclusively for a local capture server at `127.0.0.1` or `::1`, without credentials. |
| `SMTP_USERNAME`, `SMTP_PASSWORD` | Required for a live TLS relay; keep credentials server-side. Do not paste them into chat or Git. |
| `SENDER_EMAIL`, `SENDER_NAME` | Single verified mailbox and printable display name. Dry run may use the reserved default `onboarding@example.invalid`. |
| `EMAIL_ALLOWED_DOMAINS` | Comma-separated exact domains, no wildcards. Mandatory in live mode; `ACCESS_PASSWORD` must also be set. Syntax cannot prove a recipient's identity: the operator must verify it. |
| `EMAIL_ATTACHMENT_LIMIT` | Maximum UTF-8 letter bytes per email; defaults to 1 MiB, configurable up to 10 MiB. Allow for MIME encoding overhead under provider limits. |

Email is **not a seventh required employee field**. The optional column also accepts `Email Address` and `Employee Email`. Missing, malformed, shared or out-of-policy addresses are excluded from email; they do not prevent an otherwise eligible employee from receiving a downloadable document. Invalid employee rows and failed writes are never mailed. Each message contains exactly one text attachment from its own published row; path, size and contents are checked against the approved employee and saved template. The [plain-text](onboarding/templates/mail/welcome.txt) and [HTML](onboarding/templates/mail/welcome.html) bodies are separate, operator-maintained Jinja templates. User-uploaded welcome letters are still literal substitution, never executable templates.

**Outcomes and recovery.** An opted-in job has a private `delivery.sqlite3` inside its expiring job directory. It records row reference, recipient, per-attempt Message-ID, UTC times, status and sanitized reasons. There is no mail history in public analytics or shared ZIPs. Server logs use only job/row/attempt references. The dispatcher has one background thread in the existing single-process deployment; no broker or external worker is required. Explicit generation approval queues email only after publication. An already-published job never queues email again on an ordinary process retry. Pending setup or queued work interrupted by a restart can be resumed explicitly from Results. Merely viewing a page does not dispatch anything.

- **Skipped:** no suitable recipient or published document. **Simulated:** MIME prepared locally; no SMTP contact. **Accepted:** provider acknowledged SMTP DATA; not proof of delivery, reading, or opening.
- **Failed:** definite rejection, connection failure before submission, or attachment failure. Correct the cause and choose **Retry failed**. There is no blind automatic retry.
- **Uncertain:** submission may have succeeded but the reply or worker was lost. Check provider logs using the recorded Message-ID, recipient and timestamp before confirming **Manually resend**. SMTP has no exactly-once guarantee in this situation. Confirmed resends create a distinct, audited attempt; stale/double-clicked actions are rejected.
- A mail failure does not invalidate the document output. Deleting a batch removes its pending work and local delivery history but cannot recall a submitted email. Expiry/restart can interrupt queued work. This is not a permanent enterprise mail audit log.

**Hosting limitation:** [Render Free](https://render.com/docs/free) blocks outbound SMTP on ports 25, 465 and 587. Use simulation there. Live operation requires a host with permitted SMTP egress, provider credentials and your own controlled-recipient verification. No external provider login, real mailbox delivery or bounce/open tracking is claimed.

| Variable | Default | Purpose |
|---|---|---|
| `APP_ENV` | `development` | Use `production` behind HTTPS. Debug mode is off. |
| `SECRET_KEY` | Random per development process | Production requires a stable random secret of at least 32 characters. Rotation invalidates sessions. Render generates one. |
| `ACCESS_PASSWORD` | Unset locally | Optional shared access gate for manual installations. The supplied Render Blueprint generates a separate strong password for new demos. |
| `HR_ACCOUNTS_FILE` | Unset | Optional private JSON username mapping. Each entry contains only `workspace`, `role`, and `password_hash`. Requires a stable explicit `SECRET_KEY` of at least 32 characters. |
| `HR_TEMPLATE_RETENTION_DAYS` | `30` | Named workspace template retention from last change (1–365 days). Legacy libraries use the existing session lifetime. Expiry is recorded when saving. |
| `SESSION_COOKIE_NAME` | `session` | Keep stable for an existing deployment. Use a distinct name **and** `JOB_ROOT` for side-by-side local previews: browsers do not isolate cookies by port. |
| `MAX_UPLOAD_MIB`, `MAX_ROWS` | `2`, `500` | Spreadsheet bytes and data rows. The multipart request has a separate bounded allowance for template and form overhead. |
| `ACCEPTED_TYPES` | `csv,xlsx` | Enable one or both supported formats. Also capped: 64 columns; 256 XLSX parts and 16 MiB declared expanded workbook size. |
| `JOB_TTL_SECONDS`, `MAX_JOBS` | `3600`, `24` | Retention from job creation and maximum simultaneous stored jobs. |
| `ANALYTICS_HISTORY_DAYS` | `30` | Count-only archive retention (0 through 730). Independent of employee-file retention. |
| `JOB_ROOT` | Private `instance/jobs` | Dedicated app-owned directory outside static hosting; never point this at shared data, a public directory or a volume served by another web server. |
| `HOST`, `PORT` | Local `127.0.0.1:5000`; Gunicorn `0.0.0.0:8000` | Render supplies `PORT`; leave `HOST` unset there. |

- Raw uploads are parsed for the request, not retained as permanent source files. Normalized rows, templates and generated documents **do contain employee information** and remain in private job storage until removal. Keep filesystem ACLs and host logs restricted to the service account.
- Downloads check the signed session's random owner against the job before resolving a server-generated artifact. Only allowlisted reports and manifest-listed documents are served. The cookie contains no employee records. POST requests require a CSRF token. Production sets Secure, HttpOnly and SameSite cookies, HSTS, a same-origin content policy and private/no-store responses.
- Per-job logs contain UTC times, job IDs, counts and failed row numbers, not employee names or full records. Server events go to stderr with redacted traceback locations. On a private host, configure rotation/retention in the service manager. Hosted logs are managed by the provider.
- Expired jobs are inaccessible on the next access. Routine requests, including health checks, attempt cleanup at most once per minute and defer it if the store is busy. Reporting and explicit maintenance can force a sweep. An idle server does not promise deletion at the exact expiry second. Files locked by ongoing downloads are retried after access is revoked. For maintenance, run `python -m flask --app run clean-jobs` with the same configuration, preferably when not processing jobs.
- **Additive HR storage:** a job can have a private `hr.sqlite3` for assignments, decisions, corrective versions, conflict acknowledgments and audit events. Managed letters and revisions use `hr-templates.sqlite3`; optional named role overrides use `hr-permissions.sqlite3` under `JOB_ROOT`. Each has a separate application ID and schema version. They initialize transactionally on first write; old jobs can be inspected without rewriting original TXT files or manifests. No destructive migration or external database is required. Back up `JOB_ROOT`, the signing key and any private identity file before upgrading. Unknown versions or unrelated databases are rejected. Job deletion/expiry removes row-level HR data. Template expiry is enforced on reads and physically pruned on template writes or `clean-jobs`. Role history is private operator-managed metadata, not employee content.
- This is a **single-instance, temporary batch processor**, not an HR system of record. Named roles are not SSO, immutable compliance logging or encryption at rest. Use synthetic data publicly. Before handling confidential data, arrange vetted hosting/storage, retention controls, abuse protection and independent privacy/security review.

## Testing and verification

Using the activated virtual environment (or `.\.venv\Scripts\python.exe` on Windows):

```bash
python -m pip check
python -m compileall -q onboarding run.py gunicorn.conf.py tests
python -m flask --app run routes
python -m pytest -q -rs
```

The [HR release report](HR_MANAGEMENT_REPORT.md) records the latest unit, integration, two-engine browser, and production-configuration checks. Previous baselines are in the [launch report](LAUNCH_REPORT.md#precision-patch) and [email/Review report](EMAIL_REVIEW_REPORT.md). SMTP tests use a local capture server and reserved addresses; the real Gunicorn process check requires Unix.

For the development checks, activate the virtual environment and run:

```bash
python -m pip install -r requirements-dev.txt
python -m ruff check onboarding tests checks tools run.py gunicorn.conf.py
ty check --python .venv onboarding run.py gunicorn.conf.py tools checks
python -m playwright install chromium
python -m pytest -q tests checks/browser_smoke.py checks/hr_smoke.py -rs
```

On Windows with Edge installed, use `$env:BROWSER_CHANNEL = 'msedge'` instead of installing Chromium. To include other engines, install their matching binaries (`python -m playwright install firefox webkit`) and set `BROWSER_ENGINES` to a comma-separated list such as `chromium,firefox,webkit`. The Edge channel option applies only to Chromium. Firefox requires a working desktop Microsoft Visual C++ runtime on Windows. The WebKit test is **not** a substitute for testing native Safari on an Apple device. On Linux CI, Playwright may also need system browser libraries. The browser test starts its own loopback server and uses only pytest temporary storage; development browser tools are not in the production requirements.

Validate the hosting manifest locally without uploading source: `python -m check_jsonschema --schemafile https://render.com/schema/render.yaml.json render.yaml`. The schema is fetched from Render; this is not a deployment. The [analytics engineering report](ENGINEERING_REPORT.md) covers the previous release.

Tests cover CSV and XLSX through downloadable personalized bytes; the exact ZIP member list and reports; malformed files, header/size/row limits, duplicate exclusion, dates, Unicode, template errors, filename collisions, concurrent processing, unauthorized downloads, CSRF, expiry, deletion, partial failures and a 500-employee batch. Workspace tests cover isolation across users, searches across 12 batches, sorting and pagination, scoped totals, unread state after generation, gated settings, and fallback for old jobs.

The redesigned browser workflow was exercised from file drop through validation, confirmation and all seven sample download endpoints. Keyboard search, library filters, inbox actions, session settings, form reset, template import and mobile navigation were also exercised. Eight workspace pages (including review and results) were checked at 360, 768, 1024 and 1440 pixels: all 32 page/size combinations returned 200 with no page-level horizontal overflow or browser console errors in that run. This is functional and responsive verification, not an accessibility certification or a multi-tenant production audit.

## Publish a public HTTPS demo on Render

**Status: not deployed.** There is no verified public URL to share yet. Render's official [Flask quickstart](https://render.com/docs/deploy-flask), [Free plan limits](https://render.com/docs/free), [Python version selection](https://render.com/docs/python-version), and [free hosting offer](https://render.com/hosting/docker) were checked for this handover. Render provides Free web services with externally reachable `onrender.com` addresses and managed TLS. It advertises free hosting without a credit card; sign-up and any account-specific verification must be completed by the account owner. Select **Free**, check billing limits and do not accept a paid upgrade unintentionally.

1. Publish the release files, not the ZIP itself, to the root of your Git repository. The default branch must show `render.yaml`, `run.py`, `requirements.txt`, and the `onboarding` directory. Exclude `.venv`, `.runtime`, `.env`, `instance`, logs and all actual employee data.
2. Sign in to [Render](https://dashboard.render.com/). Choose **New > Blueprint**, authorize just that repository and select the branch containing [render.yaml](render.yaml). Rename the service if necessary. Review **Free** before applying.
3. The Blueprint selects Python 3.13.17, production mode, `/healthz`, and **two independently generated secrets**: `SECRET_KEY` for session signing and `ACCESS_PASSWORD` for entry. Obtain the demo password privately in your own service dashboard; never share the signing secret. When updating an existing service, preserve its signing key and existing access policy. Do not copy development `HOST` or `PORT` into Render.
4. Build command: `python -m pip install -r requirements.txt && python -m pip check && python -m pytest -q`. Start command: `gunicorn --config gunicorn.conf.py run:app`. The configuration binds to the provider port, uses one worker with two threads, and never starts the Flask debugger. For manual setup, choose **Web Service > Python 3 > Free**, enter these commands, and set the variables from the Blueprint yourself.
5. In **Events/Logs**, verify installation and tests succeeded, Gunicorn booted, and the health check passed. Copy the **actual HTTPS URL shown by Render**. Open its `/healthz` endpoint and confirm `{"status":"ok"}`. Use the demo sequence above to verify review, generation and all downloads *on that host*. In a private browser window, an original session's download URL must not return the file.
6. Share the dashboard URL (not a job URL) only after those checks pass. If deployment fails, inspect the build/start logs; do not disable the test gate to label the deployment successful.

**Portfolio presentation:** put the verified HTTPS URL in the GitHub repository's **About → Website** field and add a **Live demo** link near the top of this README. Give evaluators the access password privately; never publish it or the signing key.

**Strict zero-cost condition:** use a no-payment-method workspace and confirm **Free** before creating anything. With a payment method attached, bandwidth or build-minute overages can be billable even on a Free service. Stop if a card, paid plan, paid disk, or other charge is required. Render documents 750 shared free instance-hours per workspace/month, 0.1 CPU, 512 MB RAM, sleep after 15 idle minutes, and a cold start of roughly one minute. Local files are ephemeral and can disappear on sleep, restart or redeploy. Download results immediately. These constraints suit a synthetic evaluation, not confidential production HR or durable recordkeeping.
