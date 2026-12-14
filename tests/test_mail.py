import base64
import re
import secrets
import shutil
import smtplib
import socketserver
import ssl
import subprocess
from contextlib import closing, contextmanager
from email import policy
from email.parser import BytesParser
from io import BytesIO
from pathlib import Path
from threading import Thread
from uuid import UUID

import pytest

from onboarding import create_app, delivery, generation
from onboarding.addresses import valid_address
from onboarding.delivery import connect
from onboarding.models import FIELDS


@contextmanager
def capture_smtp(tls=None, security="loopback", credentials=None):
    messages = []
    control = {"refuse": False, "lose_reply": False}

    class Receiver(socketserver.StreamRequestHandler):
        def upgrade(self):
            self.rfile.close()
            self.wfile.close()
            self.request = tls.wrap_socket(self.request, server_side=True)
            self.setup()

        def finish(self):
            super().finish()
            if isinstance(self.connection, ssl.SSLSocket):
                self.connection.close()

        def handle(self):
            if security == "ssl":
                self.upgrade()
            self.wfile.write(b"220 loopback capture\r\n")
            recipient = ""
            authenticated = False
            while line := self.rfile.readline():
                command = line.split(maxsplit=1)[0].upper()
                encrypted = isinstance(self.connection, ssl.SSLSocket)
                if command == b"EHLO" and tls:
                    reply = b"250-capture\r\n" + (
                        b"250 AUTH PLAIN\r\n" if encrypted else b"250 STARTTLS\r\n"
                    )
                elif command == b"STARTTLS" and tls and not encrypted:
                    self.wfile.write(b"220 negotiate TLS\r\n")
                    self.upgrade()
                    continue
                elif command == b"AUTH" and encrypted:
                    user, password = credentials
                    authenticated = (
                        base64.b64decode(line.split()[2])
                        == f"\0{user}\0{password}".encode()
                    )
                    reply = (
                        b"235 authenticated\r\n"
                        if authenticated
                        else b"535 not authorized\r\n"
                    )
                elif command in {b"MAIL", b"NOOP"} and tls and not authenticated:
                    reply = b"530 authenticate first\r\n"
                elif command in {b"EHLO", b"HELO", b"MAIL", b"NOOP"}:
                    reply = b"250 OK\r\n"
                elif command == b"RCPT":
                    recipient = line.decode().split("<")[1].split(">")[0]
                    reply = (
                        b"450 refused for test\r\n"
                        if control["refuse"]
                        else b"250 OK\r\n"
                    )
                elif command == b"DATA":
                    self.wfile.write(b"354 go ahead\r\n")
                    body = bytearray()
                    while (chunk := self.rfile.readline()) not in {b".\r\n", b""}:
                        body.extend(chunk[1:] if chunk.startswith(b"..") else chunk)
                    messages.append(
                        (
                            recipient,
                            BytesParser(policy=policy.default).parsebytes(bytes(body)),
                        )
                    )
                    if control["lose_reply"]:
                        return
                    reply = b"250 accepted by local capture\r\n"
                else:
                    return
                self.wfile.write(reply)

    with socketserver.ThreadingTCPServer(("127.0.0.1", 0), Receiver) as server:
        thread = Thread(target=server.serve_forever)
        thread.start()
        try:
            yield server.server_address[1], messages, control
        finally:
            server.shutdown()
            thread.join(timeout=5)


def hidden(response, name):
    return re.search(rf'name="{name}" value="([^"]*)"'.encode(), response.data)[
        1
    ].decode()


