import time
from pathlib import Path

from werkzeug.exceptions import BadRequest, Conflict, NotFound, ServiceUnavailable

from .history import digest
from .hr_store import LIBRARY, database, now
from .letters import TOKEN, check_template
from .models import InputError


def clean(value: str, limit: int, label: str, required=False) -> str:
    value = value.strip()
    if (
        (required and not value)
        or len(value) > limit
        or any(not c.isprintable() for c in value)
    ):
        raise BadRequest(f"Choose a readable {label} of at most {limit} characters.")
    return value


def managed_letter(body: str) -> str:
    try:
        body = check_template(body)
    except InputError as exc:
        raise BadRequest(str(exc)) from None
    if "name" not in TOKEN.findall(body):
        raise BadRequest(
            "Library letters must contain {{name}}. Existing batch templates are unchanged."
        )
    return body


class TemplateLibrary:
    def __init__(self, root: Path, ttl: int):
        self.path, self.ttl = root / "hr-templates.sqlite3", ttl

    def entries(self, owner, *, archived=False):
        with database(self.path, LIBRARY) as db:
            if not db:
                return []
            return [
                dict(r)
                for r in db.execute(
                    """SELECT t.*,r.body FROM templates t JOIN revisions r
                ON r.template_id=t.id AND r.version=t.version WHERE t.owner=? AND t.expires>=?
                AND (? OR t.archived=0) ORDER BY t.name COLLATE NOCASE,t.id""",
                    (digest(owner), time.time(), archived),
                )
            ]

    def history(self, owner, tid):
        with database(self.path, LIBRARY) as db:
            if (
                not db
                or not db.execute(
                    "SELECT id FROM templates WHERE id=? AND owner=? AND expires>=?",
                    (tid, digest(owner), time.time()),
                ).fetchone()
            ):
                raise NotFound()
            return [
                dict(r)
                for r in db.execute(
                    "SELECT * FROM revisions WHERE template_id=? ORDER BY version DESC",
                    (tid,),
                )
            ]

    def save(
        self,
        owner,
        actor,
        tid,
        expected,
        name,
        department,
        role,
        body,
        *,
        action="save",
        restore=None,
    ):
        if action not in {"save", "archive", "restore"}:
            raise BadRequest("Unknown template action.")
        scope, stamp = digest(owner), time.time()
        with database(self.path, LIBRARY, write=True) as db:
            db.execute("DELETE FROM templates WHERE expires<?", (stamp,))
            item = None
            if tid:
                item = db.execute(
                    "SELECT * FROM templates WHERE id=? AND owner=?", (tid, scope)
                ).fetchone()
                if not item:
                    raise NotFound()
                if item["version"] != expected:
                    raise Conflict("The template changed. Refresh its history.")
                if action == "archive" and item["archived"]:
                    raise Conflict("The template is already archived.")
                if expected >= 100 and action != "archive":
                    raise Conflict(
                        "This template has reached 100 versions. Start a new named template."
                    )
                if action != "save":
                    version = restore if action == "restore" else expected
                    old = db.execute(
                        "SELECT * FROM revisions WHERE template_id=? AND version=?",
                        (tid, version),
                    ).fetchone()
                    if not old:
                        raise NotFound()
                    name, department, role, body = (
                        old[k] for k in ("name", "department", "role", "body")
                    )
            elif action != "save" or expected != 0:
                raise BadRequest("Invalid new template request.")
            name, department, role = (
                clean(name, 80, "template name", True),
                clean(department, 160, "department"),
                clean(role, 160, "role"),
            )
            body = managed_letter(body)
            active = list(
                db.execute(
                    "SELECT * FROM templates WHERE owner=? AND archived=0 AND id!=?",
                    (scope, tid or 0),
                )
            )
            if action != "archive":
                if len(active) >= 64:
                    raise Conflict(
                        "Archive a template before adding another (64 active templates per workspace)."
                    )
                for other in active:
                    if name.casefold() == other["name"].casefold():
                        raise Conflict("An active template already uses that name.")
                    if (department or role) and (
                        department.casefold(),
                        role.casefold(),
                    ) == (other["department"].casefold(), other["role"].casefold()):
                        raise Conflict(
                            "That department/role assignment is already in use."
                        )
            version = expected + 1
            if not item:
                if db.execute("SELECT COUNT(*) FROM templates").fetchone()[0] >= 1024:
                    raise ServiceUnavailable(
                        "Template storage is full until older templates expire."
                    )
                tid = db.execute(
                    """INSERT INTO templates(owner,name,department,role,version,touched,expires)
                                  VALUES(?,?,?,?,?,?,?)""",
                    (scope, name, department, role, version, stamp, stamp + self.ttl),
                ).lastrowid
            else:
                db.execute(
                    "UPDATE templates SET name=?,department=?,role=?,version=?,archived=?,touched=?,expires=? WHERE id=?",
                    (
                        name,
                        department,
                        role,
                        version,
                        int(action == "archive"),
                        stamp,
                        stamp + self.ttl,
                        tid,
                    ),
                )
            db.execute(
                "INSERT INTO revisions VALUES(?,?,?,?,?,?,?,?,?)",
                (tid, version, name, department, role, body, now(), actor, action),
            )
            return tid

    def prune(self):
        if self.path.is_file():
            with database(self.path, LIBRARY, write=True) as db:
                db.execute("DELETE FROM templates WHERE expires<?", (time.time(),))


def snapshot(item):
    return {k: item[k] for k in ("id", "version", "name", "department", "role", "body")}
