"""Serialized, version-checked HR transitions layered on immutable batch outputs."""

import sqlite3
from contextlib import contextmanager

from werkzeug.exceptions import BadRequest, Conflict, NotFound

from . import hr_store
from .generation import SERVER_LOG
from .hr_records import (
    artifact,
    generated_ids,
    locate,
    rechecked,
    records_in,
    replace_row,
)
from .hr_templates import clean
from .jobs import review_revision
from .letters import render_letter, selected_letter
from .models import FIELDS, Row, Validation


@contextmanager
def modifying(store, owner, key, number, token, *, assignee=None):
    with store.owner_lock(owner), store.locked(key, owner) as job:
        rec, review, manifest = locate(job, key, number, assignee)
        if token != rec.token:
            raise Conflict(
                "The record or review decision changed. Reload the employee before continuing."
            )
        if store.progress(key):
            raise Conflict("Generation is in progress.")
        yield job, rec, review, manifest


def correct(
    store,
    owner,
    actor,
    key,
    number,
    token,
    form,
    *,
    exclude=False,
    chosen_template=None,
):
    with modifying(store, owner, key, number, token) as (job, rec, review, manifest):
        if review.get("blocked"):
            raise Conflict("Resolve the replacement roster in Prepare first.")
        if manifest or (job / "generation.claim").exists():
            if exclude:
                raise Conflict(
                    "Published or claimed batches cannot exclude rows retrospectively."
                )
            if rec.version and rec.state != "Rejected":
                raise Conflict(
                    "Reject the current letter with a reason before correcting it."
                )
            revised = rechecked(number, form)
            if revised.errors or revised.email_error:
                raise BadRequest(
                    "Correction is not valid: "
                    + "; ".join([*revised.errors.values(), revised.email_error]).strip(
                        "; "
                    )
                )
            if (
                rec.version
                and revised.values["employee_id"] != rec.row.values["employee_id"]
            ):
                raise Conflict("A version cannot be reassigned to another employee ID.")
            if (
                not chosen_template
                and revised.values == rec.row.values
                and revised.recipient == rec.row.recipient
                and not rec.row.errors
            ):
                raise Conflict(
                    "No employee changes to regenerate; use Retry for a failed letter."
                )
            assert_unique(store, owner, job, rec, revised)
            employee = revised.employee()
            letter, ref = chosen_template or selected_letter(review, employee)
            body=render_letter(letter,employee)
            if rec.version:
                previous=artifact(job,rec,review,manifest,rec.version)
                if (previous["fields"]==revised.values and previous["recipient"]==revised.recipient
                    and previous["body"]==body):
                    raise Conflict("The selected changes would create an identical document version.")
            new_version(
                job,
                rec,
                revised,
                letter,
                ref,
                body,
                actor,
                "document.corrected",
            )
            return
        val = Validation.restore(review["validation"])
        revised = rec.row if exclude else rechecked(number, form)
        if exclude:
            if "excluded" in revised.errors:
                raise Conflict("This row is already excluded.")
            revised.errors["excluded"] = "Explicitly excluded after HR review."
        changed = ", ".join(k for k in FIELDS if revised.values[k] != rec.row.values[k])
        if revised.recipient != rec.row.recipient:
            changed = ", ".join(filter(None, [changed, "email"]))
        store.update_inputs(
            key,
            owner,
            review_revision(review),
            {"validation": replace_row(val, revised).serialize(), "source": None},
        )
        hr_store.audit(
            job,
            actor,
            "conflict.excluded" if exclude else "record.corrected",
            number,
            before=rec.state,
            after="Excluded" if exclude else changed or "Revalidated",
        )


def assert_unique(store, owner, job, rec, candidate):
    identity = candidate.values["employee_id"].casefold()
    if identity in generated_ids(
        store, owner, omit_job=rec.key, omit_row=rec.row.number
    ):
        raise Conflict("Another active employee already has this generated ID.")
    if any(
        r.number != rec.row.number
        and "excluded" not in r.errors
        and r.values["employee_id"].casefold() == identity
        for r in (item.row for item in records_in(job, rec.key, include_mail=False)[0])
    ):
        raise Conflict("Resolve the conflicting IDs in this roster before generation.")


