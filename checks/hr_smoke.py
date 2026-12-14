"""Opt-in browser acceptance: genuine named manager/reviewer, isolated disposable workspace."""

import json
import os
import secrets
from pathlib import Path
from threading import Thread
from zipfile import ZipFile

import pytest
from playwright.sync_api import expect, sync_playwright
from werkzeug.security import generate_password_hash
from werkzeug.serving import make_server

from onboarding import create_app


@pytest.mark.parametrize("engine", os.getenv("BROWSER_ENGINES", "chromium").split(","))
def test_hr_operator_flow(tmp_path, engine):
    pw = secrets.token_urlsafe(20)
    hashed = generate_password_hash(pw)
    file = tmp_path / "accounts.json"
    file.write_text(
        json.dumps(
            {
                u: {"workspace": "sample", "password_hash": hashed, "role": r}
                for u, r in [("chief", "admin"), ("check", "reviewer")]
            }
        )
    )
    app = create_app(
        {
            "TESTING": True,
            "JOB_ROOT": tmp_path / "private",
            "HR_ACCOUNTS_FILE": str(file),
            "SECRET_KEY": secrets.token_hex(32),
            "EMAIL_ENABLED": False,
        }
    )
    server = make_server("127.0.0.1", 0, app, threaded=True)
    base = f"http://127.0.0.1:{server.server_port}"
    t = Thread(target=server.serve_forever)
    t.start()
    try:
        with sync_playwright() as driver:
            typ = {
                "chromium": driver.chromium,
                "webkit": driver.webkit,
                "firefox": driver.firefox,
            }[engine]
            browser = typ.launch(
                channel=os.getenv("BROWSER_CHANNEL") if engine == "chromium" else None
            )
            errors = []

            def login(user):
                ctx = browser.new_context(
                    viewport={"width": 1280, "height": 920}, reduced_motion="reduce"
                )
                page = ctx.new_page()
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.on(
                    "console",
                    lambda m: errors.append(m.text) if m.type == "error" else None,
                )
                page.on(
                    "response",
                    lambda r: (
                        errors.append(f"{r.status} {r.url}")
                        if r.status >= 400
                        else None
                    ),
                )
                page.goto(base + "/hr")
                page.get_by_label("Username").fill(user)
                page.get_by_label("Workspace password").fill(pw)
                page.get_by_role("button", name="Enter workspace").click()
                expect(
                    page.get_by_role("heading", name="HR command centre")
                ).to_be_visible()
                return page

            admin = login("chief")
            admin.get_by_role("link", name="Templates", exact=True).click()
            admin.get_by_role("link", name="Create template").click()
            admin.get_by_label("Template name").fill("Design starter")
            admin.get_by_label("Department assignment").fill("Design")
            admin.get_by_label("Letter body").fill("Hello {{name}} / {{role}}")
            admin.get_by_role("button", name="Preview sample").click()
            expect(admin.locator("pre").first).to_contain_text("Avery Example")
            admin.get_by_role("button", name="Save version").click()
            admin.get_by_role("button", name="Confirm", exact=True).click()
            expect(admin.get_by_role("heading", name="Version history")).to_be_visible()
            admin.locator(".sidebar").get_by_role("link", name="New batch").click()
            admin.locator("#sheet").set_input_files(
                Path(__file__).resolve().parents[1]
                / "sample_data"
                / "sample_employees.csv"
            )
            admin.get_by_role("button", name="Validate records").click()
            admin.get_by_label("Library selection").select_option("assignments")
            admin.get_by_role("button", name="Apply to batch").click()
            expect(admin.locator("#letter-proof pre")).to_have_text(
                "Hello Avery Example / Product Designer"
            )
            admin.get_by_role("button", name="Generate documents").click()
            admin.get_by_role("button", name="Confirm", exact=True).click()
            admin.get_by_role(
                "link",
                name="Review employees, recover failed rows and download current versions",
            ).click()
            expect(admin.locator("#hr-progress")).to_contain_text("2 written")
            admin.get_by_label("Select row 2 Avery Example").check()
            with admin.expect_download() as downloaded:
                admin.get_by_role("button", name="Download selected ZIP").click()
            downloaded.value.save_as(tmp_path / "selected.zip")
            with ZipFile(tmp_path / "selected.zip") as bundle:
                (item,) = bundle.namelist()
                assert bundle.read(item) == b"Hello Avery Example / Product Designer"
            admin.get_by_role("link", name="Avery Example", exact=True).click()
            detail = admin.url
            admin.get_by_label("Assigned reviewer", exact=True).select_option("check")
            admin.get_by_role("button", name="Save assignment").click()
            admin.get_by_role("button", name="Confirm", exact=True).click()
            expect(admin.get_by_text("Employee workflow updated.", exact=True)).to_be_visible()
            reviewer = login("check")
            expect(reviewer.locator("tbody tr")).to_have_count(1)
            reviewer.get_by_role("link", name="Avery Example", exact=True).click()
            reviewer.get_by_role("link", name="Inspect and decide").click()
            reviewer.get_by_label("Decision", exact=True).select_option("rejected")
            reviewer.get_by_label("Review note (required for rejection)").fill(
                "Correct role"
            )
            reviewer.get_by_role(
                "button", name="Review decision before submitting"
            ).click()
            reviewer.get_by_role("button", name="Confirm", exact=True).click()
            expect(reviewer.get_by_role("heading", name="Rejected")).to_be_visible()
            admin.goto(detail)
            admin.get_by_text("Correct employee information", exact=True).click()
            admin.get_by_label("Role", exact=True).fill("Senior Designer")
            admin.get_by_role("button", name="Save corrections").click()
            admin.get_by_role("button", name="Confirm", exact=True).click()
            expect(admin.get_by_role("link",name="Version 2 (current)")).to_be_visible()
            reviewer.reload()
            reviewer.get_by_role("link", name="Inspect and decide").click()
            expect(reviewer.locator("pre")).to_contain_text("Senior Designer")
            reviewer.get_by_role(
                "button", name="Review decision before submitting"
            ).click()
            reviewer.get_by_role("button", name="Confirm", exact=True).click()
            expect(reviewer.get_by_role("heading", name="Completed")).to_be_visible()
            for width in (360, 768, 1280):
                admin.set_viewport_size({"width": width, "height": 860})
                for path in (
                    "/hr",
                    "/hr?view=quality",
                    "/hr?view=departments",
                    "/hr?view=reminders",
                    "/hr/templates",
                    "/hr/audit",
                    "/hr/permissions",
                    detail.removeprefix(base),
                    detail.removeprefix(base) + "/versions/2",
                ):
                    response = admin.goto(base + path)
                    assert response and response.status == 200
                    assert admin.evaluate(
                        "document.documentElement.scrollWidth<=document.documentElement.clientWidth"
                    ), (width, path)
            assert not errors, errors
            browser.close()
    finally:
        server.shutdown()
        t.join(timeout=10)
        server.server_close()
