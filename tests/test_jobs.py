import os
import time
from concurrent.futures import ThreadPoolExecutor
from zipfile import ZipFile

import pytest
from werkzeug.exceptions import Conflict, Gone, NotFound

from onboarding import generation
from onboarding.jobs import Jobs
from onboarding.models import FIELDS
from onboarding.reader import read_sheet
from onboarding.reports import load_json
from onboarding.validation import validate


def create(tmp_path):
    store = Jobs(tmp_path, 60, 10)
    data = (",".join(FIELDS) + "\n../CON,A/B,D,R,1/2/2000,M\n..\\CON,A:B,D,R,1/2/2000,M").encode()
    validation = validate(*read_sheet("input.csv", data, 10, {"csv"}))
    key = store.create("owner", "input.csv", validation, "Hello {{name}}")
    return store, key, store.owned(key, "owner") / "published"


def test_atomic_concurrent_generation_and_safe_archive(tmp_path):
    store, key, output = create(tmp_path)
    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(lambda _: store.process(key, "owner"), range(2)))
    docs = load_json(output / "manifest.json")["documents"]
    assert len({d["path"] for d in docs}) == 2
    with ZipFile(output / generation.BUNDLE) as archive:
        assert len(archive.namelist()) == 6
        assert all(".." not in p and "\\" not in p for p in archive.namelist())
        assert archive.read(docs[0]["path"]) == b"Hello A/B"
        assert b"A/B" not in archive.read("reports/processing.log")


def test_ownership_expiry_and_targeted_cleanup(tmp_path):
    store, key, output = create(tmp_path)
    with pytest.raises(NotFound):
        store.process(key, "different")
    marker = output.parent / "owner"
    os.utime(marker, (time.time()-70, time.time()-70))
    with pytest.raises(Gone):
        store.owned(key, "owner")
    unrelated = tmp_path / "not-an-app-job"
    unrelated.mkdir()
    assert store.sweep(force=True) == 1
    assert unrelated.exists() and not output.parent.exists()


def test_per_record_failure_and_zip_failure(tmp_path, monkeypatch):
    store, key, output = create(tmp_path)
    original = generation.write_document

    def fail_one(folder, number, employee, text):
        if number == 2:
            raise OSError("write failed")
        return original(folder, number, employee, text)

    def fail_zip(*args):
        raise OSError("archive failed")

    monkeypatch.setattr(generation, "write_document", fail_one)
    monkeypatch.setattr(generation, "build_zip", fail_zip)
    store.process(key, "owner")
    manifest = load_json(output / "manifest.json")
    summary = manifest["summary"]
    assert (summary["generated_documents"], summary["failed_records"], summary["failed_operations"]) == (1, 1, 2)
    assert summary["status"] == "partial" and not manifest["bundle"]
    assert (output / manifest["documents"][0]["path"]).exists()
    assert "ZIP creation failed" in (output / "reports" / "processing_summary.txt").read_text()


def test_report_failure_never_publishes_partial_batch(tmp_path, monkeypatch):
    store, key, output = create(tmp_path)

    def fail_report(*args):
        raise OSError("storage unavailable")

    monkeypatch.setattr(generation, "write_summary", fail_report)
    with pytest.raises(OSError):
        store.process(key, "owner")
    assert not output.exists()
    with pytest.raises(Conflict):
        store.process(key, "owner")


def test_locked_download_revokes_immediately_and_retries_cleanup(tmp_path, monkeypatch):
    store, key, output = create(tmp_path)

    def locked(path):
        raise PermissionError("active download")

    with monkeypatch.context() as patch:
        patch.setattr("onboarding.jobs.shutil.rmtree", locked)
        assert not store.discard(key, "owner")
    with pytest.raises(NotFound):
        store.owned(key, "owner")
    assert store.sweep(force=True) == 1
    assert not output.parent.exists() and not list(tmp_path.iterdir())


def test_new_catalog_does_not_read_rosters_and_legacy_jobs_need_no_migration(tmp_path, monkeypatch):
    store, key, output = create(tmp_path)
    from onboarding import catalog
    read = catalog.load_json
    opened = []

    def observe(path):
        opened.append(path.name)
        return read(path)

    monkeypatch.setattr(catalog, "load_json", observe)
    assert store.catalog("not-owner") == [] and opened == []
    card, = store.catalog("owner")
    assert (card.key, card.status, card.valid, card.documents) == (key, "review", 2, 0)
    assert opened == ["overview.json"]
    (output.parent / "overview.json").unlink()
    assert store.catalog("owner") == [card]
    store.process(key, "owner")
    opened.clear()
    published, = store.catalog("owner")
    assert opened == ["overview.json"] and published.documents == 2 and published.published
    (output / "overview.json").unlink()
    assert store.catalog("owner") == [published]