def harness(tmp_path, roster=None, **config):
    password = secrets.token_urlsafe(16)
    app = create_app(
        {
            "TESTING": True,
            "ACCESS_PASSWORD": password,
            "JOB_ROOT": tmp_path,
            "EMAIL_ENABLED": True,
            "EMAIL_DRY_RUN": True,
            "SENDER_EMAIL": "people@example.invalid",
            "SENDER_NAME": "People Operations",
            "EMAIL_ALLOWED_DOMAINS": "example.invalid",
            "SMTP_HOST": "127.0.0.1",
            "SMTP_SECURITY": "loopback",
            "SMTP_USERNAME": "",
            "SMTP_PASSWORD": "",
            **config,
        }
    )
    client = app.test_client()
    token = hidden(client.get("/login"), "csrf")
    client.post("/login", data={"csrf": token, "password": password})
    token = hidden(client.get("/jobs/new"), "csrf")
    if roster is None:
        roster = client.get("/samples/spreadsheet").data
    job = client.post(
        "/jobs",
        data={
            "csrf": token,
            "sheet": (BytesIO(roster), "sample.csv"),
            "template": "Hi {{name}} / {{employee_id}}",
        },
    ).location
    rev = hidden(client.get(job), "revision")
    return app, client, token, job, rev


def process(client, token, job, revision, approved=True):
    return client.post(
        job + "/process",
        data={
            "csrf": token,
            "revision": revision,
            "confirmed": "yes",
            "send_mail": "yes" if approved else "no",
        },
    )


def wait(app):
    app.extensions["delivery"].pool.submit(lambda: None).result(timeout=15)


def item_rows(tmp_path, job):
    path = tmp_path / ("job_" + UUID(job.rsplit("/", 1)[1]).hex)
    with closing(connect(path)) as db:
        return [dict(r) for r in db.execute("SELECT * FROM items ORDER BY rownum")]


@pytest.mark.parametrize(
    ("address", "ok"),
    [
        ("first.last+hr@example.com", True),
        ("no_at", False),
        ("", False),
        ("x@bad..com", False),
        ("a@example.com,b@example.com", False),
        ("a@example.com\nBcc: b@unit.test", False),
    ],
)
def test_recipient_validation(address, ok):
    assert valid_address(address) is ok


@pytest.mark.parametrize("security", ["starttls", "ssl"])
def test_authenticated_tls_submission_to_local_capture(tmp_path, monkeypatch, security):
    executable = shutil.which("openssl")
    if not executable and (git := shutil.which("git")):
        bundled = Path(git).resolve().parents[1] / "usr" / "bin" / "openssl.exe"
        executable = str(bundled) if bundled.is_file() else None
    if not executable:
        pytest.skip(
            "OpenSSL command needed only to generate an ephemeral local test certificate"
        )
    cert, key = tmp_path / "capture.crt", tmp_path / "capture.key"
    subprocess.run(
        [
            executable,
            "req",
            "-x509",
            "-newkey",
            "rsa:2048",
            "-nodes",
            "-days",
            "1",
            "-subj",
            "/CN=Firstfolio local test",
            "-addext",
            "subjectAltName=IP:127.0.0.1",
            "-addext",
            "basicConstraints=critical,CA:TRUE",
            "-addext",
            "keyUsage=critical,digitalSignature,keyCertSign",
            "-keyout",
            str(key),
            "-out",
            str(cert),
        ],
        capture_output=True,
        check=True,
    )
    monkeypatch.setenv("SSL_CERT_FILE", str(cert))
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.load_cert_chain(cert, key)
    credentials = ("capture", secrets.token_urlsafe(16))
    with capture_smtp(tls, security, credentials) as (port, messages, _):
        app, client, token, job, rev = harness(
            tmp_path / "jobs",
            SMTP_SECURITY=security,
            SMTP_PORT=port,
            EMAIL_DRY_RUN=False,
            SMTP_USERNAME=credentials[0],
            SMTP_PASSWORD=credentials[1],
        )
        check = client.post("/email/check", data={"csrf": token}, follow_redirects=True)
        assert b"SMTP connection check passed" in check.data and not messages
        assert process(client, token, job, rev).status_code == 303
        wait(app)
        assert len(messages) == 2 and all(
            r["status"] == "accepted" for r in item_rows(tmp_path / "jobs", job)
        )


