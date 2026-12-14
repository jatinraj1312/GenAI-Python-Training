# Firstfolio final launch review

**Decision (13 December 2026): ready for an authorized, synthetic-data pilot; not publicly deployed.** The product refinement and local release checks are complete. No provider account was created, no source or employee data was uploaded, and no paid resource or domain was requested.

## Precision patch

The original design, route contracts, authentication model, analytics formulas, database schema and public report formats are unchanged. This patch addresses observed defects; it does not add another service or feature area.

| Area | Verified change |
|---|---|
| Review and navigation | Switching row filters previously lost a draft without warning. The existing confirmation dialog now protects ordinary same-tab links while the review letter is dirty. Cancel keeps the draft and filter; confirming discards only the unsaved edits. Saving and explicitly confirmed deletion do not prompt twice. The native unload listener is attached only while dirty. |
| Responsive corrections | A long corrections table scrolled its headings out of view. At 360 px, after scrolling 180 px, its header stayed at the top (0 px offset) in Edge and WebKit. No page-level overflow was observed. No palette, navigation or page-layout replacement was required. |
| Analytics | Refresh keeps the selected drill-down and interval-table page as well as the metric. A 365-day regression test checks the final page and its contributing batch after following Refresh. |
| Concurrent reads | A reproducible deletion between authorization and metadata read gave a 500. Reads now recheck ownership on a missing file: a revoked job returns 404; expired access remains denied. Missing data in a still-owned job remains a logged server error rather than being hidden as a successful response or ordinary expiration. |
| Resource handling | Ordinary requests no longer wait for a busy housekeeping lock just to check whether cleanup is due. Forced sweeps retain their synchronization. Fixed-name report downloads still require ownership and publication but no longer parse an employee manifest to resolve four allowlisted paths. |
| Private storage | Validated snapshots copy the mutable row maps and warning list without recursively copying immutable strings. New private snapshots and manifests use compact JSON; existing pretty-printed files remain readable. TXT/JSON reports for users are unchanged. No migration or rewrite of stored user data is required. |

### Measurements

Matched, temporary Windows stores ran the original and patched versions in alternating order. The validation fixture contained 500 synthetic employees. Timings are local medians, not a production latency guarantee.

| Measure | Before | After |
|---|---:|---:|
| Private review snapshot | 176,045 bytes | 101,997 bytes |
| Create validated job (24 warm samples per version) | 12.52 ms | 6.33 ms |
| Health request during a deliberately held 250 ms reporting lock (6 samples per version) | 250.72 ms | 1.01 ms |
| Manifest parses to download the four individual reports | 4 | 0 |

### QA and change inventory

- **Baseline:** 64 passed, 1 Unix-only skip. **Final:** 67 passed, 0 failed, 1 Unix-only skip, including two real browser workflows. These exercised login, uploads, validation, draft cancellation/discard, saving, generation, search, settings, inbox, charts, exports, deletion and responsive navigation.
- An intermediate run detected an aborted chart request when the browser test started its next navigation sweep before the restored chart finished loading. The test now waits for the chart to become visible and the page to finish loading. Network-error assertions were not relaxed. A type-checker warning on a new context-manager annotation was also corrected before the final run.
- Ruff, ty, Python compilation, `pip check`, and official Render Blueprint schema validation passed. An isolated production-configuration WSGI import exercised secure cookies, the password and CSRF gates, generation, ZIP integrity, preserved JSON formatting and analytics totals. OSV returned no matches for the 37 queried public Python/npm package versions; this is a point-in-time advisory check, not a security certification.
- **Unverified here:** the real Linux Gunicorn process, native Safari, Firefox, public hosting and production-load behavior. A data-store fault on a still-owned job can correctly produce a 500. No zero-defect claim is made.
- **Changed files:** backend: `onboarding/jobs.py`, `routes.py`, `models.py`, `generation.py`, `reports.py`; UI: `onboarding/static/app.js`, `style.css`, `onboarding/templates/analytics.html`; verification: `tests/test_web.py`, `checks/browser_smoke.py`; documentation: `README.md` and this report. **Dependencies, configuration changes and migrations: none.**

