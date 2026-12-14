"""Optional named workspaces. Legacy sessions keep their original, isolated owner token."""

import hashlib
import hmac
import json
import re
import secrets
from pathlib import Path

from flask import current_app, g, request, session
from werkzeug.exceptions import BadRequest, Conflict, Forbidden, NotFound
from werkzeug.security import check_password_hash, generate_password_hash

from .history import digest
from .hr_store import database, now

ROLES = {"admin", "manager", "reviewer", "reader"}
PERMISSIONS = """
CREATE TABLE changes(id INTEGER PRIMARY KEY, scope TEXT NOT NULL, username TEXT NOT NULL,
 stamp TEXT NOT NULL, previous TEXT NOT NULL, role TEXT NOT NULL, actor TEXT NOT NULL, at TEXT NOT NULL);
CREATE INDEX role_lookup ON changes(scope, username, stamp, id);
"""


def permission_db(*, write=False):
    return database(
        current_app.extensions["jobs"].root / "hr-permissions.sqlite3",
        PERMISSIONS,
        write=write,
    )


def policy_key(account):
    return hashlib.sha256(
        f"{account['workspace']}:{account['role']}:{stamp(account)}".encode()
    ).hexdigest()


def current_role(name, account, db):
    if account["role"] == "admin" or db is None:
        return account["role"], 0
    change = db.execute(
        "SELECT id,role FROM changes WHERE scope=? AND username=? AND stamp=? ORDER BY id DESC LIMIT 1",
        (digest(owner_for(account["workspace"])), name, policy_key(account)),
    ).fetchone()
    return (change["role"], change["id"]) if change else (account["role"], 0)


def members():
    accounts = current_app.extensions["hr_accounts"]
    if g.hr_actor not in accounts:
        return []
    with permission_db() as db:
        return [
            (name, *current_role(name, a, db))
            for name, a in accounts.items()
            if a["workspace"] == accounts[g.hr_actor]["workspace"]
        ]


def change_role(name, new_role, expected):
    require("admin")
    accounts = current_app.extensions["hr_accounts"]
    account = accounts.get(name)
    if not account or account["workspace"] != accounts[g.hr_actor]["workspace"]:
        raise NotFound()
    if account["role"] == "admin" or new_role not in {"manager", "reader", "reviewer"}:
        raise BadRequest(
            "Administrator credentials and workspace membership are operator-managed."
        )
    with permission_db(write=True) as db:
        old, version = current_role(name, account, db)
        if version != expected or new_role == old:
            raise Conflict("Role changed or no new role selected.")
        db.execute(
            "INSERT INTO changes(scope,username,stamp,previous,role,actor,at) VALUES (?,?,?,?,?,?,?)",
            (
                digest(owner_for(account["workspace"])),
                name,
                policy_key(account),
                old,
                new_role,
                g.hr_actor,
                now(),
            ),
        )


def load_accounts(file: str, static: Path) -> dict:
    if not file:
        return {}
    path = Path(file).resolve()
    if path.is_relative_to(static):
        raise ValueError("HR_ACCOUNTS_FILE cannot be in static storage.")
    if path.stat().st_size > 1024**2:
        raise ValueError("HR_ACCOUNTS_FILE exceeds the 1 MiB configuration limit.")
    records = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(records, dict) or not records:
        raise ValueError("HR_ACCOUNTS_FILE must contain a nonempty account mapping.")
    for name, account in records.items():
        if (
            not re.fullmatch(r"[a-z0-9._-]{1,48}", name)
            or not isinstance(account, dict)
            or set(account) != {"workspace", "role", "password_hash"}
            or not all(isinstance(v, str) for v in account.values())
            or account.get("role") not in ROLES
            or not re.fullmatch(r"[a-z0-9_-]{1,48}", account.get("workspace", ""))
            or not account.get("password_hash", "").startswith(("scrypt:", "pbkdf2:"))
            or len(account["password_hash"].split("$")) != 3
        ):
            raise ValueError(
                "Invalid HR account definition. Use a Werkzeug password hash, role and workspace."
            )
    return records


def owner_for(workspace: str) -> str:
    key = current_app.secret_key
    if not key:
        raise RuntimeError("Named workspaces require a signing key.")
    return hmac.new(
        key.encode() if isinstance(key, str) else key,
        ("hr-workspace:" + workspace).encode(),
        hashlib.sha256,
    ).hexdigest()


def establish() -> bool:
    accounts = current_app.extensions["hr_accounts"]
    if accounts:
        name = session.get("hr_user", "")
        account = accounts.get(name)
        if (
            not account
            or not session.get("authenticated")
            or session.get("owner") != owner_for(account["workspace"])
            or session.get("hr_stamp") != stamp(account)
        ):
            if session.get("authenticated"):
                session.clear()
            g.hr_role, g.hr_actor = "guest", "visitor"
            return False
        with permission_db() as db:
            g.hr_role, _ = current_role(name, account, db)
        g.hr_actor = name
        return True
    if session.get("hr_user"):
        session.clear()
    g.hr_role = (
        "manager"
        if current_app.config["ACCESS_PASSWORD"] and session.get("authenticated")
        else "owner"
    )
    g.hr_actor = (
        "workspace operator" if session.get("authenticated") else "session owner"
    )
    return (
        bool(session.get("authenticated")) or not current_app.config["ACCESS_PASSWORD"]
    )


def stamp(account: dict) -> str:
    return hashlib.sha256(account["password_hash"].encode()).hexdigest()


def named_login(name: str, password: str) -> bool:
    account = current_app.extensions["hr_accounts"].get(name)
    if (
        not check_password_hash(
            account["password_hash"] if account else current_app.extensions["hr_dummy"],
            password,
        )
        or not account
    ):
        return False
    session.clear()
    session.permanent = True
    session.update(
        authenticated=True,
        hr_user=name,
        hr_stamp=stamp(account),
        owner=owner_for(account["workspace"]),
        csrf=secrets.token_hex(32),
    )
    return True


def configure(app):
    file = app.config["HR_ACCOUNTS_FILE"]
    accounts = load_accounts(file, Path(app.root_path) / "static")
    app.extensions["hr_accounts"] = accounts
    app.config["HR_NAMED"] = bool(accounts)
    if accounts:
        app.extensions["hr_dummy"] = generate_password_hash(secrets.token_hex(32))


def require(*roles: str):
    if g.hr_role not in roles:
        raise Forbidden("Your workspace role does not permit this operation.")


def enforce_legacy_scope():
    endpoint = request.endpoint or ""
    if endpoint.startswith("hr.") or endpoint in {
        "web.login",
        "web.logout",
        "web.health",
    }:
        return
    if g.hr_role == "reviewer" and endpoint not in {
        "web.home",
        "workspace.resources",
        "workspace.settings",
        "web.sample",
    }:
        raise Forbidden("Assigned records are available in the HR command centre.")
    if (
        g.hr_role in {"reader", "reviewer"}
        and request.method == "POST"
        and endpoint
        not in {
            "workspace.library",
            "workspace.settings",
            "workspace.mark_read",
            "analytics.saved_view",
        }
    ):
        raise Forbidden("Your workspace role cannot modify batches.")
    if g.hr_role == "reader" and endpoint in {"web.new_job", "web.prepare"}:
        raise Forbidden("Use the HR command centre to view records.")
