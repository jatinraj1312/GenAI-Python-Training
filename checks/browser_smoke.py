"""Opt-in acceptance test: python -m pytest -q checks/browser_smoke.py."""

import csv
import os
import secrets
from pathlib import Path
from threading import Thread

import pytest
from openpyxl import load_workbook
from playwright.sync_api import expect, sync_playwright
from werkzeug.serving import make_server

from onboarding import create_app


@pytest.mark.parametrize("engine", os.getenv("BROWSER_ENGINES", "chromium").split(","))
def test_operator_reporting_workflow(tmp_path, monkeypatch, engine):
    monkeypatch.setenv("APP_ENV", "development")
    password = secrets.token_urlsafe(24)
    app = create_app({"JOB_ROOT":tmp_path/"jobs", "ACCESS_PASSWORD":password, "TESTING":True,"HR_ACCOUNTS_FILE":"",
                      "EMAIL_ENABLED":True, "EMAIL_DRY_RUN":True, "EMAIL_ALLOWED_DOMAINS":"example.invalid",
                      "SENDER_EMAIL":"people@example.invalid"})
    server = make_server("127.0.0.1", 0, app, threaded=True)
    base = f"http://127.0.0.1:{server.server_port}"
    thread = Thread(target=server.serve_forever)
    thread.start()
    try:
        with sync_playwright() as pw:
            browsers = {"chromium": pw.chromium, "firefox": pw.firefox, "webkit": pw.webkit}
            channel = os.getenv("BROWSER_CHANNEL") if engine == "chromium" else None
            browser = browsers[engine].launch(channel=channel or None)
            ctx = browser.new_context(reduced_motion="reduce", viewport={"width":1280, "height":900})
            page = ctx.new_page()
            errors = []
            network_failures = []
            downloads = set()
            page.on("pageerror", lambda exc: errors.append(str(exc)))
            page.on("console", lambda msg: errors.append(msg.text) if msg.type == "error" else None)
            page.on("requestfailed", lambda req: network_failures.append((req.url, req.failure)))
            page.on("response", lambda res: errors.append(f"HTTP {res.status}: {res.url}") if res.status >= 400 else None)
            page.goto(base+"/analytics")
            expect(page.get_by_role("heading", name="Sign in to Firstfolio")).to_be_visible()
            page.get_by_label("Workspace password").fill(password)
            page.get_by_role("button", name="Enter workspace").click()
            page.locator(".sidebar").get_by_role("link", name="New batch").click()
            sample = Path(__file__).resolve().parents[1]/"sample_data"/"sample_employees.csv"
            original_letter = "\n" + (sample.parent/"sample_template.txt").read_text(encoding="utf-8")
            page.locator("#editor").fill(original_letter)
            page.locator("#sheet").set_input_files(sample)
            page.get_by_role("button", name="Validate records").click()
            expect(page.get_by_role("heading",name="Validation review")).to_be_visible()
            review_url = page.url
            page.go_back()
            expect(page.get_by_role("heading",name="Prepare batch",exact=True)).to_be_visible()
            expect(page.get_by_text("sample_employees.csv",exact=True)).to_be_visible()
            page.get_by_role("button",name="Continue to Review").click()
            expect(page).to_have_url(review_url)
            page.get_by_role("link",name="Back to Prepare").click()
            expect(page.locator("#editor")).to_have_value(original_letter)
            page.get_by_role("button",name="02 Review").click()
            expect(page).to_have_url(review_url)
            page.get_by_role("link", name="Invalid only").click()
            expect(page.get_by_role("region", name="Employee data, scroll for all fields").locator("tbody tr")).to_have_count(4)
            page.get_by_text("Edit welcome letter", exact=True).click()
            page.get_by_label("Batch template").fill("Revert this draft.")
            expect(page.get_by_role("button", name="Generate documents")).to_be_disabled()
            page.get_by_role("link", name="All rows").click()
            expect(page.get_by_role("dialog")).to_contain_text("Leave without saving")
            page.get_by_role("button", name="Cancel", exact=True).click()
            expect(page.get_by_label("Batch template")).to_have_value("Revert this draft.")
            expect(page.get_by_role("link", name="Invalid only")).to_have_attribute("aria-current", "true")
            page.get_by_role("button", name="Discard edits").click()
            expect(page.get_by_role("button", name="Generate documents")).to_be_enabled()
            page.get_by_label("Batch template").fill("Leave this draft behind.")
            page.get_by_role("link", name="All rows").click()
            page.get_by_role("button", name="Confirm", exact=True).click()
            expect(page.get_by_role("link", name="All rows")).to_have_attribute("aria-current", "true")
            page.get_by_role("link", name="Invalid only").click()
            page.get_by_text("Edit welcome letter", exact=True).click()
            expect(page.get_by_label("Batch template")).not_to_have_value("Leave this draft behind.")
            page.get_by_label("Batch template").fill("Welcome {{name}}.")
            page.get_by_role("button", name="Save letter").click()
            expect(page.locator("#letter-proof pre")).to_have_text("Welcome Avery Example.")
            expect(page.get_by_role("link", name="Invalid only")).to_have_attribute("aria-current", "true")
            page.locator("#send-mail").check()
            page.get_by_role("button", name="Generate documents").click()
            page.get_by_role("button", name="Confirm", exact=True).click()
            expect(page.get_by_role("link", name="Download ZIP")).to_be_visible()
            job = page.url
            app.extensions["delivery"].pool.submit(lambda:None).result(timeout=10)
            page.get_by_role("link",name="Refresh status").click()
            expect(page.locator("#email-activity")).to_contain_text("2 simulated")
            page.keyboard.press("/")
            expect(page.locator("#global-q")).to_be_focused()
            page.locator("#global-q").fill("sample_employees")
            page.locator("#global-q").press("Enter")
            expect(page.get_by_role("heading", name="1 batch", exact=True)).to_be_visible()
            page.locator(".sidebar").get_by_role("link", name="Activity inbox").click()
            expect(page.locator(".feed")).to_contain_text("2 simulated")
            page.get_by_role("button", name="Mark all as read").click()
            page.get_by_role("link", name="Unread (0)").click()
            expect(page.get_by_role("heading", name="No unread updates")).to_be_visible()
            page.locator(".sidebar").get_by_role("link", name="Session settings").click()
            page.locator("select[name=density]").select_option("compact")
            page.get_by_role("button", name="Save preferences").click()
            expect(page.get_by_text("Session preferences saved.")).to_be_visible()
            page.locator(".sidebar").get_by_role("link", name="Analytics").click()
            expect(page.locator(".metric strong")).to_have_text(["6","2","4","1"])
            page.locator("#chart-metric").select_option("letters")
            chart = page.locator("#trend-canvas")
            chart.scroll_into_view_if_needed()
            point = chart.evaluate("""canvas => {
                const c=Chart.getChart(canvas), i=c.data.datasets[0].data.indexOf(2);
                const d=c.getDatasetMeta(0).data[i], r=canvas.getBoundingClientRect();
                return [r.left+d.x-1, r.top+d.y+1]
            }""")
            page.mouse.move(*point)
            page.wait_for_function("Chart.getChart('trend-canvas').tooltip.opacity > 0")
            assert "Selected period: 2" in page.evaluate("Chart.getChart('trend-canvas').tooltip.body[0].lines[0]")
            page.mouse.click(*point)
            expect(page.locator("#bucket-detail tbody tr")).to_have_count(2)
            expect(page.locator("#chart-metric")).to_have_value("letters")
            page.get_by_role("button", name="Save this view").click()
            expect(page.get_by_role("link", name="Open saved view")).to_be_visible()
            page.locator("#report-range").select_option("custom")
            end = page.locator("input[name=end]").input_value()
            page.locator("input[name=start]").fill(end)
            page.locator("select[name=grain]").select_option("day")
            page.locator("select[name=format]").select_option("xlsx")
            page.locator("select[name=compare]").select_option("off")
            page.get_by_role("button", name="Apply filters").click()
            expect(page.locator(".metric strong")).to_have_text(["0","0","0","0"])
            expect(page.get_by_role("heading", name="No activity to plot")).to_be_visible()
            page.locator("select[name=format]").select_option("csv")
            page.get_by_role("button", name="Apply filters").click()
            expect(page.locator(".metric strong")).to_have_text(["6","2","4","1"])
            for label, ext in (("CSV","csv"),("Excel report","xlsx")):
                with page.expect_download() as downloaded:
                    page.get_by_role("link", name=label, exact=True).click()
                downloaded.value.save_as(tmp_path/f"export.{ext}")
                downloads.add(downloaded.value.url)
            with (tmp_path/"export.csv").open(encoding="utf-8-sig", newline="") as file:
                row, = csv.DictReader(file)
                assert (row["records"],row["letters"],row["input_format"]) == ("6","2","csv")
            book = load_workbook(tmp_path/"export.xlsx", read_only=True)
            assert list(book["Summary"].values)[1][:2] == ("Records received",6)
            book.close()
            page.get_by_role("link", name="Open saved view").click()
            expect(page.locator("#report-range")).to_have_value("today")
            expect(page.locator("#chart-metric")).to_have_value("letters")
            page.get_by_role("button", name="Forget saved view").click()
            expect(page.get_by_role("link", name="Open saved view")).to_have_count(0)
            # Finish loading the restored chart before starting the separate navigation sweep.
            expect(page.locator("#trend-canvas")).to_be_visible()
            page.wait_for_load_state("load")
            for width in (360,768,1280):
                page.set_viewport_size({"width":width,"height":850})
                for path in ("/", "/analytics", "/batches", "/activity", "/resources", "/settings", "/jobs/new"):
                    response = page.goto(base+path)
                    assert response and response.status == 200
                    sizes = page.evaluate("([document.documentElement.clientWidth, document.documentElement.scrollWidth])")
                    if sizes[1] > sizes[0]:
                        boxes = page.evaluate("""() => [...document.querySelectorAll('body *')].filter(e =>
                            !e.closest('.scroll') && e.getBoundingClientRect().right > document.documentElement.clientWidth)
                            .slice(0, 12).map(e => [e.tagName, e.className, Math.round(e.getBoundingClientRect().right)])""")
                        pytest.fail(f"{width}px {path}: page widths {sizes}; overflowing elements: {boxes}")
            page.goto(job)
            page.get_by_role("button", name="Delete batch and start over").click()
            page.get_by_role("button", name="Confirm", exact=True).click()
            expect(page.get_by_role("heading", name="No batches yet")).to_be_visible()
            page.goto(base+"/analytics")
            expect(page.locator(".metric strong")).to_have_text(["0","0","0","0"])
            handoff = {"net::ERR_ABORTED", "NS_BINDING_ABORTED", "Load request cancelled", "Frame load interrupted"}
            favicon = base + "/static/brand.svg"
            icon = ctx.request.get(favicon)
            assert icon.status == 200 and icon.body() == (sample.parents[1]/"onboarding/static/brand.svg").read_bytes()
            errors.extend(f"{reason}: {url}" for url, reason in network_failures
                          if not ((url in downloads and reason in handoff) or
                                  (url == favicon and reason == "net::ERR_ABORTED")))
            assert not errors, errors
            browser.close()
    finally:
        server.shutdown()
        thread.join(timeout=10)
        server.server_close()
