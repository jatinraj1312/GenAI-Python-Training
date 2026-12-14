"""Transport policy and one-recipient SMTP submission. Never infer inbox delivery."""

import os
import smtplib
import ssl
from contextlib import contextmanager
from dataclasses import dataclass, field
from email import policy
from email.message import EmailMessage
from email.utils import formataddr, formatdate
from pathlib import Path

from jinja2 import Environment, TemplateError

from .addresses import valid_address, valid_domain
from .generation import SERVER_LOG, document_path
from .letters import render_letter
from .models import Row

DEFAULTS = {
    "EMAIL_ENABLED": "false",
    "EMAIL_DRY_RUN": "true",
    "SMTP_HOST": "",
    "SMTP_PORT": "587",
    "SMTP_SECURITY": "starttls",
    "SMTP_USERNAME": "",
    "SMTP_PASSWORD": "",
    "SENDER_EMAIL": "",
    "SENDER_NAME": "People Operations",
    "EMAIL_ALLOWED_DOMAINS": "",
    "EMAIL_ATTACHMENT_LIMIT": "1048576",
}


def mail_environment() -> dict:
    return {k: os.getenv(k, v) for k, v in DEFAULTS.items()}


@dataclass(frozen=True)
class MailSettings:
    enabled: bool
    dry: bool
    host: str
    port: int
    security: str
    username: str = field(repr=False)
    password: str = field(repr=False)
    sender: str
    name: str
    domains: frozenset[str]
    limit: int
    problem: str

    @classmethod
    def load(cls, cfg: dict) -> "MailSettings":
        flags = [str(cfg[k]).lower() for k in ("EMAIL_ENABLED", "EMAIL_DRY_RUN")]
        enabled, dry = (flags[0] == "true", flags[1] != "false")
        problem = ""
        if any(v not in {"true", "false"} for v in flags):
            problem = "EMAIL_ENABLED and EMAIL_DRY_RUN must be true or false."
        try:
            port, limit = int(cfg["SMTP_PORT"]), int(cfg["EMAIL_ATTACHMENT_LIMIT"])
        except (ValueError, TypeError):
            port, limit = 0, 0
        sender = cfg["SENDER_EMAIL"].strip() or (
            "onboarding@example.invalid" if dry else ""
        )
        host, security = cfg["SMTP_HOST"].strip(), cfg["SMTP_SECURITY"].lower()
        domains = frozenset(
            d.strip().lower()
            for d in cfg["EMAIL_ALLOWED_DOMAINS"].split(",")
            if d.strip()
        )
        name = cfg["SENDER_NAME"].strip()
        if not problem and enabled:
            if not valid_address(sender) or not name or not name.isprintable():
                problem = "Set a valid SENDER_EMAIL and single-line SENDER_NAME."
            elif not 1 <= limit <= 10 * 1024**2:
                problem = "EMAIL_ATTACHMENT_LIMIT must be 1 to 10485760 bytes."
            elif not all(valid_domain(d) for d in domains):
                problem = "Use exact recipient domains, without wildcards, in EMAIL_ALLOWED_DOMAINS."
            elif not dry:
                if not (cfg["ACCESS_PASSWORD"] or cfg.get("HR_NAMED")) or not domains:
                    problem = "Live sending requires a protected workspace and explicit EMAIL_ALLOWED_DOMAINS."
                elif not host or not 1 <= port <= 65535:
                    problem = "Configure SMTP_HOST and a valid SMTP_PORT."
                elif security == "loopback":
                    if (
                        host not in {"127.0.0.1", "::1"}
                        or cfg["SMTP_USERNAME"]
                        or cfg["SMTP_PASSWORD"]
                    ):
                        problem = "Loopback capture requires a loopback IP and no SMTP credentials."
                elif (
                    security not in {"starttls", "ssl"}
                    or not cfg["SMTP_USERNAME"]
                    or not cfg["SMTP_PASSWORD"]
                ):
                    problem = (
                        "Configure TLS (starttls or ssl) and both SMTP credentials."
                    )
        return cls(
            enabled,
            dry,
            host,
            port,
            security,
            cfg["SMTP_USERNAME"],
            cfg["SMTP_PASSWORD"],
            sender,
            name,
            domains,
            limit,
            problem,
        )

    @property
    def mode(self) -> str:
        return "simulation" if self.dry else "smtp"

    def public(self) -> dict:
        return {
            "enabled": self.enabled,
            "dry": self.dry,
            "mode": self.mode,
            "problem": self.problem,
        }

    def allows(self, address: str) -> bool:
        return valid_address(address) and (
            not self.domains
            and self.dry
            or address.rsplit("@", 1)[1].lower() in self.domains
        )