def test_smtp_actual_messages_are_private_and_not_replayed(tmp_path):
    with capture_smtp() as (port, messages, _):
        app, client, token, job, rev = harness(
            tmp_path, EMAIL_DRY_RUN=False, SMTP_PORT=port
        )
        assert process(client, token, job, rev).status_code == 409 and not messages
        assert (
            client.post("/email/check", data={"csrf": token}).status_code == 303
            and not messages
        )
        review = client.get(job)
        assert b"avery@example.invalid" in review.data and b"Live SMTP" in review.data
        confirm = client.post(
            job + "/process", data={"csrf": token, "revision": rev, "send_mail": "yes"}
        )
        assert b'name="send_mail" value="yes"' in confirm.data and not messages
        assert process(client, token, job, rev).status_code == 303
        wait(app)
        assert [addr for addr, _ in messages] == [
            "avery@example.invalid",
            "ren@example.invalid",
        ]
        for (addr, msg), (person, num) in zip(
            messages, [("Avery Example", "0007"), ("Ren Ito", "0012")], strict=True
        ):
            assert str(msg["To"]) == addr and msg["Cc"] is None and msg["Bcc"] is None
            assert person in msg.get_body(preferencelist=("plain",)).get_content()
            assert person in msg.get_body(preferencelist=("html",)).get_content()
            (attached,) = msg.iter_attachments()
            assert attached.get_payload(decode=True) == f"Hi {person} / {num}".encode()
            assert attached.get_filename() == f"onboarding_{num}.txt"
        assert [r["status"] for r in item_rows(tmp_path, job)] == [
            "accepted",
            "accepted",
        ]
        assert b"accepted by SMTP, not delivered" in client.get(job + "/results").data
        assert b"2 accepted" in client.get("/activity").data
        process(client, token, job, rev)
        client.get(job + "/prepare")
        wait(app)
        assert len(messages) == 2
        again = {
            "csrf": token,
            "confirmed": "yes",
            "action": "resend",
            "row": 2,
            "attempt": 1,
        }
        assert client.post(job + "/email", data=again).status_code == 303
        wait(app)
        assert len(messages) == 3 and messages[-1][0] == "avery@example.invalid"
        assert len({str(msg["Message-ID"]) for _, msg in messages}) == 3
        assert client.post(job + "/email", data=again).status_code == 409
        assert b"avery@" not in client.get(job + "/download/processing.log").data
        assert (
            client.post(job + "/email", data={**again, "csrf": "wrong"}).status_code
            == 400
        )
        stranger = app.test_client()
        with stranger.session_transaction() as s:
            s.update(authenticated=True, owner="different", csrf="test")
        assert stranger.get(job + "/results").status_code == 404
        assert (
            stranger.post(job + "/email", data={**again, "csrf": "test"}).status_code
            == 404
        )


def test_explicit_rejection_retries_but_lost_ack_needs_operator(tmp_path):
    with capture_smtp() as (port, messages, control):
        control["refuse"] = True
        app, client, token, job, rev = harness(
            tmp_path, EMAIL_DRY_RUN=False, SMTP_PORT=port
        )
        client.post("/email/check", data={"csrf": token})
        process(client, token, job, rev)
        wait(app)
        assert not messages and all(
            r["status"] == "failed" for r in item_rows(tmp_path, job)
        )
        retry = {
            "csrf": token,
            "action": "retry",
            "confirmed": "yes",
            "attempt": 1,
            "row": 2,
        }
        control.update(refuse=False, lose_reply=True)
        assert client.post(job + "/email", data=retry).status_code == 303
        wait(app)
        assert (
            len(messages) == 1 and item_rows(tmp_path, job)[0]["status"] == "uncertain"
        )
        assert (
            client.post(job + "/email", data={**retry, "attempt": 2}).status_code == 409
        )
        assert (
            client.post(
                job + "/email",
                data={"csrf": token, "action": "resume", "confirmed": "yes"},
            ).status_code
            == 303
        )
        wait(app)
        assert (
            len(messages) == 1
            and client.get(job + "/download/bundle").status_code == 200
        )


