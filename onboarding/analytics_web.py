import csv
import sqlite3
from datetime import UTC, datetime
from io import BytesIO, StringIO
from urllib.parse import urlencode

from flask import (
    Blueprint,
    current_app,
    flash,
    redirect,
    render_template,
    request,
    send_file,
    session,
    url_for,
)
from openpyxl import Workbook
from werkzeug.exceptions import BadRequest, NotFound, ServiceUnavailable

from .analytics import GRAINS, METRICS, Window, build_report
from .generation import SERVER_LOG
from .models import InputError
from .workspace import page_of

analytics = Blueprint("analytics", __name__, url_prefix="/analytics")
INTERVAL_PAGE_SIZE = 24


def chart_metric(value: str) -> str:
    if value not in METRICS:
        raise BadRequest("Choose a listed chart metric.")
    return value


def chart_data(report: dict) -> dict | None:
    periods = ("current", "previous") if report["previous"] else ("current",)
    if not any((v := report[p]["values"]) and (v["batches"] or v["published"]) for p in periods):
        return None
    points = report["buckets"]
    result = {"labels": [b["label"] for b in points]}
    for period in periods:
        samples = [b[period] for b in points]
        result[period] = {
            "starts": [s["start"][:16].replace("T", " ") for s in samples],
            "coverage": [s["coverage"] for s in samples],
            "values": {key: [s["values"][key] if s["values"] is not None else None for s in samples]
                       for key in METRICS},
        }
    return result


def snapshot():
    store = current_app.extensions["jobs"]
    try:
        now = datetime.now(UTC)
        window = Window.parse(request.args, now)
        raw = request.args.get("bucket")
        if raw is not None and (not raw.isascii() or not raw.isdigit() or len(raw) > 3):
            raise InputError("Select an interval from the report.")
        selected = int(raw) if raw is not None else None
        owner = session["owner"]
        with store.reporting(owner) as (live, history):
            result, details = build_report(window, now, live, history, owner, store.ttl, selected)
        return window, result, selected, details
    except InputError as error:
        raise BadRequest(str(error)) from None
    except sqlite3.Error:
        SERVER_LOG.exception("Analytics store could not be queried")
        raise ServiceUnavailable("Reporting storage is unavailable. Retry later; job downloads are independent.") from None


@analytics.get("")
def dashboard():
    metric = chart_metric(request.args.get("metric", "records"))
    window, result, selected, details = snapshot()
    intervals, page, pages = page_of(result["buckets"], INTERVAL_PAGE_SIZE,
                                     1 if selected is None else selected // INTERVAL_PAGE_SIZE + 1)
    query = window.query()
    return render_template("analytics.html", section="Analytics", window=window, report=result,
                           grains=GRAINS, query=query, nav_query={**query, "metric":metric}, chart_key=metric,
                           plot=chart_data(result), intervals=intervals, offset=(page-1)*INTERVAL_PAGE_SIZE,
                           page=page, pages=pages, selected=selected, details=details)


@analytics.post("/saved-view")
def saved_view():
    try:
        query = Window.parse(request.form, datetime.now(UTC)).query()
    except InputError as error:
        raise BadRequest(str(error)) from None
    query["metric"] = chart_metric(request.form.get("metric", "records"))
    action = request.form.get("action")
    if action == "save":
        session["analytics_view"] = query
        flash("Report view saved for this browser session.")
    elif action == "clear":
        session.pop("analytics_view", None)
        flash("Saved report view removed. The current report has not changed.")
    else:
        raise BadRequest("Choose Save or Forget for the report view.")
    return redirect(f"{url_for('analytics.dashboard')}?{urlencode(query)}", 303)


@analytics.get("/data")
def data():
    _, report, _, _ = snapshot()
    return report


def interval_rows(report: dict):
    keys = ("batches", "records", "eligible", "invalid", "blank", "letters", "published", "issues")
    yield ("as_of_utc", "input_format", "interval", "period", "start_utc", "end_exclusive_utc",
           "coverage", *keys)
    for bucket in report["buckets"]:
        for name in ("current", "previous"):
            part = bucket[name]
            if part is not None:
                counters = part["values"] or {}
                yield (report["as_of"], report["format"], report["interval"], name, part["start"],
                       part["end_exclusive"], part["coverage"], *(counters.get(k) for k in keys))


@analytics.get("/export/<fmt>")
def export(fmt):
    if fmt not in {"csv", "xlsx"}:
        raise NotFound()
    window, report, _, _ = snapshot()
    stream = BytesIO()
    if fmt == "csv":
        text = StringIO(newline="")
        csv.writer(text).writerows(interval_rows(report))
        stream.write(text.getvalue().encode("utf-8-sig"))
        mime = "text/csv"
    else:
        book = Workbook(write_only=True)
        summary = book.create_sheet("Summary")
        summary.append(["Metric", "Current", "Previous", "Change (%)", "Comparison status"])
        for m in report["metrics"]:
            summary.append([m["title"], m["value"], m["previous"], m["percent"], m["trend"]])
        sheet = book.create_sheet("Intervals")
        for row in interval_rows(report):
            sheet.append(row)
        book.save(stream)
        mime = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    stream.seek(0)
    return send_file(stream, as_attachment=True, mimetype=mime,
                     download_name=f"firstfolio_{window.start}_{window.end}.{fmt}")
