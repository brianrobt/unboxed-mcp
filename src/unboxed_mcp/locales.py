"""Locale packs: everything marketplace-specific lives here as data, not code.

Adding a marketplace should mean adding a pack plus fixtures, not new parser logic.
The en_US patterns below are modelled on Amazon's US emails as commonly seen and
must be checked against real, redacted samples before the first release.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from .models import MessageKind


@dataclass(frozen=True)
class LocalePack:
    marketplace: str
    domains: tuple[str, ...]
    # Sender addresses used for the mailbox search. Kept narrow on purpose.
    senders: tuple[str, ...]
    # Checked in order; the first match wins.
    subject_patterns: tuple[tuple[MessageKind, re.Pattern[str]], ...]
    currency: str
    currency_symbol: str
    month_names: tuple[str, ...]

    def owns_domain(self, domain: str) -> bool:
        domain = domain.lower()
        return any(domain == d or domain.endswith("." + d) for d in self.domains)


_I = re.IGNORECASE

EN_US = LocalePack(
    marketplace="amazon.com",
    domains=("amazon.com",),
    senders=(
        "auto-confirm@amazon.com",
        "shipment-tracking@amazon.com",
        "order-update@amazon.com",
    ),
    subject_patterns=(
        (
            MessageKind.CANCELLED,
            re.compile(r"^(?:Canceled|Cancelled|Your .*order .*has been cancel)", _I),
        ),
        (MessageKind.OUT_FOR_DELIVERY, re.compile(r"^Out for delivery\b", _I)),
        (
            MessageKind.DELIVERED,
            re.compile(r"^(?:Delivered\b|Your package has been delivered)", _I),
        ),
        (
            MessageKind.SHIPPED,
            re.compile(r"^(?:Shipped\b|Your Amazon\.com order .*has shipped)", _I),
        ),
        (
            MessageKind.ORDER_CONFIRMATION,
            re.compile(r"^(?:Ordered\b|Your Amazon\.com order\b)", _I),
        ),
    ),
    currency="USD",
    currency_symbol="$",
    month_names=(
        "january",
        "february",
        "march",
        "april",
        "may",
        "june",
        "july",
        "august",
        "september",
        "october",
        "november",
        "december",
    ),
)

LOCALE_PACKS: tuple[LocalePack, ...] = (EN_US,)


def all_senders() -> list[str]:
    return [s for pack in LOCALE_PACKS for s in pack.senders]


def pack_for_domain(domain: str) -> LocalePack | None:
    for pack in LOCALE_PACKS:
        if pack.owns_domain(domain):
            return pack
    return None