def test_simulation_exclusions_and_storage_integrity(tmp_path, monkeypatch):
    header = ",".join((*FIELDS, "Email Address"))
    body = [
        "1,A,D,R,1/1/2000,M,one@example.invalid",
        "2,B,D,R,1/1/2000,M,wrong",
        "3,C,D,R,1/1/2000,M,",
        "4,D,D,R,1/1/2000,M,two@example.invalid",
        "5,E,D,R,1/1/2000,M,TWO@example.invalid",
        "6,F,D,R,1/1/2000,M,other@external.invalid",
        "7,G,D,,1/1/2000,M,invalid@example.invalid",
    ]
    app, client, token, job, rev = harness(
        tmp_path, ("\n".join([header, *body])).encode()
    )
    monkeypatch.setattr(
        delivery,
        "submit_message",
        lambda *a: pytest.fail("simulation contacted transport"),
    )
    process(client, token, job, rev)
    wait(app)
    rows = item_rows(tmp_path, job)
    assert [r["status"] for r in rows] == ["simulated", *(["skipped"] * 5)]
    assert all(r["attempts"] == 0 for r in rows[1:])
    path = tmp_path / ("job_" + UUID(job.rsplit("/", 1)[1]).hex)
    (file,) = (path / "published" / "employees").glob("r2_*/*.txt")
    file.write_bytes(b"Another employee's letter")
    client.post(
        job + "/email",
        data={
            "csrf": token,
            "confirmed": "yes",
            "action": "resend",
            "row": 2,
            "attempt": 1,
        },
    )
    wait(app)
    assert item_rows(tmp_path, job)[0]["status"] == "failed"
    assert b"no longer matches" in client.get(job + "/results").data


@pytest.mark.parametrize(
    "overrides", [{"EMAIL_ENABLED": False}, {"EMAIL_DRY_RUN": False, "SMTP_HOST": ""}]
)
def test_disabled_and_incomplete_email_never_block_normal_generation(
    tmp_path, overrides
):
    app, client, token, job, rev = harness(tmp_path, **overrides)
    assert process(client, token, job, rev).status_code == 409
    assert process(client, token, job, rev, approved=False).status_code == 303
    wait(app)
    assert not list(tmp_path.glob("job_*/delivery.sqlite3"))
    assert client.get(job + "/download/2").data == b"Hi Avery Example / 0007"


def test_failed_writes_and_oversized_attachments_are_not_sent(tmp_path, monkeypatch):
    app, client, token, job, rev = harness(tmp_path, EMAIL_ATTACHMENT_LIMIT=5)
    original = generation.write_document

    def write(output, number, employee, letter):
        if number == 2:
            raise OSError("test write error")
        return original(output, number, employee, letter)

    monkeypatch.setattr(generation, "write_document", write)
    process(client, token, job, rev)
    wait(app)
    first, second = item_rows(tmp_path, job)
    assert first["status"] == "skipped" and first["attempts"] == 0
    assert second["status"] == "failed" and "size limit" in second["reason"]
    assert client.get(job + "/download/3").status_code == 200


def test_pre_submission_timeout_is_safe_to_retry(tmp_path, monkeypatch):
    with capture_smtp() as (port, messages, _):
        app, client, token, job, rev = harness(
            tmp_path, EMAIL_DRY_RUN=False, SMTP_PORT=port
        )
        client.post("/email/check", data={"csrf": token})

        def timeout(*args, **kwargs):
            raise TimeoutError("do not log recipient data")

        monkeypatch.setattr(smtplib, "SMTP", timeout)
        process(client, token, job, rev)
        wait(app)
        assert not messages and all(
            r["status"] == "failed" and "recipient data" not in r["reason"]
            for r in item_rows(tmp_path, job)
        )
        assert client.get(job + "/results").status_code == 200


