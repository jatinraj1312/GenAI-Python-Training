"""Merge scoped, time-ordered audit streams without loading employee rows or template bodies."""

import heapq
import sqlite3
import time
from collections.abc import Iterator
from contextlib import ExitStack, closing
from itertools import islice
from typing import TypedDict

from werkzeug.exceptions import Gone, NotFound

from . import hr_store
from .delivery import DB as MAIL_DB
from .delivery import connect as mail_connect
from .history import digest
from .hr_access import permission_db
from .reports import load_json


class AuditEvent(TypedDict):
    at: str
    actor: str
    action: str
    rownum: int | None
    before_value: str
    after_value: str
    result: str
    batch: str


def event(row: sqlite3.Row) -> AuditEvent:
    return {"at":row["at"],"actor":row["actor"],"action":row["action"],"rownum":row["rownum"],
            "before_value":row["before_value"],"after_value":row["after_value"],"result":row["result"],"batch":row["batch"]}


def audit_page(store, library, owner: str, filters: dict[str,str], actor: str, action: str, requested_page: int, admin: bool):
    streams: list[Iterator[AuditEvent]] = []
    count = 0
    clauses, params = [], []
    for sql, value in (
        ("actor=?", actor),
        ("instr(action,?)>0", action),
        ("substr(at,1,10)>=?", filters["start"]),
        ("substr(at,1,10)<=?", filters["end"]),
        (
            ("instr(lower(actor||' '||action||' '||COALESCE(rownum,'')||' '||"
             "before_value||' '||after_value||' '||result||' '||batch),?)>0"),
            filters["q"].lower(),
        ),
    ):
        if value:
            clauses.append(sql)
            params.append(value)
    where = " WHERE " + " AND ".join(clauses) if clauses else ""

    def add(db, projection, bindings=()):
        nonlocal count
        if db is None:
            return
        source = f" FROM ({projection}) AS history" + where
        args = (*bindings, *params)
        total = db.execute("SELECT COUNT(*)" + source, args).fetchone()[0]
        if total:
            count += total
            streams.append(
                map(event, db.execute("SELECT *" + source + " ORDER BY at DESC", args))
            )

    with ExitStack() as stack:
        published: list[AuditEvent] = []
        for b in store.catalog(owner):
            try:
                with store.reading(b.key, owner) as job:
                    db = stack.enter_context(hr_store.sidecar(job))
                    add(
                        db,
                        "SELECT at,actor,action,rownum,before_value,after_value,result,? AS batch FROM events",
                        (b.key.hex,),
                    )
                    if b.published:
                        m = load_json(job / "published" / "manifest.json")
                        published.append(
                            {
                                "at": m["summary"]["processed_at"],
                                "actor": m.get("actor", "batch processor"),
                                "action": "batch.generated",
                                "rownum": None,
                                "before_value": "",
                                "after_value": f"{b.documents} initial documents",
                                "result": b.status,
                                "batch": b.key.hex,
                            }
                        )
                    if (job / MAIL_DB).is_file():
                        mail = stack.enter_context(closing(mail_connect(job)))
                        mail.execute("BEGIN")
                        add(
                            mail,
                            """SELECT COALESCE(finished,started) AS at,'email dispatcher' AS actor,
                            'email.attempt' AS action,rownum,'' AS before_value,'attempt '||seq AS after_value,
                            status AS result,? AS batch FROM attempts""",
                            (b.key.hex,),
                        )
            except (Gone, NotFound):
                continue
        add(
            stack.enter_context(hr_store.database(library.path, hr_store.LIBRARY)),
            """SELECT r.at,r.actor,'template.'||r.action AS action,NULL AS rownum,'v'||(r.version-1) AS before_value,
            'template '||t.id||' v'||r.version AS after_value,'ok' AS result,'' AS batch FROM revisions r
            JOIN templates t ON r.template_id=t.id WHERE t.owner=? AND t.expires>=?""",
            (digest(owner), time.time()),
        )
        if admin:
            add(
                stack.enter_context(permission_db()),
                """SELECT at,actor,'access.role' AS action,NULL AS rownum,
                previous AS before_value,username||': '||role AS after_value,'ok' AS result,'' AS batch
                FROM changes WHERE scope=?""",
                (digest(owner),),
            )
        published = [
            e
            for e in published
            if (not actor or e["actor"] == actor)
            and action in e["action"]
            and filters["q"].casefold()
            in " ".join(str(v) for v in e.values()).casefold()
            and (not filters["start"] or e["at"][:10] >= filters["start"])
            and (not filters["end"] or e["at"][:10] <= filters["end"])
        ]
        streams.append(iter(sorted(published, key=lambda e: e["at"], reverse=True)))
        count += len(published)
        pages = max(1, (count + 49) // 50)
        page = min(pages, max(1, requested_page))
        merged = heapq.merge(*streams, key=lambda e: e["at"], reverse=True)
        return list(islice(merged, (page - 1) * 50, page * 50)), count, page, pages
