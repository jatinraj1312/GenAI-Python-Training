import json
import os
import re
import secrets
from concurrent.futures import ThreadPoolExecutor
from html import unescape
from io import BytesIO
from uuid import UUID
from zipfile import ZipFile

import pytest
from openpyxl import Workbook

from onboarding import create_app
from onboarding.models import FIELDS
from onboarding.reports import REPORTS


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setenv("APP_ENV", "development")
    return create_app({"TESTING": True, "JOB_ROOT": tmp_path, "ACCESS_PASSWORD": ""})


def csrf(client, page="/"):
    response = client.get(page)
    return re.search(rb'name="csrf" value="([^"]+)"', response.data)[1].decode()


def upload(client, token, data, name="roster.csv", **form):
    return client.post("/jobs", data={"csrf": token, "sheet": (BytesIO(data), name), **form})


def test_complete_workflow_and_download_isolation(app):
    client = app.test_client()
    token = csrf(client)
    csv = client.get("/samples/spreadsheet").data
    template = b"{{employee_id}}: Welcome {{name}}, your start date is {{joining_date}}."
    response = upload(client, token, csv, template_file=(BytesIO(template), "welcome.txt"))
    assert response.status_code == 303
    job = response.location
    review = client.get(job)
    assert b"0007: Welcome Avery Example" in review.data and b"Duplicate ID" in review.data
    invalid = client.get(job + "?filter=invalid")
    assert b"<td>Avery Example</td>" not in invalid.data and b"<td>Quinn Example</td>" in invalid.data
    assert client.get(job + "/download/bundle").status_code == 404
    confirm = client.post(job + "/process", data={"csrf": token})
    assert b"2 eligible employees?" in confirm.data
    result = client.post(job + "/process", data={"csrf": token, "confirmed": "yes"}, follow_redirects=True)
    assert result.status_code == 200 and b"Download ZIP" in result.data
    bundle = client.get(job + "/download/bundle")
    assert bundle.status_code == 200 and "attachment" in bundle.headers["Content-Disposition"]
    with ZipFile(BytesIO(bundle.data)) as archive:
        files = set(archive.namelist())
        assert files == {"employees/r2_0007_Avery_Example/onboarding_0007.txt",
                         "employees/r3_0012_Ren_Ito/onboarding_0012.txt", *("reports/" + r for r in REPORTS)}
        for row, name, expected in [(2, "0007", "0007: Welcome Avery Example, your start date is 2026-03-16."),
                                    (3, "0012", "0012: Welcome Ren Ito, your start date is 2026-03-17.")]:
            content = archive.read(next(f for f in files if f.endswith(f"onboarding_{name}.txt")))
            assert content.decode() == expected
            assert client.get(f"{job}/download/{row}").data == content
        summary = json.loads(archive.read("reports/processing_summary.json"))
        assert (summary["total_records"], summary["processed_employees"], summary["invalid_records"],
                summary["blank_rows_skipped"], summary["failed_operations"]) == (6, 2, 4, 1, 0)
        for report in REPORTS:
            assert client.get(job + "/download/" + report).data == archive.read("reports/" + report)
        assert all(p not in archive.read("reports/processing.log") for p in (b"Avery", b"roster.csv", b"Manager"))
    assert client.post(job + "/process", data={"csrf": token, "confirmed": "yes"}).status_code == 303
    assert client.get(job + "/download/bundle").data == bundle.data
    other = app.test_client()
    other_token = csrf(other)
    for suffix in ("", "/results", "/download/2", "/download/processing.log", "/download/bundle"):
        assert other.get(job + suffix).status_code == 404
    for action in ("/discard", "/process"):
        assert other.post(job + action, data={"csrf": other_token, "confirmed": "yes"}).status_code == 404
    assert client.get(job + "/download/4").status_code == 404
    bundle.close()
    assert client.post(job + "/discard", data={"csrf": token, "confirmed": "yes"}).status_code == 303
    assert client.get(job + "/download/bundle").status_code == 404


def test_excel_to_personalized_utf8_file(app):
    client = app.test_client()
    token = csrf(client)
    book = Workbook()
    book.active.append(FIELDS)
    book.active.append(["0002", "\u674e \u660e", "IT", "Analyst", "1/2/1980", "Chen"])
    stream = BytesIO()
    book.save(stream)
    resp = upload(client, token, stream.getvalue(), "people.XLSX", template="Hi {{name}} / {{joining_date}}")
    job = resp.location
    assert client.post(job + "/process", data={"csrf": token, "confirmed": "yes"}).status_code == 303
    assert client.get(job + "/download/2").data.decode() == "Hi \u674e \u660e / 1980-02-01"