def test_queue_start_failure_recovers_without_republishing_or_promoting_simulation(
    tmp_path, monkeypatch
):
    app, client, token, job, rev = harness(tmp_path)
    service = app.extensions["delivery"]

    def unavailable(*args):
        raise RuntimeError("test dispatcher unavailable")

    with monkeypatch.context() as m:
        m.setattr(service.pool, "submit", unavailable)
        assert process(client, token, job, rev).status_code == 303
    before = client.get(job + "/download/bundle").data
    assert b"Continue queued messages" in client.get(job + "/results").data
    form = {"csrf": token, "action": "resume", "confirmed": "yes"}
    assert client.post(job + "/email", data=form).status_code == 303
    wait(app)
    assert [r["status"] for r in item_rows(tmp_path, job)] == ["simulated", "simulated"]
    assert client.get(job + "/download/bundle").data == before
    from dataclasses import replace

    with monkeypatch.context() as m:
        m.setattr(service, "config", replace(service.config, dry=False))
        with client.session_transaction() as s:
            s["smtp_checked"] = service.instance
        assert client.post(job + "/email", data=form).status_code == 409


def test_interrupted_sending_claim_is_not_automatically_retried(tmp_path):
    app, client, token, job, rev = harness(tmp_path)
    process(client, token, job, rev)
    wait(app)
    folder = tmp_path / ("job_" + UUID(job.rsplit("/", 1)[1]).hex)
    with closing(connect(folder)) as db, db:
        db.execute(
            "UPDATE items SET status='sending',worker='stopped-process' WHERE rownum=2"
        )
        db.execute("UPDATE attempts SET status='sending',finished=NULL WHERE rownum=2")
    assert b"1 uncertain" in client.get(job + "/results").data
    assert (
        client.post(
            job + "/email",
            data={
                "csrf": token,
                "action": "retry",
                "row": 2,
                "attempt": 1,
                "confirmed": "yes",
            },
        ).status_code
        == 409
    )
    assert (
        client.post(
            job + "/email", data={"csrf": token, "action": "resume", "confirmed": "yes"}
        ).status_code
        == 303
    )
    wait(app)
    assert item_rows(tmp_path, job)[0]["attempts"] == 1


def test_accepted_data_reply_is_not_downgraded_by_transport_cleanup(
    tmp_path, monkeypatch
):
    with capture_smtp() as (port, messages, _):
        app, client, token, job, rev = harness(
            tmp_path, EMAIL_DRY_RUN=False, SMTP_PORT=port
        )
        client.post("/email/check", data={"csrf": token})
        close = smtplib.SMTP.close

        def faulty_close(smtp):
            close(smtp)
            raise OSError("test cleanup fault")

        monkeypatch.setattr(smtplib.SMTP, "close", faulty_close)
        assert process(client, token, job, rev).status_code == 303
        wait(app)
        assert len(messages) == 2 and all(
            r["status"] == "accepted" for r in item_rows(tmp_path, job)
        )


def test_missing_attempt_ledger_does_not_replay_messages(tmp_path):
    app, client, token, job, rev = harness(tmp_path)
    process(client, token, job, rev)
    wait(app)
    folder = tmp_path / ("job_" + UUID(job.rsplit("/", 1)[1]).hex)
    (folder / "delivery.sqlite3").unlink()
    assert (
        b"Email history is temporarily unavailable" in client.get(job + "/results").data
    )
    response = client.post(
        job + "/email", data={"csrf": token, "action": "resume", "confirmed": "yes"}
    )
    assert response.status_code == 409 and not (folder / "delivery.sqlite3").exists()
    assert client.get(job + "/download/2").status_code == 200