## Earlier launch refinements

| Workflow | Refinement |
|---|---|
| Reviewing a letter | An unsaved-change indicator and **Discard edits** make it clear which letter will be generated. The browser prevents generation while the editor has a draft. Saving returns to the same invalid-row filter and review page. |
| Working in multiple tabs | Browser forms now identify the exact saved letter reviewed. The server checks its revision under the same lock used for saving/generation. A stale write returns 409 and preserves the operator's draft alongside the newer preview. A stale generation returns 409 without creating any letters. Existing clients that omit the optional revision continue to work. |
| Repeating an analytics report | **Save this view** keeps one validated combination of filters and chart metric in this browser session. Operators can reopen, update, or forget it. Relative dates roll forward. No employee values, free-text searches, or filenames are saved. |
| Reading long reports | The chart covers the complete interval range; the accessible table shows 24 rows at a time. Selecting a chart point takes the operator to its interval and the correct table page. Refresh and drill-down retain the chart metric. Neither pagination nor saved views changes the JSON, CSV, or XLSX scope. Empty reports show next steps rather than loading an empty chart. |
| Navigation and presentation | Batch detail pages identify their parent library in the breadcrumb and sidebar. The existing blue/neutral palette, typography, cards and navigation remain. Keyboard focus, numeric alignment, table hover, button feedback and dialog presentation were refined. Motion is disabled for reduced-motion preferences. |

No organization accounts, subscription layer, new database schema, background worker, or external frontend service was added. Existing SQLite history, APIs, owner checks, retention rules, and download formats remain in place.

## Findings and measurements

- **Reproduced:** a tab previewing “Old” could previously generate “New” after an edit in another tab. The updated tests demonstrate that stale generation is rejected and only the newly reviewed version can publish.
- **Reproduced:** unmodified static and health responses refreshed the signed session cookie. A late response could replay an older preferences cookie. They now omit `Set-Cookie`; interactive workspace requests still refresh the session, and assets retain private ETag revalidation.
- **Measured:** with one synthetic published batch, the same 365-day daily report went from **270,026 to 71,366 uncompressed HTML bytes** (73.6% smaller). Five warm in-process requests had a median of **87.14 ms before and 28.09 ms after** on this machine. Only 24 rows were rendered initially; the JSON and chart still contained 365 intervals and CSV exported all 365. These are local response measurements, not public latency guarantees.
- **Found during QA:** a Jinja macro name masked the selected metric on navigation; the template now uses an unambiguous key. WebKit also surfaced a tablet layout issue during early testing. The layout now explicitly constrains its content column and chart canvas; the final viewport checks passed. Download handoffs are distinguished from network failures only for URLs whose downloaded files the test actually opens and verifies.

## Release and security checks

The pre-patch launch run used CPython 3.13.17, a temporary job store for each test, and synthetic records. It did not reset or migrate a running user's database. The precision-patch results above supersede these baseline counts.