def new_version(job, rec, row, template, ref, body, actor, action):
    version = rec.version + 1
    with hr_store.sidecar(job, write=True) as db:
        hr_store.append_version(
            db, row.number, version, row.values, row.recipient, body, template, ref
        )
        hr_store.transition(
            db,
            row.number,
            rec.meta["seq"],
            version=version,
            decision="pending",
            reason="",
            reviewer="",
            decided="",
        )
        hr_store.log(
            db,
            actor,
            action,
            row.number,
            f"v{rec.version} / {rec.state}",
            f"v{version} / Pending review",
        )


def decide(store, owner, actor, key, number, token, decision, reason, assignee):
    if decision not in {"approved", "rejected"}:
        raise BadRequest("Choose approve or reject.")
    reason = clean(reason, 300, "review note", decision == "rejected")
    with modifying(store, owner, key, number, token, assignee=assignee) as (
        job,
        rec,
        review,
        manifest,
    ):
        if not rec.version or rec.row.errors or rec.meta["decision"] == decision:
            raise Conflict(
                "A valid generated document and a new review decision are required."
            )
        if decision == "approved" and rec.state == "Rejected":
            raise Conflict(
                "Correct the rejected document or restore a revision for fresh review."
            )
        artifact(job, rec, review, manifest, rec.version)
        with hr_store.sidecar(job, write=True) as db:
            hr_store.transition(
                db,
                number,
                rec.meta["seq"],
                decision=decision,
                reason=reason,
                reviewer=actor,
                decided=hr_store.now(),
            )
            hr_store.log(
                db,
                actor,
                "review." + decision,
                number,
                rec.meta["decision"],
                f"{decision} / v{rec.version}: {reason}",
            )


def assign(store, owner, actor, key, number, token, name):
    with modifying(store, owner, key, number, token) as (job, rec, _, __):
        if not rec.version:
            raise Conflict("Assign only a published employee document.")
        with hr_store.sidecar(job, write=True) as db:
            hr_store.transition(db, number, rec.meta["seq"], assignee=name)
            hr_store.log(
                db, actor, "review.assigned", number, rec.meta["assignee"], name
            )


def restore(store, owner, actor, key, number, token, version):
    with modifying(store, owner, key, number, token) as (job, rec, review, manifest):
        if version >= rec.version:
            raise Conflict("Select an earlier version.")
        old = artifact(job, rec, review, manifest, version)
        row = Row(number, old["fields"], recipient=old["recipient"])
        assert_unique(store, owner, job, rec, row)
        new_version(
            job,
            rec,
            row,
            old["template"],
            old["reference"],
            old["body"],
            actor,
            f"document.restored.v{version}",
        )


def retry_rows(store, owner, actor, key, numbers):
    if not numbers or len(set(numbers)) != len(numbers):
        raise BadRequest("Select distinct failed rows.")
    with store.owner_lock(owner), store.locked(key, owner) as job:
        rows, review, _ = records_in(job, key)
        by_number = {r.row.number: r for r in rows}
        if any(n not in by_number for n in numbers):
            raise NotFound()
        if any(by_number[n].state != "Failed" for n in numbers):
            raise Conflict(
                "Only still-failed eligible rows can be retried; no existing letter was replaced."
            )
        occupied = generated_ids(store, owner)
        successes = 0
        for n in numbers:
            rec = by_number[n]
            identity = rec.row.values["employee_id"].casefold()
            if identity in occupied:
                hr_store.audit(
                    job,
                    actor,
                    "document.retry",
                    n,
                    after="Duplicate employee ID",
                    result="blocked",
                )
                continue
            emp = rec.row.employee()
            template, ref = selected_letter(review, emp)
            try:
                new_version(
                    job,
                    rec,
                    rec.row,
                    template,
                    ref,
                    render_letter(template, emp),
                    actor,
                    "document.recovered",
                )
            except (OSError, sqlite3.Error):
                SERVER_LOG.exception("HR retry write failed job=%s row=%d", key.hex, n)
                hr_store.audit(
                    job,
                    actor,
                    "document.retry",
                    n,
                    after="Revision write failed",
                    result="failed",
                )
                continue
            occupied.add(identity)
            successes += 1
        return successes
