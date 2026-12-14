import csv
import json
import os
import re
import secrets
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO, StringIO
from threading import Event
from uuid import UUID
from zipfile import ZipFile

import pytest
from openpyxl import Workbook, load_workbook
from werkzeug.exceptions import Conflict
from werkzeug.security import generate_password_hash

from onboarding import create_app, generation
from onboarding.models import FIELDS


@pytest.fixture(scope="module")
def profiles():
    pw = secrets.token_urlsafe(16)
    hashed = generate_password_hash(pw)
    return pw, {
        u: {"workspace": w, "role": r, "password_hash": hashed}
        for u, w, r in [
            ("alice", "north", "manager"),
            ("auditor", "north", "reviewer"),
            ("observer", "north", "reader"),
            ("lead", "north", "admin"),
            ("south", "south", "admin"),
            ("second", "north", "reviewer"),
        ]
    }


@pytest.fixture
def named(tmp_path, profiles):
    pw, accounts = profiles
    file = tmp_path / "accounts.json"
    file.write_text(json.dumps(accounts))
    app = create_app(
        {
            "TESTING": True,
            "SECRET_KEY": secrets.token_hex(32),
            "JOB_ROOT": tmp_path / "jobs",
            "ACCESS_PASSWORD": "",
            "HR_ACCOUNTS_FILE": str(file),
            "EMAIL_ENABLED": False,
        }
    )

    def login(user):
        c = app.test_client()
        csrf = hidden(c.get("/login"), "csrf")
        res = c.post("/login", data={"username": user, "password": pw, "csrf": csrf})
        assert res.status_code == 303, res.data
        return c

    return app, login


def hidden(response, name):
    found = re.search(rf'name="{name}" value="([^"]*)"'.encode(), response.data)
    assert found, (response.status_code, name, response.data[-300:])
    return found[1].decode()


def post(c, path, **data):
    with c.session_transaction() as s:
        token = s["csrf"]
    return c.post(path, data={"csrf": token, **data})


def upload(c, data=None, template="Hello {{name}} / {{role}}"):
    sheet = data if data is not None else c.get("/samples/spreadsheet").data
    res = post(c, "/jobs", sheet=(BytesIO(sheet), "synthetic.csv"), template=template)
    assert res.status_code == 303, res.data
    return res.location


def person(job, n):
    return "/hr/employees/" + job.rsplit("/", 1)[1] + f"/{n}"


def make_csv(rows):
    file = StringIO(newline="")
    w = csv.writer(file)
    w.writerow((*FIELDS, "Email"))
    w.writerows(rows)
    return file.getvalue().encode()


def row(
    eid,
    name="Avery Example",
    department="Design",
    role="Designer",
    joined="2026-03-16",
    email="",
):
    return (eid, name, department, role, joined, "Manager Example", email)


def publish(c, job):
    resp = post(
        c, job + "/process", revision=hidden(c.get(job), "revision"), confirmed="yes"
    )
    assert resp.status_code == 303, resp.data


def mutate(c, detail, action, **data):
    response = c.get(detail)
    return post(
        c,
        detail + "/" + action,
        confirmed="yes",
        token=hidden(response, "token"),
        **data,
    )


