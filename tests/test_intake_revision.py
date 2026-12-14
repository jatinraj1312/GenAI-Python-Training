import re
from io import BytesIO
from unittest.mock import patch

from onboarding import create_app, validation
from onboarding.models import FIELDS
from onboarding.reader import read_sheet


def field(response, name):
    return re.search(rf'name="{name}" value="([^"]*)"'.encode(), response.data)[
        1
    ].decode()


def test_back_next_and_changed_source_never_authorize_an_old_revision(tmp_path):
    app = create_app(
        {
            "TESTING": True,
            "ACCESS_PASSWORD": "",
            "EMAIL_ENABLED": False,
            "JOB_ROOT": tmp_path,
        }
    )
    client = app.test_client()
    initial = client.get("/jobs/new")
    token, form = field(initial, "csrf"), field(initial, "form_id")
    csv = client.get("/samples/spreadsheet").data
    upload = lambda data: (BytesIO(data), "staff.csv")
    with patch("onboarding.routes.read_sheet", wraps=read_sheet) as reader:
        job = client.post(
            "/jobs",
            data={
                "csrf": token,
                "form_id": form,
                "sheet": upload(csv),
                "template": "Hi {{name}}",
            },
        ).location
        review = client.get(job)
        rev = field(review, "revision")
        prepare = job + "/prepare"
        assert client.get("/jobs/new?form=" + form).location == prepare
        back = client.get(prepare)
        assert b"staff.csv" in back.data and b"Hi {{name}}" in back.data
        assert (
            client.post("/jobs", data={"csrf": token, "form_id": form}).location
            == prepare
        )
        for extra in ({}, {"sheet": upload(csv)}):
            assert (
                client.post(
                    prepare,
                    data={
                        "csrf": token,
                        "revision": rev,
                        "template": "Hi {{name}}",
                        **extra,
                    },
                ).location
                == job
            )
        assert reader.call_count == 1
        assert len(list(tmp_path.glob("job_*"))) == 1
        assert not list(tmp_path.glob("job_*/generation.claim"))
        with patch(
            "onboarding.validation.joining_date", wraps=validation.joining_date
        ) as dates:
            response = client.post(
                prepare,
                data={
                    "csrf": token,
                    "revision": rev,
                    "template": "Hi {{name}}",
                    "sheet": upload(csv.replace(b"Avery Example", b"Revised Example")),
                },
            )
            assert response.location == job and dates.call_count == 1
        assert reader.call_count == 2
    revised = client.get(job)
    assert b"Hi Revised Example" in revised.data
    for formdata in ({"revision": rev}, {}):
        assert (
            client.post(
                job + "/process", data={"csrf": token, "confirmed": "yes", **formdata}
            ).status_code
            == 409
        )
    newrev = field(revised, "revision")
    failed = client.post(
        prepare,
        data={"csrf": token, "revision": newrev, "sheet": upload(b"bad header")},
    )
    assert failed.status_code == 422 and b"Generation is blocked" in failed.data
    assert client.get(job).location == prepare
    assert (
        client.post(
            job + "/process",
            data={
                "csrf": token,
                "confirmed": "yes",
                "revision": field(failed, "revision"),
            },
        ).status_code
        == 409
    )
    assert (
        client.post(
            prepare,
            data={
                "csrf": token,
                "revision": field(failed, "revision"),
                "template": "Hi {{name}}",
                "keep_saved": "yes",
            },
        ).location
        == job
    )
    final = field(client.get(job), "revision")
    assert (
        client.post(
            job + "/process",
            data={"csrf": token, "confirmed": "yes", "revision": final},
        ).status_code
        == 303
    )
    assert client.get(prepare).location == job + "/results"
    assert client.get(job + "/download/2").data == b"Hi Revised Example"
    assert len(list(tmp_path.glob("job_*"))) == 1
    stranger = app.test_client()
    assert stranger.get(prepare).status_code == 404
    assert (
        stranger.post(
            prepare,
            data={"csrf": field(stranger.get("/jobs/new"), "csrf"), "revision": final},
        ).status_code
        == 404
    )


def test_incremental_validation_rechecks_both_sides_of_duplicate_groups():
    def parse(ids, previous=None):
        raw = (
            ",".join(FIELDS)
            + "\n"
            + "\n".join(f"{i},Name,D,R,2000-01-01,M" for i in ids)
        ).encode()
        return validation.validate(
            *read_sheet("test.csv", raw, 10, {"csv"}), previous=previous
        )

    a = parse(["ID", "ID", "other"])
    b = parse(["ID", "new", "other"], a)
    assert len(b.eligible) == 3 and not any(r.duplicate for r in b.rows)
    c = parse(["ID", "new", "id"], b)
    assert [r.number for r in c.eligible] == [3]
    assert c.report() == parse(["ID", "new", "id"]).report()
