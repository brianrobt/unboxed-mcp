"""Plain data types shared by the parsers, the store and the server."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from enum import StrEnum


class MessageKind(StrEnum):
    ORDER_CONFIRMATION = "ordered"
    SHIPPED = "shipped"
    OUT_FOR_DELIVERY = "out_for_delivery"
    DELIVERED = "delivered"
    CANCELLED = "cancelled"


class ParseStatus(StrEnum):
    PARSED = "parsed"
    UNRECOGNISED = "unrecognised"  # not an order email we know (promo, unknown format)
    REJECTED = "rejected"  # looked like Amazon but failed the sender checks
    FAILED = "failed"  # recognised kind, but no order ID could be extracted


# Order of progress. Cancelled is handled separately: it overrides everything.
STATUS_RANK: dict[str, int] = {
    MessageKind.ORDER_CONFIRMATION: 0,
    MessageKind.SHIPPED: 1,
    MessageKind.OUT_FOR_DELIVERY: 2,
    MessageKind.DELIVERED: 3,
}


@dataclass
class ParsedItem:
    title: str
    quantity: int = 1
    price: float | None = None


@dataclass
class ParsedEmail:
    """Everything one email tells us. A single email can cover several orders."""

    kind: MessageKind
    order_ids: list[str]
    marketplace: str
    received_at: datetime
    items: list[ParsedItem] = field(default_factory=list)
    total: float | None = None
    currency: str | None = None
    carrier: str | None = None
    tracking_number: str | None = None
    expected_start: date | None = None
    expected_end: date | None = None
    delivered_at: datetime | None = None


@dataclass
class ParseResult:
    status: ParseStatus
    reason: str
    message_id: str | None = None  # RFC 5322 Message-ID header, when present
    received_at: datetime | None = None
    email: ParsedEmail | None = None