def test_quality_duplicate_candidates_corrections_and_exports(named):
    _, login = named
    c = login("alice")
    data = make_csv(
        [
            row("E1", "Jon Doe", email="shared@example.invalid"),
            row("E2", "John Doe", email="shared@example.invalid"),
            row("E3", "Distinct Person", "Finance", email="wrong"),
            row("E3", "=Untrusted", "Finance", role=""),
        ]
    )
    job = upload(c, data)
    a, b = person(job, 2), person(job, 3)
    quality = c.get("/hr?view=quality")
    assert (
        quality.status_code == 200
        and b"Similar name" in quality.data
        and b"Email matches" in quality.data
    )
    assert b"Invalid email" in quality.data and b"Duplicate ID" in quality.data
    detail = c.get(a)
    assert b"John Doe" in detail.data and b"Distinct Person (" not in detail.data
    sign = hidden(detail, "signature")
    assert mutate(c, a, "distinct", signature=sign).status_code == 303
    assert sign.encode() not in c.get(a).data and b"conflict.distinct" in c.get(a).data
    assert sign.encode() not in c.get(b).data
    csv_report = post(c, "/hr/validation/csv", q="Untrusted", issue="error")
    fields = list(csv.DictReader(StringIO(csv_report.data.decode("utf-8-sig"))))
    assert fields and all(
        f["Name"] == "'=Untrusted" and f["Severity"] == "error" for f in fields
    )
    book = load_workbook(
        BytesIO(post(c, "/hr/validation/xlsx", issue="warning").data), read_only=True
    )
    assert any("Invalid email" in str(r[-1]) for r in book.active.values)
    book.close()
    before = hidden(c.get(job), "revision")
    rec = person(job, 5)
    fixed = dict(zip(FIELDS, row("E4", "New Person", "Finance")[:6], strict=True))
    assert mutate(c, rec, "correct", **fixed, email="").status_code == 303
    assert b"Duplicate ID;" not in c.get(job).data
    assert (
        post(c, job + "/process", revision=before, confirmed="yes").status_code == 409
    )
    publish(c, job)
    assert b"4 letters written" in c.get(job + "/results").data
    assert (
        post(
            c,
            "/hr",
            q="New Person",
            department="Finance",
            start="2026-03-16",
            end="2026-03-16",
        ).status_code
        == 200
    )
    filtered = post(c, "/hr", q="New Person", department="Finance", sort="employee_id")
    assert b"New Person" in filtered.data and b"Jon Doe" not in filtered.data


def test_cross_batch_id_block_resolution_and_workspace_privacy(named):
    _, login = named
    c, other = login("alice"), login("south")
    orig = upload(c, make_csv([row("a01")]))
    publish(c, orig)
    second = upload(c, make_csv([row(" A01 "), row("unique", "Other Person")]))
    assert b"already have a generated ID" in c.get(second).data
    assert post(c, second + "/process", confirmed="yes").status_code == 409
    assert mutate(c, person(second, 2), "exclude").status_code == 303
    publish(c, second)
    assert (
        c.get(second + "/download/2").status_code == 404
        and c.get(second + "/download/3").status_code == 200
    )
    outsider = upload(other, make_csv([row("a01")]))
    publish(other, outsider)
    assert other.get(person(orig, 2)).status_code == 404
    assert other.get(person(orig, 2) + "/versions/1?download=1").status_code == 404
    assert (
        other.get("/hr/batches/" + orig.split("/")[-1] + "/progress").status_code == 404
    )
    assert (
        b"conflict.excluded" in c.get("/hr/audit").data
        and b"conflict.excluded" not in other.get("/hr/audit").data
    )


def test_exact_id_race_allows_only_one_publication(named):
    app, login = named
    c = login("alice")
    jobs = [
        UUID(upload(c, make_csv([row("shared-id")])).split("/")[-1]) for _ in range(2)
    ]
    with c.session_transaction() as sess:
        owner = sess["owner"]

    def run(key):
        try:
            return app.extensions["jobs"].process(key, owner)
        except Conflict:
            return False

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(run, jobs)) == [False, True]


