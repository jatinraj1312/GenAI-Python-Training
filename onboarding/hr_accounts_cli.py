"""Provision a named workspace credential on the host without putting passwords on the command line."""

import argparse
import getpass
import json
import os
import re
from pathlib import Path

from werkzeug.security import generate_password_hash

from .hr_access import load_accounts


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--file", required=True, type=Path)
    p.add_argument("--user", required=True)
    p.add_argument("--workspace", required=True)
    p.add_argument(
        "--role", choices=("admin", "manager", "reviewer", "reader"), required=True
    )
    p.add_argument(
        "--update",
        action="store_true",
        help="Replace an existing password and base policy explicitly",
    )
    args = p.parse_args()
    path = args.file.resolve()
    if path.is_relative_to(
        Path(__file__).resolve().parents[1] / "onboarding" / "static"
    ):
        p.error("Never use a public/static path for credentials.")
    if not re.fullmatch(r"[a-z0-9._-]{1,48}", args.user) or not re.fullmatch(
        r"[a-z0-9_-]{1,48}", args.workspace
    ):
        p.error("Use a short lowercase username and workspace identifier.")
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".new")
    with os.fdopen(
        os.open(temp, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600),
        "w",
        encoding="utf-8",
    ) as file:
        try:
            accounts = (
                load_accounts(str(path), Path(__file__).resolve().parent / "static")
                if path.is_file()
                else {}
            )
            if (args.user in accounts) != args.update:
                p.error(
                    "For existing accounts specify --update; for new accounts omit it."
                )
            secret = getpass.getpass("New password (at least 12 characters): ")
            if len(secret) < 12 or secret != getpass.getpass("Repeat password: "):
                p.error("Password too short or entries do not match.")
            accounts[args.user] = {
                "workspace": args.workspace,
                "role": args.role,
                "password_hash": generate_password_hash(secret),
            }
            json.dump(accounts, file, indent=2)
            file.close()
            temp.replace(path)
        finally:
            file.close()
            temp.unlink(missing_ok=True)
    print(
        "Account saved. Restrict filesystem access and restart the application to load the configuration."
    )


if __name__ == "__main__":
    main()