| Check | Result |
|---|---|
| Full pytest run, including Edge (Chromium) and Playwright WebKit | **64 passed, 0 failed, 1 skipped**: 62 non-browser tests and two browser workflows passed. |
| Browser acceptance | Password gate, upload, invalid-row review, edit/discard/save, generation, search, inbox, settings, saved report views, chart metric and drill-down, date/format filters, actual CSV and Excel downloads, and deletion. Seven main pages checked at 360, 768 and 1280 px in each passing engine. |
| Regression coverage | Includes session isolation, stale revision rejection, idempotent output, file limits, archive expiry, migration preservation, accurate report totals, no-JavaScript confirmation revision, asset cookies, and large-report paging. |
| Static/build checks | Ruff, ty, Python compilation and `pip check` passed. No new Python runtime dependency. The development-only schema tool validated [render.yaml](render.yaml) against [Render's published schema](https://render.com/schema/render.yaml.json). |
| Firefox | Matching Playwright browser downloaded; launch remained blocked by the host's missing desktop `msvcp140_1.dll`. No system-wide runtime installation or skipped host validation. Rerun after installing the supported [Microsoft Visual C++ Redistributable](https://learn.microsoft.com/en-us/cpp/windows/latest-supported-vc-redist). |
| Safari / Linux | WebKit on Windows is not native Apple Safari. Native Safari was not tested. Gunicorn's Unix process test was skipped on Windows; it remains part of the Render build gate. No usable Linux environment/container engine was available here. |

The configuration review covered production signing-key enforcement, shared-password access, owner-only file/report routes, POST CSRF checks, Secure/HttpOnly/SameSite cookies, HSTS, CSP, cache headers, controlled uploads, private SQLite storage, and redacted errors/logs. Same-origin frontend and backend need no permissive CORS configuration, secret in JavaScript, or authentication callback URL. The new Blueprint generates an access password independently from its signing secret. A local scan of 42 first-party source/config files found no recognized private-key or selected provider-token patterns. This is not a penetration test or a guarantee that every possible secret or vulnerability was detected.

## Hosting assessment and actual deployment attempt

**Selected: one Render Free Python web service.** It runs Flask/Gunicorn, serves the bundled static assets and API from one origin, and supplies a managed-TLS `onrender.com` address. The existing local SQLite archive needs no managed database credentials. Splitting this application into a static frontend and separate API would add complexity without solving its temporary-storage constraint.

- [Render Free](https://render.com/docs/free) and [compute plans](https://render.com/docs/compute-plans): 0.1 CPU, 512 MB RAM, 750 free instance-hours per workspace/month, plus bandwidth/build limits. It sleeps after 15 idle minutes and takes roughly a minute to wake. Files and SQLite history can disappear on sleep, restart or redeploy. A Free service cannot attach a persistent disk.
- [Render regions](https://render.com/docs/regions): Oregon, Ohio, Virginia, Frankfurt and Singapore are listed. Confirm the offered Free region in the actual account before deployment; an existing service cannot simply change region.
- [PythonAnywhere Free](https://help.pythonanywhere.com/pages/FreeAccountsFeatures/) is a plausible WSGI alternative: one app/worker, 512 MiB disk, a 100 CPU-second allowance and one-month web-app expiry. It requires its own account and WSGI configuration. No PythonAnywhere deployment was attempted.
- **Cost boundary:** Free compute alone does not guarantee no charges on a workspace with a payment method. Use a no-payment-method workspace, check allowances, and stop if a card or paid upgrade is required. No paid fallback was selected.
- **Authorization result:** a request to Render's workspace-discovery API (`GET /v1/owners?limit=1`) returned **HTTP 401**. No authorized Render integration/key, service ID, or connected Git repository was available. Service creation therefore could not proceed. No source was sent in that request. A local server was not exposed through a tunnel as a substitute.
- **Public application URL: none. Public backend URL: none.** No public HTTPS, deployment logs, regional availability for a particular account, or hosted workflow has been verified.

## Operator handoff

1. For a local run in the prepared Windows workspace: `.\.venv\Scripts\python.exe run.py`. Default URL: `http://127.0.0.1:5000`. If another instance is in use, give the new process a different `PORT`, `SESSION_COOKIE_NAME`, and `JOB_ROOT` instead of interrupting it.
2. For hosting, place the **source-only release** in the root of a repository you own. Never include a virtual environment, live job directory, database, `.env`, or real employee data. Preserve any existing deployment's signing key and private storage during upgrades.
3. In your authorized Render workspace choose **New > Blueprint**, connect that repository, and confirm the single service uses **Free**. The build installs pinned requirements, checks dependencies, and runs pytest. Startup uses `gunicorn --config gunicorn.conf.py run:app`; `/healthz` is the health endpoint. See the [Flask quickstart](https://render.com/docs/deploy-flask) and the [project runbook](README.md).
4. Retrieve the **access password**, not the signing key, privately from the service environment. Only after a successful build, open the assigned HTTPS URL, sign in, run the synthetic sample, check analytics and both report formats, and verify another session cannot download the first session's outputs. Share the actual workspace URL only after those checks pass.

**Intentionally deferred:** durable multi-instance storage, individual identities/SSO, billing, and use with confidential HR records on a public Free instance. Those require separate operational and privacy decisions, not cosmetic UI changes.