def test_assigned_review_approval_rejection_and_version_restoration(named):
    _, login = named
    c, rev, reader, other = map(login, ("alice", "auditor", "observer", "second"))
    job = upload(c)
    publish(c, job)
    one, two = person(job, 2), person(job, 3)
    initial = c.get(job + "/download/2").data
    immutable = c.get(job + "/download/bundle").data
    assert rev.get(one).status_code == 404 and reader.get(one).status_code == 200
    assert mutate(c, one, "assign", assignee="auditor").status_code == 303
    assert (
        other.get(one).status_code == 404
        and rev.get(two + "/versions/1").status_code == 404
    )
    for path in (
        job,
        job + "/results",
        job + "/download/bundle",
        "/analytics/data",
        "/hr/audit",
        "/batches",
    ):
        assert rev.get(path).status_code == 403
    assert (
        b"Avery Example" in rev.get("/hr").data
        and b"Ren Ito" not in rev.get("/hr").data
    )
    key = UUID(job.split("/")[-1]).hex
    assert (
        post(rev, "/hr/selected", rows=[key + ":3:1"], action="zip").status_code == 404
    )
    preview = rev.get(one + "/versions/1")
    token = hidden(preview, "token")
    assert (
        post(
            reader, one + "/decision", decision="approved", confirmed="yes", token=token
        ).status_code
        == 403
    )
    assert (
        post(
            rev,
            one + "/decision",
            decision="rejected",
            reason="",
            confirmed="yes",
            token=token,
        ).status_code
        == 400
    )
    page = post(
        rev,
        one + "/decision",
        decision="rejected",
        reason="Check job title",
        token=token,
    )
    assert b"Confirm action" in page.data and b"Pending review" in rev.get(one).data
    assert (
        post(
            rev,
            one + "/decision",
            decision="rejected",
            reason="Check job title",
            confirmed="yes",
            token=token,
        ).status_code
        == 303
    )
    assert (
        post(
            rev, one + "/decision", decision="approved", confirmed="yes", token=token
        ).status_code
        == 409
    )
    fixed = dict(
        zip(FIELDS, row("0007", "Avery Example", role="Lead Designer")[:6], strict=True)
    )
    assert (
        mutate(c, one, "correct", **fixed, email="avery@example.invalid").status_code
        == 303
    )
    v2 = rev.get(one + "/versions/2")
    assert b"Lead Designer" in v2.data and b"Check job title" in rev.get(one).data
    assert (
        b"2 of 3" in rev.get(one).data
        and rev.get(one + "/versions/1?download=1").data == initial
    )
    assert (
        post(
            rev,
            one + "/decision",
            decision="approved",
            confirmed="yes",
            token=hidden(v2, "token"),
        ).status_code
        == 303
    )
    assert b"3 of 3" in rev.get(one).data and b"Completed" in rev.get(one).data
    assert b"Lead Designer" in post(c, "/hr", q="Lead Designer", state="Completed").data
    assert (
        b"review.approved"
        in post(c, "/hr/audit", actor="auditor", action="review.").data
    )
    assert (
        post(
            c,
            one + "/restore",
            version=1,
            token=hidden(c.get(one + "/versions/1"), "token"),
            confirmed="yes",
        ).status_code
        == 303
    )
    assert (
        c.get(one + "/versions/3?download=1").data == initial
        and b"Pending review" in c.get(one).data
    )
    assert c.get(job + "/download/bundle").data == immutable
    z = post(c, "/hr/selected", rows=[key + ":2:3", key + ":3:1"], action="zip")
    with ZipFile(BytesIO(z.data)) as archive:
        assert len(archive.namelist()) == 2 and all(
            n.startswith("batch_" + key + "/employees/") for n in archive.namelist()
        )
        assert initial in [archive.read(n) for n in archive.namelist()]
    z.close()
    assert post(c, "/hr/selected", rows=[key + ":2:1"], action="zip").status_code == 409
    assert (
        post(
            c, "/hr/selected", rows=[key + ":2:3", key + ":02:3"], action="zip"
        ).status_code
        == 400
    )
    assert post(reader, "/jobs", template="anything").status_code == 403


