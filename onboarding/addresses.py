import re

LOCAL = re.compile(
    r"[A-Za-z0-9!#$%&'*+/=?^_`{|}~-]+(?:\.[A-Za-z0-9!#$%&'*+/=?^_`{|}~-]+)*"
)
LABEL = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?")


def valid_domain(domain: str) -> bool:
    parts = domain.split(".")
    return (
        len(domain) <= 253
        and len(parts) >= 2
        and all(LABEL.fullmatch(p) for p in parts)
    )


def valid_address(text: str) -> bool:
    local, sep, domain = text.partition("@")
    return bool(
        sep
        and len(text) <= 254
        and len(local) <= 64
        and LOCAL.fullmatch(local)
        and valid_domain(domain)
    )