@pytest.mark.parametrize(("filename","content","template","expected"), [
    ("ok.csv", b"", "Hello", "empty"), ("bad.xlsx", b"not a workbook", "Hi", "workbook"),
    ("ok.csv", b"role,name", "Hi", "Missing required columns"),
    ("ok.csv", b"unused", "", "Enter a template"), ("ok.csv", b"unused", "{{unknown}}", "placeholder"),
    ("bad.exe", b"unused", "Hi", "supported spreadsheet"),
])
def test_upload_feedback_without_job(app, filename, content, template, expected):
    client = app.test_client()
    response = upload(client, csrf(client), content, filename, template=template)
    assert response.status_code == 422 and expected.encode() in response.data
    assert not list(app.extensions["jobs"].root.glob("job_*"))


def test_no_eligible_rows_cannot_generate(app):
    client = app.test_client()
    token = csrf(client)
    job = upload(client, token, (",".join(FIELDS) + "\n\n").encode()).location
    assert b"No eligible employee" in client.get(job).data
    assert client.post(job + "/process", data={"csrf":token, "confirmed":"yes"}).status_code == 409
    assert client.get(job + "/download/bundle").status_code == 404


def test_missing_files_limits_and_csrf(app):
    client = app.test_client()
    token = csrf(client)
    assert client.post("/jobs", data={"csrf":token}).status_code == 422
    assert client.post("/jobs", data={"csrf":"wrong"}).status_code == 400
    response = upload(client, token, b"x" * (app.config["UPLOAD_BYTES"] + 1))
    assert response.status_code == 422 and b"size limit" in response.data
    assert upload(client, token, b"x" * app.config["MAX_CONTENT_LENGTH"]).status_code == 413
    for name, content in [("template.html", b"hello"), ("template.txt", b"\xff")]:
        assert upload(client, token, b"id", template_file=(BytesIO(content),name)).status_code == 422


def test_production_gate_and_secrets(tmp_path, monkeypatch):
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.delenv("SECRET_KEY", raising=False)
    with pytest.raises(ValueError, match="SECRET_KEY"):
        create_app()
    monkeypatch.setenv("SECRET_KEY", secrets.token_hex(32))
    password = secrets.token_urlsafe(24)
    app = create_app({"JOB_ROOT":tmp_path, "ACCESS_PASSWORD":password})
    client = app.test_client()
    assert client.get("/healthz").json == {"status":"ok"}
    assert client.get("/").location.endswith("/login")
    page = client.get("/login")
    assert "Secure" in page.headers["Set-Cookie"] and "HttpOnly" in page.headers["Set-Cookie"]
    assert "no-store" in page.headers["Cache-Control"]
    token = csrf(client, "/login")
    assert client.post("/login", data={"csrf":token, "password":"incorrect"}).status_code == 403
    assert client.post("/login", data={"csrf":token, "password":password}).status_code == 303
    assert b"Prepare a new batch" in client.get("/").data
    assert client.post("/logout", data={"csrf":csrf(client)}).status_code == 303
    assert client.get("/samples/spreadsheet").location.endswith("/login")


def test_configured_batch_limit_is_processable(app):
    client = app.test_client()
    token = csrf(client)
    size = app.config["MAX_ROWS"]
    data = (",".join(FIELDS) + "\n" + "\n".join(f"{n},Example,D,R,2001-02-03,M" for n in range(size))).encode()
    job = upload(client, token, data).location
    assert client.post(job + "/process", data={"csrf":token, "confirmed":"yes"}).status_code == 303
    assert b"Page 1 of 10" in client.get(job + "/results").data
    assert b"/download/501\"" in client.get(job + "/results?page=10").data
    with ZipFile(BytesIO(client.get(job + "/download/bundle").data)) as archive:
        assert len(archive.namelist()) == size + len(REPORTS)
        assert json.loads(archive.read("reports/processing_summary.json"))["generated_documents"] == size