def test_templates_assignments_preview_archive_and_frozen_email(named):
    _app, login = named
    c, reader, other = map(login, ("alice", "observer", "south"))
    endpoint = "/hr/templates/edit"
    params = {
        "name": "Design welcome",
        "department": "Design",
        "role": "",
        "body": "Design team: {{name}}",
        "expected": 0,
    }
    assert (
        post(c, endpoint, **params, action="preview").data.count(
            b"Design team: Avery Example"
        )
        == 1
    )
    for bad in ("Hello {{wrong}}", "No token here"):
        assert (
            post(
                c, endpoint, **{**params, "body": bad}, action="save", confirmed="yes"
            ).status_code
            == 400
        )
    saved = post(c, endpoint, **params, action="save", confirmed="yes")
    tid = saved.location
    assert saved.status_code == 303 and other.get(tid).status_code == 404
    assert (
        post(reader, tid, **params, action="archive", confirmed="yes").status_code
        == 403
    )
    job = upload(c)
    apply = "/hr/batches/" + job.split("/")[-1] + "/template"
    assert (
        post(
            c, apply, revision=hidden(c.get(job), "revision"), choice="assignments"
        ).status_code
        == 303
    )
    assert b"Design team: Avery Example" in c.get(job).data
    assert (
        post(
            c,
            tid,
            **{**params, "expected": 1, "body": "Updated {{name}}"},
            action="save",
            confirmed="yes",
        ).status_code
        == 303
    )
    assert (
        post(c, tid, action="archive", expected=1, confirmed="yes").status_code == 409
    )
    assert (
        post(c, tid, action="archive", expected=2, confirmed="yes").status_code == 303
    )
    publish(c, job)
    assert c.get(job + "/download/2").data == b"Design team: Avery Example"
    assert c.get(job + "/download/3").data == b"Hello Ren Ito / People Coordinator"
    assert b"Design welcome v1" in c.get(person(job, 2) + "/versions/1").data
    assert (
        post(
            c, tid, action="restore", restore=1, expected=3, confirmed="yes"
        ).status_code
        == 303
    )
    assert (
        b"Version 4" in c.get(tid).data
        and b"template.restore" in c.get("/hr/audit").data
    )
    later = upload(c, make_csv([row("XYZ", "Second Employee", "Finance")]))
    assert (
        post(
            c,
            "/hr/batches/" + later.split("/")[-1] + "/template",
            revision=hidden(c.get(later), "revision"),
            choice=tid.split("/")[-1],
        ).status_code
        == 303
    )
    publish(c, later)
    assert c.get(later + "/download/2").data == b"Design team: Second Employee"


def test_partial_bulk_recovery_preserves_originals_and_reports(named, monkeypatch):
    app, login = named
    c = login("alice")
    job = upload(c)
    key = UUID(job.split("/")[-1]).hex
    original = generation.write_document

    def fail_one(output, number, employee, letter):
        if number == 2:
            raise OSError("controlled document failure")
        return original(output, number, employee, letter)

    with monkeypatch.context() as m:
        m.setattr(generation, "write_document", fail_one)
        publish(c, job)
    existing = c.get(job + "/download/3").data
    progress = c.get(f"/hr/batches/{UUID(key)}/progress").json
    assert (progress["written"], progress["failed"], progress["state"]) == (
        1,
        1,
        "partial",
    )
    assert b"Failed" in c.get(person(job, 2)).data
    form = {"action": "retry", "rows": [key + ":2:0"], "confirmed": "yes"}
    assert post(c, "/hr/selected", **form).status_code == 303
    assert post(c, "/hr/selected", **form).status_code == 409
    assert (
        c.get(person(job, 2) + "/versions/1?download=1").data
        == b"Hello Avery Example / Product Designer"
    )
    assert c.get(job + "/download/3").data == existing
    assert b"document.recovered" in c.get(person(job, 2)).data
    dept = post(c, "/hr", view="departments", department="Design")
    assert b"100.0%" in dept.data and b"2026-03" in dept.data
    progress = c.get(f"/hr/batches/{UUID(key)}/progress").json
    assert progress["written"] == 1  # original generation report stays immutable
    assert b"Review document" in c.get("/hr?view=reminders").data
    assert b"employee(s) with outstanding actions" in c.get("/activity").data
    post(c, "/hr/reminders", visibility="hide")
    assert b"employee(s) with outstanding actions" not in c.get("/activity").data
    assert b"Show my reminders" in c.get("/hr?view=reminders").data
    assert b"Review document" not in c.get("/hr?view=reminders").data
    # A missing original must not fall through to another employee's letter.
    (doc,) = (
        app.extensions["jobs"].root / ("job_" + key) / "published" / "employees"
    ).glob("r3_*/*.txt")
    doc.unlink()
    assert post(c, "/hr/selected", action="zip", rows=[key + ":3:1"]).status_code == 409


