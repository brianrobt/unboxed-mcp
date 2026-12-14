"""Decide what kind of Amazon email a message is, and whether to trust its sender."""

from __future__ import annotations

import re
from email.message import Message
from email.utils import parseaddr

from ..locales import LocalePack, pack_for_domain
from ..models import MessageKind

_AUTH_PASS = re.compile(
    r"(?:dmarc=pass[^;]*header\.from=(?P<dmarc>[\w.-]+))"
    r"|(?:dkim=pass[^;]*header\.(?:d|i)=@?(?P<dkim>[\w.-]+))",
    re.IGNORECASE,
)


def sender_domain(msg: Message) -> str:
    _, address = parseaddr(str(msg.get("From", "")))
    return address.rpartition("@")[2].lower()


def check_sender(msg: Message) -> tuple[LocalePack | None, str]:
    """Return (locale pack, reason). A None pack means: do not trust this message.

    The From domain must belong to a known Amazon marketplace. When the receiving
    server added Authentication-Results headers, at least one must show DKIM or
    DMARC passing for an Amazon domain; otherwise the message is treated as spoofed.
    """
    domain = sender_domain(msg)
    pack = pack_for_domain(domain)
    if pack is None:
        return None, f"sender domain {domain or '(none)'} is not an Amazon marketplace"

    auth_headers = msg.get_all("Authentication-Results") or []
    if not auth_headers:
        return pack, "no Authentication-Results header; sender domain accepted"
    for header in auth_headers:
        for match in _AUTH_PASS.finditer(str(header)):
            passed_domain = (match.group("dmarc") or match.group("dkim") or "").lower()
            if pack.owns_domain(passed_domain):
                return pack, "sender authenticated"
    return None, "Authentication-Results show no DKIM or DMARC pass for an Amazon domain"


def classify_subject(subject: str, pack: LocalePack) -> MessageKind | None:
    subject = " ".join(subject.split())
    for kind, pattern in pack.subject_patterns:
        if pattern.search(subject):
            return kind
    return None
