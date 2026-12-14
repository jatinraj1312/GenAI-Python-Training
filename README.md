# Firstfolio | Automated Employee Onboarding Document Processor

Firstfolio is an operations workspace for turning HR spreadsheets into downloadable onboarding packs. Operators can find a batch, see which rosters need review, and inspect actual generation outcomes. It shows corrections **before** creating any documents. An employee with a missing field, invalid date, or conflicting ID never gets a letter; valid colleagues in the same spreadsheet can still be processed.

**Stack:** Python, Flask, OpenPyXL, SQLite, and self-hosted Chart.js. [Run locally](#run-locally) · [Try the demo](#five-minute-evaluator-demonstration) · [Deployment guide](#publish-a-public-https-demo-on-render)

![Firstfolio validating its synthetic roster: 6 employee records, 2 eligible, 4 invalid, and 1 blank row skipped.](docs/firstfolio-review.png)

**What to try:** upload the [synthetic roster](sample_data/sample_employees.csv), inspect the four invalid rows, then generate the two eligible letters and download the ZIP. No external API or real employee data is needed.

**Deployment status:** verified locally and configured for Render Free. No public demo URL has been verified yet.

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

Visit **http://127.0.0.1:5000**, or go directly to **http://127.0.0.1:5000/analytics**. Stop the local server with Ctrl+C. This is a loopback-only development server, not a public deployment. No account, external API, database **service**, JavaScript build, or network access is needed after installation. Python's SQLite library manages the local count-only analytics archive.

## Working in the workspace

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
  templates/              Shared shell and UI macros; index, library, inbox, settings, resources,
                          compose, review, results, analytics, confirmation, login and error pages
  static/                 Responsive styles, progressive JS, local SVGs and pinned Chart.js bundle
sample_data/              sample_employees.csv, sample_template.txt
tests/                    Processing, jobs, web, analytics, migration and Unix WSGI tests
checks/browser_smoke.py   Repeatable Playwright acceptance test on its own temporary server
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
| `GET/POST /batches` | Library. Filters: `state=all/review/published/corrections`, `order=recent/oldest/name`, `page`. POST accepts `q` for free-text search. |
| `GET /activity`, `POST /activity/read` | Latest updates (`view=all/unread`) and mark the session's current updates read |
| `GET/POST /settings`, `GET /resources`, `GET /samples/<kind>` | Session preferences, documentation, and public-demo samples (`spreadsheet` or `template`) |
| `GET /jobs/<uuid>`, `POST /jobs/<uuid>/process`, `POST /jobs/<uuid>/discard` | Review (`filter=invalid` optional), confirmed generation, confirmed deletion |
| `POST /jobs/<uuid>/template` | Save checked `template` text before generation; invalid input returns 422, already-claimed batches return 409 |
| `GET /jobs/<uuid>/results`, `GET /jobs/<uuid>/download/<item>` | Paginated letters and reports; `item` is a generated row number, allowlisted report name, or `bundle` |
| `GET/POST /login`, `POST /logout` | Shared-password gate when configured, and session sign-out |
| `GET /analytics`, `GET /analytics/data`, `GET /analytics/export/csv`, `GET /analytics/export/xlsx` | Filtered dashboard, aggregate JSON, and report attachments |
| `POST /analytics/saved-view` | CSRF-protected `action=save` or `clear`; accepts the applied report filters plus `metric=records/letters/invalid/batches`. Redirects to the same report. |

The HTML analytics page also accepts `metric` and one-based `page`; these do not narrow the JSON or exports. The review forms send an optional `revision` field on letter saves and generation. A mismatch returns HTTP 409 instead of silently publishing or overwriting a different revision. The no-JavaScript confirmation page carries the revision forward. Existing integrations that omit the optional field retain their previous behavior.

Analytics parameters: `range=today/7d/30d/365d/custom`; for custom ranges include `start` and `end` as inclusive `YYYY-MM-DD` dates (maximum 730 days, no future dates). `grain=auto/hour/day/week/month/year`, `format=all/csv/xlsx`, `compare=previous/off`; optional zero-based `bucket` selects the drill-down interval. Hourly requests are limited to 14 days and daily requests to 400 days. Use a coarser interval for longer ranges. The API returns `as_of`, `coverage_start`, period totals, KPI comparisons, and buckets containing their actual `[start, end_exclusive)` boundaries. It never includes batch filenames, drill-down keys, or employee fields. Invalid requests return 400; the JSON endpoint returns 401 when sign-in is required and 503 when reporting storage cannot be read. Every response is a fresh snapshot; changes between export and display are identifiable by `as_of`.

## Configuration and privacy

[.env.example](.env.example) is a reference, **not automatically loaded**. Set values in PowerShell (`$env:MAX_ROWS = '500'`), with Linux `export`, or in the hosting dashboard. Never put secrets in source control.

| Variable | Default | Purpose |
|---|---|---|
| `APP_ENV` | `development` | Use `production` behind HTTPS. Debug mode is off. |
| `SECRET_KEY` | Random per development process | Production requires a stable random secret of at least 32 characters. Rotation invalidates sessions. Render generates one. |
| `ACCESS_PASSWORD` | Unset locally | Optional shared access gate for manual installations. The supplied Render Blueprint generates a separate strong password for new demos. |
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
- This is a **single-instance, temporary batch processor**, not an HR system of record. A shared password does not provide SSO, per-person roles, regulatory audit guarantees, or encryption at rest. Use synthetic data publicly. For confidential data, require organizational identity, vetted hosting/storage, retention controls, abuse protection and an independent privacy/security review.

## Testing and verification

Using the activated virtual environment (or `.\.venv\Scripts\python.exe` on Windows):

```bash
python -m pip check
python -m compileall -q onboarding run.py gunicorn.conf.py tests
python -m flask --app run routes
python -m pytest -q -rs
```

**Precision patch checks on Windows:** 65 default tests passed. Including the Edge and WebKit workflows: **67 passed, 0 failed, 1 skipped**. The skip is the real Gunicorn startup test, which requires Unix. The Render build is configured to run it; a hosted build has not been verified. Dependency checks, compilation, Ruff, ty and validation against Render's official Blueprint schema passed. See the [engineering results](LAUNCH_REPORT.md#precision-patch) for measurements and verification limits.

For the development checks, activate the virtual environment and run:

```bash
python -m pip install -r requirements-dev.txt
python -m ruff check onboarding tests checks tools run.py gunicorn.conf.py
ty check --python .venv onboarding run.py gunicorn.conf.py tools checks
python -m playwright install chromium
python -m pytest -q tests checks/browser_smoke.py -rs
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
