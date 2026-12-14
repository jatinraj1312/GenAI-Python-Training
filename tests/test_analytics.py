import csv
import os
import sqlite3
from contextlib import closing
from datetime import UTC, datetime, timedelta
from io import BytesIO, StringIO
from uuid import UUID, uuid4

import pytest
from openpyxl import load_workbook

from onboarding import create_app
from onboarding.analytics import Window, build_report
from onboarding.catalog import Batch
from onboarding.history import History
from onboarding.models import InputError

NOW = datetime(2026, 3, 2, 10, 30, tzinfo=UTC)


def batch(start, valid, invalid=0, finish=None, ext="csv"):
    return Batch(uuid4(), f"private-roster.{ext}", "complete" if finish else "review", valid, invalid,
                 0, valid if finish else 0, int((finish or start).timestamp()*1e9), int(start.timestamp()*1e9))


def test_events_are_counted_in_their_own_period_at_exact_boundaries(tmp_path):
    history = History(tmp_path, 30)
    history.started = (NOW-timedelta(days=20)).timestamp()
    start = NOW.replace(hour=0, minute=0)
    prior = batch(start-timedelta(days=1), 2)
    history.archive("owner", prior, NOW.timestamp())
    history.archive("owner", prior, NOW.timestamp())
    history.archive("another", batch(start, 90), NOW.timestamp())
    earlier = batch(start-timedelta(hours=2), 3, finish=start+timedelta(hours=1))
    live = [batch(start, 4, 2), earlier, batch(NOW, 40),
            batch(NOW-timedelta(days=1)+timedelta(seconds=1), 33), batch(start, 19, ext="xlsx")]
    opts = Window.parse({"format":"csv"}, NOW)
    report, details = build_report(opts, NOW, live, history, "owner", 3600, selected=1)
    assert len(report["buckets"]) == 11
    assert report["current"]["values"]["records"] == 6 and report["current"]["values"]["letters"] == 3
    assert report["previous"]["values"]["records"] == 2
    assert report["metrics"][0]["percent"] == 200 and report["metrics"][0]["trend"] == "Up"
    assert report["metrics"][1]["percent"] is None and report["metrics"][1]["trend"] == "No nonzero baseline"
    assert details == [{"key":earlier.key, "event":"Published", "period":"Current",
                        "time":"2026-03-02 01:00 UTC", "records":0, "letters":3}]
    assert report["buckets"][-1]["previous"]["end_exclusive"] == (NOW-timedelta(days=1)).isoformat()


def test_missing_history_is_not_zero_growth(tmp_path):
    history = History(tmp_path, 30)
    history.started = (NOW-timedelta(hours=1)).timestamp()
    report, _ = build_report(Window.parse({}, NOW), NOW, [], history, "owner", 3600)
    assert report["previous"]["values"] is None and report["buckets"][0]["current"]["values"] is None
    assert report["current"]["coverage"] == "partial"
    assert all(m["percent"] is None for m in report["metrics"])
    no_history, _ = build_report(Window.parse({"compare":"off"}, NOW), NOW, [batch(NOW-timedelta(minutes=2), 1)],
                                 None, "owner", 3600)
    assert no_history["current"]["values"]["records"] == 1 and no_history["previous"] is None


@pytest.mark.parametrize(("grain","start","end","edges"), [
    ("month","2024-02-28","2024-03-01",["2024-02-28","2024-03-01","2024-03-02"]),
    ("week","2024-03-03","2024-03-05",["2024-03-03","2024-03-04","2024-03-06"]),
    ("year","2024-12-31","2025-01-02",["2024-12-31","2025-01-01","2025-01-03"]),
])
def test_calendar_buckets_clip_partial_edges(grain, start, end, edges):
    window = Window.parse({"range":"custom","grain":grain,"start":start,"end":end}, NOW)
    assert [t.date().isoformat() for t in window.edges(NOW)] == edges


@pytest.mark.parametrize("args", [
    {"range":"custom","start":"2026-02-30","end":"2026-03-01"},
    {"range":"custom","start":"2026-03-02","end":"2026-01-01"},
    {"range":"custom","start":"2026-03-02","end":"2026-03-03"},
    {"range":"365d","grain":"hour"}, {"format":"unknown"}, {"compare":"yes"},
])
def test_reject_invalid_analytics_filters(args):
    with pytest.raises(InputError):
        Window.parse(args, NOW)


def test_schema_version_is_not_silently_overwritten(tmp_path):
    path = tmp_path / "analytics.sqlite3"
    with closing(sqlite3.connect(path)) as db:
        db.execute("PRAGMA user_version=9")
    with pytest.raises(RuntimeError, match="Unsupported"):
        History(tmp_path, 30)


def test_unrelated_database_is_not_adopted(tmp_path):
    with closing(sqlite3.connect(tmp_path/"analytics.sqlite3")) as db, db:
        db.execute("CREATE TABLE unrelated(note TEXT)")
        db.execute("INSERT INTO unrelated VALUES('keep')")
    with pytest.raises(RuntimeError, match="Unrecognized"):
        History(tmp_path, 30)
    with closing(sqlite3.connect(tmp_path/"analytics.sqlite3")) as db:
        assert db.execute("SELECT note FROM unrelated").fetchone()[0] == "keep"
        assert db.execute("PRAGMA user_version").fetchone()[0] == 0