def test_live_progress_and_interrupted_recovery(named, monkeypatch):
    app, login = named
    c = login("alice")
    job = upload(c)
    key = UUID(job.split("/")[-1])
    with c.session_transaction() as s:
        owner = s["owner"]
    started, release = Event(), Event()
    original = generation.write_document

    def paused(output, n, employee, letter):
        if n == 3:
            started.set()
            assert release.wait(5)
        return original(output, n, employee, letter)

    with monkeypatch.context() as m, ThreadPoolExecutor(max_workers=1) as pool:
        m.setattr(generation, "write_document", paused)
        task = pool.submit(app.extensions["jobs"].process, key, owner)
        try:
            assert started.wait(5)
            assert c.get(f"/hr/batches/{key}/progress").json == {
                "state": "processing",
                "total": 2,
                "written": 1,
                "failed": 0,
            }
        finally:
            release.set()
        assert task.result(5)
    nextjob = upload(c, make_csv([row("interrupted")]))
    nextkey = UUID(nextjob.split("/")[-1])
    with app.extensions["jobs"].locked(nextkey, owner) as folder:
        (folder / "generation.claim").touch()
    assert c.get(f"/hr/batches/{nextkey}/progress").json["state"] == "interrupted"
    assert (
        post(
            c,
            "/hr/selected",
            action="retry",
            rows=[nextkey.hex + ":2:0"],
            confirmed="yes",
        ).status_code
        == 303
    )
    assert c.get(person(nextjob, 2) + "/versions/1?download=1").status_code == 200


def test_admin_roles_and_anonymous_approval_boundary(named, tmp_path):
    _, login = named
    manager, admin, reader = map(login, ("alice", "lead", "observer"))
    assert manager.get("/hr/permissions").status_code == 403
    assert admin.get("/hr/permissions").status_code == 200
    assert (
        post(
            admin,
            "/hr/permissions",
            username="south",
            role="manager",
            expected=0,
            confirmed="yes",
        ).status_code
        == 404
    )
    assert (
        post(
            admin,
            "/hr/permissions",
            username="observer",
            role="admin",
            expected=0,
            confirmed="yes",
        ).status_code
        == 400
    )
    assert reader.get("/jobs/new").status_code == 403
    assert (
        post(
            admin,
            "/hr/permissions",
            username="observer",
            role="manager",
            expected=0,
            confirmed="yes",
        ).status_code
        == 303
    )
    assert reader.get("/jobs/new").status_code == 200
    assert b"access.role" in admin.get("/hr/audit").data
    assert (
        post(
            admin,
            "/hr/permissions",
            username="observer",
            role="reader",
            expected=0,
            confirmed="yes",
        ).status_code
        == 409
    )
    anon = create_app(
        {
            "TESTING": True,
            "JOB_ROOT": tmp_path / "anonymous",
            "ACCESS_PASSWORD": "",
            "HR_ACCOUNTS_FILE": "",
        }
    ).test_client()
    anon.get("/")
    job = upload(anon)
    publish(anon, job)
    assert (
        post(
            anon, person(job, 2) + "/decision", decision="approved", confirmed="yes"
        ).status_code
        == 403
    )


def test_excel_type_warnings_and_report_date_validation(named):
    _, login = named
    c = login("alice")
    book = Workbook()
    book.active.append(FIELDS)
    book.active.append(["E", 42, "D", "R", "2000-01-01", "M"])
    data = BytesIO()
    book.save(data)
    data.seek(0)
    posted = post(c, "/jobs", sheet=(data, "typed.xlsx"))
    assert posted.status_code == 303
    detail = c.get(person(posted.location, 2))
    assert b"Non-text spreadsheet cell" in detail.data
    assert c.get("/hr?start=not-a-date").status_code == 400
    assert c.get("/hr?start=2027-01-01&end=2020-01-01").status_code == 400


def test_original_batch_email_uses_frozen_department_letter(tmp_path):
    app = create_app(
        {
            "TESTING": True,
            "ACCESS_PASSWORD": "",
            "HR_ACCOUNTS_FILE": "",
            "JOB_ROOT": tmp_path,
            "EMAIL_ENABLED": True,
            "EMAIL_DRY_RUN": True,
            "EMAIL_ALLOWED_DOMAINS": "example.invalid",
            "SENDER_EMAIL": "people@example.invalid",
        }
    )
    c = app.test_client()
    c.get("/")
    post(
        c,
        "/hr/templates/edit",
        name="Studio",
        department="Design",
        role="",
        body="Studio: {{name}}",
        expected=0,
        action="save",
        confirmed="yes",
    )
    job = upload(c)
    post(
        c,
        "/hr/batches/" + job.split("/")[-1] + "/template",
        revision=hidden(c.get(job), "revision"),
        choice="assignments",
    )
    assert (
        post(
            c,
            job + "/process",
            revision=hidden(c.get(job), "revision"),
            confirmed="yes",
            send_mail="yes",
        ).status_code
        == 303
    )
    app.extensions["delivery"].pool.submit(lambda: None).result(timeout=10)
    assert (
        b"2 simulated" in c.get(job + "/results").data
        and b"simulated" in c.get(person(job, 2)).data
    )
    assert c.get(job + "/download/2").data == b"Studio: Avery Example"
    assert b"email.attempt" in c.get("/hr/audit").data


