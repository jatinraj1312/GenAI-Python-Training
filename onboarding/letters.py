import hashlib
import re
from dataclasses import asdict

from .models import FIELDS, Employee, InputError

TEMPLATE_LIMIT = 16_384
TOKEN = re.compile(r"\{\{\s*([a-z_]+)\s*\}\}")


def letter_revision(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def check_template(text: str) -> str:
    text = text.removeprefix("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    if not text.strip():
        raise InputError("Enter a template or restore the default letter.")
    if len(text.encode("utf-8")) > TEMPLATE_LIMIT:
        raise InputError("Keep the UTF-8 template within 16 KiB.")
    if any(ord(c) < 32 and c not in "\t\n" for c in text):
        raise InputError("Upload a plain UTF-8 text template, not binary content.")
    tokens = TOKEN.findall(text)
    residual = TOKEN.sub("", text)
    if "{{" in residual or "}}" in residual or any(t not in FIELDS for t in tokens):
        raise InputError("Unknown or incomplete placeholder. Use the six listed field names inside {{ }}.")
    if len(tokens) > 64:
        raise InputError("Use no more than 64 placeholders per letter.")
    return text


def render_letter(checked_template: str, employee: Employee) -> str:
    values = asdict(employee)
    return TOKEN.sub(lambda match: values[match[1]], checked_template)