def test_archive_migration_preserves_rows_and_retention_gaps(tmp_path):
    history = History(tmp_path, 7)
    real_now = datetime.now(UTC)
    history.archive("owner", batch(real_now-timedelta(days=1), 8), real_now.timestamp())
    with closing(history.connect()) as db, db:
        db.execute("DROP TABLE policy")
        db.execute("PRAGMA user_version=1")
        db.execute("UPDATE tracking SET since=?", (real_now.timestamp()-90*86400,))
    migrated = History(tmp_path, 7)
    with closing(migrated.connect()) as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == 2
        assert db.execute("SELECT SUM(eligible) FROM events").fetchone()[0] == 8
    wider = History(tmp_path, 30)
    assert wider.coverage(real_now.timestamp()) >= real_now.timestamp()-7*86400
    disabled = History(tmp_path, 0)
    assert disabled.prune_days == 30
    restarted = History(tmp_path, 30)
    assert restarted.started >= real_now.timestamp()


def test_owned_report_exports_editing_expiry_and_retention(tmp_path, monkeypatch):
    monkeypatch.setenv("APP_ENV","development")
    app = create_app({"TESTING":True, "JOB_ROOT":tmp_path, "ACCESS_PASSWORD":""})
    client, other = app.test_client(), app.test_client()
    client.get("/")
    other.get("/")
    with client.session_transaction() as s:
        token, owner = s["csrf"], s["owner"]
    with other.session_transaction() as s:
        their_token = s["csrf"]
    sample = client.get("/samples/spreadsheet").data
    job = client.post("/jobs",data={"csrf":token,"sheet":(BytesIO(sample),"confidential-filename.csv")}).location
    assert client.get(job+"?filter=mistake").status_code == 400
    assert other.post(job+"/template", data={"csrf":their_token,"template":"Wrong"}).status_code == 404
    assert client.post(job+"/template",data={"csrf":token,"template":"Welcome {{name}}."}).status_code == 303
    bad = client.post(job+"/template",data={"csrf":token,"template":"{{unknown}}"})
    assert bad.status_code == 422 and b"saved letter has not changed" in bad.data
    client.post(job+"/process",data={"csrf":token,"confirmed":"yes"})
    assert client.get(job+"/download/2").data == b"Welcome Avery Example."
    assert client.post(job+"/template",data={"csrf":token,"template":"Lost update"}).status_code == 409
    query = "?range=7d&format=csv&compare=off&grain=day"
    report = client.get("/analytics/data"+query)
    assert report.status_code == 200 and b"confidential" not in report.data and b"Avery" not in report.data
    totals = report.json["current"]["values"]
    assert (totals["records"], totals["invalid"], totals["letters"], totals["batches"]) == (6,4,2,1)
    assert client.get("/analytics/data?format=xlsx").json["current"]["values"]["records"] == 0
    assert other.get("/analytics/data"+query).json["current"]["values"]["letters"] == 0
    csv_report = client.get("/analytics/export/csv"+query)
    rows = list(csv.DictReader(StringIO(csv_report.data.decode("utf-8-sig"))))
    assert len(rows) == 7 and sum(int(r["records"] or 0) for r in rows) == 6
    workbook = load_workbook(BytesIO(client.get("/analytics/export/xlsx"+query).data),read_only=True)
    assert workbook.sheetnames == ["Summary","Intervals"]
    assert list(workbook["Summary"].values)[1][:3] == ("Records received",6,None)
    assert list(workbook["Intervals"].values)[-1][8:13] == (6,2,4,1,2)
    workbook.close()
    assert client.get("/analytics/data?bucket=999").status_code == 400
    assert client.get("/analytics/data?range=bad").is_json
    assert b"Reset analytics filters" in client.get("/analytics?range=bad").data
    assert report.cache_control.no_store
    chart = client.get("/static/vendor/chart.umd.min.js")
    assert chart.cache_control.private and chart.cache_control.no_cache
    assert client.get("/static/vendor/chart.umd.min.js",headers={"If-None-Match":chart.headers["ETag"]}).status_code == 304
    chart.close()
    assert client.get("/analytics/export/pdf").status_code == 404
    key = UUID(job.rsplit("/",1)[1])
    marker = tmp_path/f"job_{key.hex}"/"owner"
    stamp = datetime.now(UTC).timestamp()-4000
    os.utime(marker,(stamp,stamp))
    store = app.extensions["jobs"]
    assert store.sweep(force=True) == 1
    assert not marker.parent.exists()
    assert client.get("/analytics/data"+query).json["current"]["values"] == totals
    assert other.get("/analytics/data"+query).json["current"]["values"]["letters"] == 0
    with closing(store.history.connect()) as db:
        dump = "\n".join(db.iterdump())
        assert all(value not in dump for value in (owner,key.hex,"confidential-filename","Avery","Welcome"))
        assert db.execute("SELECT COUNT(*) FROM events").fetchone()[0] == 2
    store.history.prune(stamp+32*86400)
    with closing(store.history.connect()) as db:
        assert db.execute("SELECT COUNT(*) FROM events").fetchone()[0] == 0
    app.config["ACCESS_PASSWORD"] = "test-only-access"
    assert client.get("/analytics/data").status_code == 401
    assert client.get("/analytics/export/xlsx").location == "/login"


def test_archive_failure_still_erases_expired_data_and_marks_coverage(tmp_path, monkeypatch):
    from onboarding.jobs import Jobs
    from onboarding.models import Validation
    store = Jobs(tmp_path, 10, 2, 7)
    key = store.create("owner", "synthetic.csv", Validation([], 0, []), "Hello")
    marker = tmp_path / f"job_{key.hex}" / "owner"
    os.utime(marker,(1,1))

    def unavailable(*args):
        raise sqlite3.OperationalError("test storage fault")

    monkeypatch.setattr(store.history,"archive",unavailable)
    assert store.sweep(force=True) == 1
    assert not marker.parent.exists() and store.history.gap.is_file()