class MailFailure(Exception):
    def __init__(self, reason: str, uncertain: bool = False):
        super().__init__(reason)
        self.uncertain = uncertain


@contextmanager
def connection(cfg: MailSettings):
    client = None
    try:
        if cfg.security == "ssl":
            client = smtplib.SMTP_SSL(
                cfg.host, cfg.port, timeout=8, context=ssl.create_default_context()
            )
        else:
            client = smtplib.SMTP(cfg.host, cfg.port, timeout=8)
            if cfg.security == "starttls":
                client.starttls(context=ssl.create_default_context())
        if cfg.security != "loopback":
            client.login(cfg.username, cfg.password)
        yield client
    except smtplib.SMTPAuthenticationError:
        raise MailFailure(
            "SMTP authentication was rejected. Check the operator configuration."
        ) from None
    except (OSError, smtplib.SMTPException, UnicodeError):
        raise MailFailure(
            "SMTP connection, TLS or envelope failed before acceptance."
        ) from None
    finally:
        if client is not None:
            try:
                client.close()
            except OSError:
                # The DATA reply (or its absence), not a later socket-close error, determines retry safety.
                SERVER_LOG.warning("SMTP connection cleanup failed after transaction")


def build_message(
    cfg: MailSettings,
    templates: Environment,
    job: Path,
    message_id: str,
    row: Row,
    template: str,
    manifest_path: str,
) -> EmailMessage:
    employee = row.employee()
    expected = document_path(row.number, employee)
    root = job / "published"
    path = root / expected
    if (
        manifest_path != expected.as_posix()
        or path.suffix != ".txt"
        or path.resolve() != path
        or not path.is_file()
    ):
        raise MailFailure(
            "The employee's published text document is unavailable or mismatched."
        )
    if not cfg.allows(row.recipient):
        raise MailFailure(
            "The recipient is not permitted by the current sending policy."
        )
    try:
        with path.open("rb") as file:
            content = file.read(cfg.limit + 1)
        if len(content) > cfg.limit:
            raise MailFailure("Attachment exceeds the configured size limit.")
        if content != render_letter(template, employee).encode("utf-8"):
            raise MailFailure(
                "The published letter no longer matches the validated employee."
            )
        msg = EmailMessage(policy=policy.SMTP)
        msg["From"] = formataddr((cfg.name, cfg.sender))
        msg["To"] = row.recipient
        msg["Subject"] = "Your onboarding details"
        msg["Date"] = formatdate(localtime=False)
        msg["Message-ID"] = message_id
        context = {"employee": employee, "sender_name": cfg.name}
        msg.set_content(templates.get_template("mail/welcome.txt").render(context))
        msg.add_alternative(
            templates.get_template("mail/welcome.html").render(context), subtype="html"
        )
        msg.add_attachment(
            content, maintype="text", subtype="plain", filename=path.name
        )
        return msg
    except (OSError, TemplateError, ValueError):
        raise MailFailure(
            "The email template or employee attachment could not be prepared."
        ) from None


def submit_message(cfg: MailSettings, message: EmailMessage, recipient: str) -> None:
    wire = message.as_bytes()
    with connection(cfg) as smtp:
        smtp.ehlo_or_helo_if_needed()
        if smtp.mail(cfg.sender)[0] != 250 or smtp.rcpt(recipient)[0] not in {250, 251}:
            raise MailFailure("The SMTP server refused the sender or recipient.")
        try:
            reply, _ = smtp.data(wire)
        except smtplib.SMTPDataError:
            raise MailFailure(
                "The SMTP server explicitly rejected the message."
            ) from None
        except (OSError, smtplib.SMTPException):
            raise MailFailure(
                "Connection lost during submission. Check provider logs before any resend.",
                True,
            ) from None
        if reply != 250:
            raise MailFailure("The SMTP server did not accept the message.")