def test_dept_export_and_completion_do_not_move_on_assignment(named):
    _, login = named
    c = login("alice")
    job = upload(c)
    publish(c, job)
    one = person(job, 2)
    assert (
        mutate(c, one, "decision", decision="approved", reason="Checked").status_code
        == 303
    )
    assert mutate(c, one, "assign", assignee="auditor").status_code == 303
    csv_report = post(c, "/hr/departments/csv", department="Design")
    (record,) = csv.DictReader(StringIO(csv_report.data.decode("utf-8-sig")))
    assert (record["Employees"], record["Completed"], record["Write success (%)"]) == (
        "1",
        "1",
        "100.0",
    )
    book = load_workbook(
        BytesIO(post(c, "/hr/departments/xlsx", department="Design").data),
        read_only=True,
    )
    assert book.sheetnames == ["Departments", "Joining months", "Completion months"]
    assert list(book["Joining months"].values) == [
        ("Month", "Employees"),
        ("2026-03", 1),
    ]
    assert list(book["Completion months"].values)[1][1] == 1
    book.close()


def test_retry_failure_is_logged_and_other_selected_rows_can_succeed(
    named, monkeypatch
):
    from onboarding import hr_store

    app, login = named
    c = login("alice")
    job = upload(c)
    key = UUID(job.split("/")[-1]).hex

    def failed(*args):
        raise OSError("test transient write failure")

    with monkeypatch.context() as m:
        m.setattr(generation, "write_document", failed)
        publish(c, job)
    original = hr_store.append_version

    def partial(db, n, *args):
        if n == 2:
            raise OSError("test targeted retry failure")
        original(db, n, *args)

    with monkeypatch.context() as m:
        m.setattr(hr_store, "append_version", partial)
        assert (
            post(
                c,
                "/hr/selected",
                action="retry",
                rows=[key + ":2:0", key + ":3:0"],
                confirmed="yes",
            ).status_code
            == 303
        )
    assert b"Revision write failed" in c.get(person(job, 2)).data
    assert c.get(person(job, 3) + "/versions/1?download=1").status_code == 200
    assert (
        post(
            c, "/hr/selected", action="retry", rows=key + ":2:0", confirmed="yes"
        ).status_code
        == 303
    )
    assert (
        post(
            c, "/hr/selected", action="retry", rows=key + ":2:0", confirmed="yes"
        ).status_code
        == 409
    )
    with hr_store.sidecar(app.extensions["jobs"].root / ("job_" + key)) as db:
        assert db.execute("SELECT COUNT(*) FROM versions").fetchone()[0] == 2


def test_hr_schema_is_additive_and_rejects_an_unrelated_store(tmp_path):
    import sqlite3
    from contextlib import closing

    from onboarding.hr_store import sidecar

    with sidecar(tmp_path) as db:
        assert db is None
    with closing(sqlite3.connect(tmp_path / "hr.sqlite3")) as db, db:
        db.execute("CREATE TABLE unrelated(note TEXT)")
        db.execute("INSERT INTO unrelated VALUES('retain me')")
        db.execute("PRAGMA user_version=1")
    with pytest.raises(RuntimeError, match="unrelated"), sidecar(tmp_path, write=True):
        pytest.fail("unrelated database adopted")
    with closing(sqlite3.connect(tmp_path / "hr.sqlite3")) as db:
        assert db.execute("SELECT note FROM unrelated").fetchone()[0] == "retain me"