def test_owned_library_pagination_search_and_expiry(app):
    client, other = app.test_client(), app.test_client()
    token = csrf(client)
    sample = client.get("/samples/spreadsheet").data
    jobs = [upload(client, token, sample, f"Spring-{i:02}.csv").location for i in range(12)]
    response = client.post("/batches", data={"csrf": token, "order":"name", "q":"SPRING", "page":"2"})
    assert b"Page 2 of 2" in response.data
    assert b"Spring-10.csv" in response.data and b"Spring-00.csv" not in response.data
    found = client.post("/batches", data={"csrf":token, "q":jobs[0].split("/")[-1][:8]})
    assert b"Spring-00.csv" in found.data and b"Spring-01.csv" not in found.data
    assert b"Spring-00.csv" in client.get("/batches?state=corrections&order=name").data
    assert b"No matching batches" in client.get("/batches?state=published").data
    for path in ("/", "/activity", "/batches"):
        assert b"Spring-" not in other.get(path).data
    assert b"No matching batches" in other.post("/batches", data={"csrf":csrf(other), "q":"Spring"}).data
    assert client.post("/batches", data={"q":"Spring"}).status_code == 400
    assert client.post("/batches", data={"q":"x"*161, "csrf":token}).status_code == 400
    assert client.get("/batches?state=unsupported").status_code == 400
    folder = app.extensions["jobs"].root / ("job_" + jobs[0].split("/")[-1].replace("-", ""))
    os.utime(folder/"owner", (1, 1))
    assert b"Spring-00.csv" not in client.get("/batches?order=name").data


def test_dashboard_chart_and_inbox_follow_publication(app):
    client = app.test_client()
    token = csrf(client)
    sample = client.get("/samples/spreadsheet").data
    job = upload(client, token, sample, "Demo-March.csv").location
    assert b"<b>6</b><small>records" in client.get("/?scope=review").data
    assert b"<b>0</b><small>records" in client.get("/?scope=published").data
    assert b"Unread (1)" in client.get("/activity").data
    assert client.post("/activity/read", data={"csrf":token}).status_code == 303
    assert b"No unread updates" in client.get("/activity?view=unread").data
    client.post(job + "/process", data={"csrf":token, "confirmed":"yes"})
    inbox = client.get("/activity?view=unread")
    assert b"Unread (1)" in inbox.data and b"2 letters generated" in inbox.data
    assert b"<b>6</b><small>records" in client.get("/?scope=published").data
    assert b"<b>0</b><small>records" in client.get("/?scope=review").data
    client.post(job + "/discard", data={"csrf":token, "confirmed":"yes"})
    assert b"No activity yet" in client.get("/activity").data


def test_preferences_and_gate_cover_new_pages(app):
    client = app.test_client()
    token = csrf(client)
    prefs = {"density":"compact", "inbox_view":"unread"}
    assert client.post("/settings", data=prefs).status_code == 400
    assert client.post("/settings", data={**prefs, "csrf":token, "density":"bad"}).status_code == 400
    assert client.post("/settings", data={**prefs, "csrf":token}).status_code == 303
    assert b'class="workspace dense"' in client.get("/activity").data
    assert b"No unread updates" in client.get("/activity").data
    assert b"No activity yet" in app.test_client().get("/activity").data
    app.config["ACCESS_PASSWORD"] = secrets.token_urlsafe(24)
    for path in ("/batches", "/activity", "/jobs/new", "/settings", "/resources"):
        assert client.get(path).location == "/login"


def test_stale_review_cannot_overwrite_or_generate_unseen_letter(app):
    client = app.test_client()
    token = csrf(client)
    sample = client.get("/samples/spreadsheet").data
    job = upload(client, token, sample, template="Original {{name}}").location
    first = re.search(rb'name="revision" value="([^"]+)"', client.get(job).data)[1].decode()
    confirmation = client.post(job + "/process", data={"csrf":token, "revision":first})
    assert f'name="revision" value="{first}"'.encode() in confirmation.data
    changed = client.post(job + "/template?filter=invalid&page=1",
                          data={"csrf":token, "revision":first, "template":"Latest {{name}}"})
    assert changed.status_code == 303 and "filter=invalid" in changed.location
    conflict = client.post(job + "/template", data={"csrf":token, "revision":first, "template":"Preserve my draft"})
    assert conflict.status_code == 409 and b"Preserve my draft" in conflict.data and b"Latest Avery Example" in conflict.data
    stale = client.post(job + "/process", data={"csrf":token, "confirmed":"yes", "revision":first})
    assert stale.status_code == 409 and b"Open latest batch" in stale.data
    assert client.get(job + "/download/bundle").status_code == 404
    current = re.search(rb'name="revision" value="([^"]+)"', client.get(job).data)[1].decode()
    assert current != first
    assert client.post(job + "/process", data={"csrf":token, "confirmed":"yes", "revision":current}).status_code == 303
    assert client.get(job + "/download/2").data == b"Latest Avery Example"


