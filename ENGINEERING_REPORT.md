# Firstfolio analytics upgrade: engineering handover

## Result

The reporting workspace is implemented and verified locally on Windows with CPython 3.13.17. A live run of the supplied synthetic roster produced **6 received records, 4 invalid records, 2 letters and 1 validated batch**. Switching the report to XLSX excluded that CSV's activity. Returning to CSV restored the counts in the chart and both downloadable reports. No sample activity is seeded into real dashboards.

## Problems found and repairs

| Finding | Repair and evidence |
|---|---|
| The old catalog retained one latest-activity timestamp. Reusing it for a trend would move roster intake to the publication date and invent activity on that date. | Captured validation and publication separately. Boundary tests place them on different days, include events at the start, exclude events exactly at the end, and compare the same elapsed part of the preceding period. |
| The previous live-only view could not distinguish a period with no events from a period with no surviving history. | Added coverage-aware buckets, nulls for unavailable intervals, a stored retention boundary and explicit zero-baseline handling. Tests cover partial history, history disabled/re-enabled, a longer retention setting, and deduplication. No percentage is reported when it cannot be supported. |
| An invalid employee-table filter silently selected all rows. | The review route now returns a corrective 400 for an unsupported filter; the integration test checks this behavior. |
| A validated welcome letter could not be corrected without starting over. | Added an owner- and CSRF-checked edit before generation. Saving uses a temporary file and atomic replacement under the generation lock. Tests verify the personalized bytes, preservation after invalid edits, denial across sessions, and a 409 after generation starts. |
| Static analysis found an incompatible formatter override and a possibly absent Flask static-directory path. | Matched the base `formatException(ei)` signature and guarded the optional path without removing the private-directory check. The application and build/browser tooling pass ty. |
| The browser requested a missing favicon, causing a real 404 and failing the console check. | Added a local branded SVG favicon and reran the isolated Edge workflow; the test passed without suppressing the error. |
| All static responses previously prohibited storage, including the new chart bundle. | Successful static assets now allow **private revalidation**, not shared caching. A test verifies the asset ETag returns 304 while the analytics API remains `private, no-store`. |

## Product and visualization

- **Analytics dashboard:** a self-hosted Chart.js area/line graph with UTC axes, grid, actual point values, hover highlighting, comparison series, reduced-motion support and keyboard-accessible interval links. Operators can switch the metric rather than compare unrelated scales on the same axis.
- **Period indicators:** received records, generated letters, invalid records, and validated batches. Each reports its observed value, comparison period when enabled, and a signed change or explanation for why no percentage is available. Operational observations are simple calculations on the same snapshot, not forecasts or AI judgments.
- **Controls:** presets, inclusive custom dates, hour/day/week/month/year buckets, CSV/XLSX category, comparison toggle, refresh and current/comparison interval detail. Live batches link to their existing review/results pages; expired history offers counts only.
- **Exports:** CSV interval data and a native XLSX workbook with Summary and Intervals sheets. Both use the same validated filters, UTC boundaries, as-of time and coverage conventions as the dashboard and JSON endpoint.
- **Scope:** retained the spreadsheet processor, existing downloads, password gate, session ownership, batch search, activity inbox and settings. Billing, paid APIs, a fabricated account model, and unconfigured external integrations were not added.

## Backend, data and privacy

`analytics.py` handles UTC window construction, bucketing, comparison and KPI math. `analytics_web.py` serves the dashboard, aggregate JSON and both exports. `history.py` manages the private SQLite event archive. The browser receives aggregate buckets rather than calculating trends from employee records.

Live jobs remain filesystem-based. Natural expiry archives at most two count-only events per batch and removes the private job files. The archive uses a hashed high-entropy owner identifier and a batch fingerprint for deduplication; it does not store raw identifiers, filenames, download links, employees or letter contents. Values in database queries are bound parameters. Generation and explicit deletion retain their existing semantics. Analytics failures are surfaced separately from job downloads.

The archive initializes automatically under `JOB_ROOT`. Schema v2 upgrades v1 without replacing event rows and rejects unknown versions or an unrelated database at that path. The default 30-day count retention is independently configurable; zero disables new history and historical queries. Cleanup is request/maintenance driven, not a guarantee of erasure at the exact second while the server is idle. See the [operator guide](README.md) for backups, configuration changes and coverage semantics.

## Performance and verification

The existing capacity limit bounds the scan of live batch projections. Archived queries use the owner/time index and group events in SQLite. Interval bounds are validated before chart rendering. The **222,343-byte** pinned chart asset loads only on the analytics page; no runtime CDN request, npm build or hosted database is required.

In one **synthetic, temporary** Windows benchmark, 20,000 stored event rows produced seven daily buckets plus their comparison in a median **48.03 ms** over ten backend report builds. `EXPLAIN QUERY PLAN` selected the owner/time index. This measures report calculation on this machine, not browser rendering, concurrent load or a production latency guarantee.

| Check actually executed | Result |
|---|---|
| Baseline pytest before the upgrade | 42 passed; 1 Unix-only skip |
| Final default suite | 58 passed; 0 failed; 1 Unix-only skip |
| Combined suite including opt-in Edge/Playwright acceptance | **59 passed; 0 failed; 1 skipped** |
| Ruff, ty, Python compilation, `pip check` | Passed |
| Startup and routing | Local health returned HTTP 200; 22 Flask routes registered |
| Isolated browser workflow | Signed in, uploaded the sample, inspected invalid rows, edited the template, generated letters, searched the library, marked notifications read, saved preferences, hovered/clicked the chart, filtered dates and format, downloaded and inspected both reports, and deleted the test batch |
| Responsive regression | Seven workspace pages at 360, 768 and 1280 pixels; no page-level horizontal overflow. No browser console errors in the passing workflow. |
| Database and access | Verified v1-to-v2 migration, rejection of foreign schemas, repeat-safe archiving, pruning, count preservation across natural expiry, failure-path erasure, session isolation and gated JSON/export access |

## Run and limitations

From the project root on this Windows machine:

```powershell
.\.venv\Scripts\python.exe run.py
```

Open **http://127.0.0.1:5000/analytics**. Fresh Windows and Linux installation commands, optional QA tooling, HTTP contracts, environment variables and Render deployment steps are in [README.md](README.md).

No external credentials are required locally. The Linux Gunicorn startup test was **not run on Windows**. Public deployment and production load/security certification were not performed. Free hosting can erase the SQLite file on restart. Session expiry or signing-key rotation ends access to that session's history. This is a single-instance, session-isolated application, not an organizational identity provider or a permanent, multi-tenant HR audit system.