def test_swapped_manifest_cannot_serve_another_employees_letter(named):
    app, login = named
    c = login("alice")
    job = upload(c)
    publish(c, job)
    key = UUID(job.split("/")[-1]).hex
    path = app.extensions["jobs"].root / ("job_" + key) / "published" / "manifest.json"
    manifest = json.loads(path.read_text(encoding="utf-8"))
    manifest["documents"][0]["path"] = manifest["documents"][1]["path"]
    path.write_text(json.dumps(manifest), encoding="utf-8")
    for location in (job + "/download/2", person(job, 2) + "/versions/1?download=1"):
        result = c.get(location)
        assert result.status_code == 409 and b"Hello Ren Ito" not in result.data
    assert post(c, "/hr/selected", action="zip", rows=key + ":2:1").status_code == 409
    assert (
        post(
            c,
            person(job, 2) + "/decision",
            decision="approved",
            confirmed="yes",
            token=hidden(c.get(person(job, 2)), "token"),
        ).status_code
        == 409
    )


def test_audit_search_is_scoped_paginated_and_expires(named):
    from onboarding import hr_store

    app, login = named
    c, other = login("alice"), login("south")
    job = upload(c)
    folder = app.extensions["jobs"].root / ("job_" + UUID(job.rsplit("/", 1)[1]).hex)
    with hr_store.sidecar(folder, write=True) as db:
        for i in range(52):
            hr_store.log(db, "alice", "test.operation", 2, after=f"Check {i}")
    query = {"actor": "alice", "action": "test.operation", "q": "Check"}
    first = post(c, "/hr/audit", **query)
    assert b"Page 1 of 2" in first.data and b"Check 51" in first.data
    second = post(c, "/hr/audit", page=2, **query)
    assert b"Page 2 of 2" in second.data and b"Check 51" not in second.data
    assert (
        b"No matching events"
        in post(c, "/hr/audit", start="1973-01-01", end="1973-01-02", **query).data
    )
    assert b"No matching events" in post(other, "/hr/audit", **query).data
    os.utime(folder / "owner", (1, 1))
    assert b"No matching events" in post(c, "/hr/audit", **query).data


def test_account_provisioning_never_writes_plaintext(tmp_path, monkeypatch):
    import sys

    from werkzeug.security import check_password_hash

    from onboarding import hr_accounts_cli

    secret = secrets.token_urlsafe(20)
    file = tmp_path / "private" / "hr-accounts.json"
    monkeypatch.setattr(hr_accounts_cli.getpass, "getpass", lambda prompt: secret)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "hr_accounts_cli",
            "--file",
            str(file),
            "--user",
            "lead",
            "--workspace",
            "north",
            "--role",
            "admin",
        ],
    )
    hr_accounts_cli.main()
    before = file.read_bytes()
    assert secret.encode() not in before and check_password_hash(
        json.loads(before)["lead"]["password_hash"], secret
    )
    with pytest.raises(SystemExit):
        hr_accounts_cli.main()
    assert (
        file.read_bytes() == before and not file.with_name(file.name + ".new").exists()
    )


def test_invalid_cell_content_is_reportable_as_excel(named):
    _, login = named
    c = login("alice")
    upload(c, make_csv([row("E1", "Example\x01Name")]))
    response = post(c, "/hr/validation/xlsx")
    assert response.status_code == 200
    book = load_workbook(BytesIO(response.data), read_only=True)
    findings = list(book["Validation issues"].values)
    assert any(
        line[3] == "Example\ufffdName" and line[6] == "name" for line in findings[1:]
    )
    book.close()


def test_pre_upgrade_batch_opens_without_rewriting_original_documents(named):
    app,login=named
    c=login("alice")
    job=upload(c)
    publish(c,job)
    directory=app.extensions["jobs"].root/("job_"+UUID(job.rsplit("/",1)[1]).hex)
    (directory/"hr.sqlite3").unlink()
    path=directory/"published"/"manifest.json"
    manifest=json.loads(path.read_text(encoding="utf-8"))
    manifest.pop("actor")
    for doc in manifest["documents"]:
        doc.pop("template_ref")
    path.write_text(json.dumps(manifest),encoding="utf-8")
    original=path.read_bytes()
    detail=person(job,2)
    preview=c.get(detail+"/versions/1")
    assert preview.status_code==200 and b"Avery Example" in preview.data
    assert not (directory/"hr.sqlite3").exists()
    assert post(c,detail+"/decision",token=hidden(preview,"token"),decision="approved",confirmed="yes").status_code==303
    assert (directory/"hr.sqlite3").exists() and original==path.read_bytes()