def test_saved_report_view_is_validated_scoped_and_optional(app):
    client, other = app.test_client(), app.test_client()
    token = csrf(client)
    view = {"range":"7d", "grain":"day", "format":"csv", "compare":"off", "metric":"letters"}
    assert client.post("/analytics/saved-view", data={**view,"action":"save"}).status_code == 400
    response = client.post("/analytics/saved-view",data={**view,"csrf":token,"action":"save","filename":"not-to-store"})
    assert response.status_code == 303 and "metric=letters" in response.location
    with client.session_transaction() as s:
        assert s["analytics_view"] == view
    assert b"Open saved view" in client.get("/analytics").data
    assert b"Open saved view" not in other.get("/analytics").data
    assert client.get("/analytics/data").json["format"] == "all"
    assert client.post("/analytics/saved-view",data={**view,"csrf":token,"action":"save","metric":"unknown"}).status_code == 400
    assert client.post("/analytics/saved-view",data={**view,"csrf":token,"action":"clear"}).status_code == 303
    assert b"Open saved view" not in client.get("/analytics").data


def test_static_and_health_responses_do_not_replay_session_cookies(app):
    client = app.test_client()
    assert "Set-Cookie" in client.get("/").headers
    with client.get("/static/style.css") as asset:
        assert "Set-Cookie" not in asset.headers
        etag = asset.headers["ETag"]
    cached = client.get("/static/style.css", headers={"If-None-Match":etag})
    assert cached.status_code == 304 and "Set-Cookie" not in cached.headers
    assert "Set-Cookie" not in client.get("/healthz").headers
    assert "Set-Cookie" in client.get("/settings").headers


def test_busy_housekeeping_does_not_block_health_or_grant_expired_access(app):
    client = app.test_client()
    token = csrf(client)
    job = upload(client, token, client.get("/samples/spreadsheet").data).location
    store = app.extensions["jobs"]
    marker = store.root / ("job_" + UUID(job.rsplit("/", 1)[1]).hex) / "owner"
    os.utime(marker, (1, 1))
    store.next_sweep = 0

    def requests_while_busy():
        return client.get("/healthz").status_code, client.get(job).status_code

    with ThreadPoolExecutor(max_workers=1) as pool, store.housekeeping:
        assert pool.submit(requests_while_busy).result(timeout=3) == (200, 410)
    assert store.sweep(force=True) == 1


@pytest.mark.parametrize(("revoked", "expected"), [(True, 404), (False, 500)])
def test_review_distinguishes_revocation_from_missing_owned_data(app, monkeypatch, revoked, expected):
    from onboarding import routes
    client = app.test_client()
    token = csrf(client)
    job = upload(client, token, client.get("/samples/spreadsheet").data).location
    with client.session_transaction() as state:
        owner = state["owner"]
    read = routes.load_json

    def interleaved_read(path):
        if revoked:
            app.extensions["jobs"].discard(UUID(job.rsplit("/", 1)[1]), owner)
        else:
            path.unlink()
        return read(path)

    monkeypatch.setattr(routes, "load_json", interleaved_read)
    response = client.get(job)
    assert response.status_code == expected
    assert b"Avery Example" not in response.data and b"Traceback" not in response.data


def test_large_report_paging_keeps_chart_detail_and_exports_complete(app):
    client = app.test_client()
    query = "range=365d&grain=day&compare=off&metric=invalid"
    no_activity = client.get("/analytics?" + query)
    assert b"No activity to plot" in no_activity.data
    assert b"vendor/chart.umd.min.js" not in no_activity.data
    upload(client, csrf(client), client.get("/samples/spreadsheet").data)
    first = client.get("/analytics?" + query)
    assert first.data.count(b'class="interval-link"') == 24 and b"Page 1 of 16" in first.data
    payload = json.loads(re.search(rb'<script id="report-series" type="application/json">(.*?)</script>', first.data)[1])
    assert len(payload["labels"]) == 365 and sum(v or 0 for v in payload["current"]["values"]["records"]) == 6
    last = client.get("/analytics?" + query + "&bucket=364")
    assert last.data.count(b'class="interval-link"') == 5 and b"Page 16 of 16" in last.data
    assert b"Available contributing batches" in last.data
    refresh = re.search(rb'data-report-link href="([^"]+)">Refresh</a>', last.data)[1].decode()
    refreshed = client.get(unescape(refresh))
    assert b"Page 16 of 16" in refreshed.data and b"Available contributing batches" in refreshed.data
    assert len(client.get("/analytics/data?" + query).json["buckets"]) == 365
    assert len(client.get("/analytics/export/csv?" + query).data.splitlines()) == 366
