"""Extract order facts from one Amazon email.

Parsing is layered from the most stable signal to the least:
1. sender and subject (classify.py),
2. schema.org JSON-LD, when the message carries it,
3. text patterns on the HTML body converted to plain text.
Every outcome is returned as a ParseResult so the sync engine can count misses.
"""

from __future__ import annotations

import json
import re
from contextlib import suppress
from datetime import UTC, date, datetime, timedelta
from email import policy
from email.message import EmailMessage
from email.parser import BytesParser
from email.utils import parsedate_to_datetime
from typing import Any

from ..locales import LocalePack, pack_for_domain
from ..models import MessageKind, ParsedEmail, ParsedItem, ParseResult, ParseStatus
from .classify import check_sender, classify_subject, sender_domain
from .html_text import html_to_text, normalise_text

ORDER_ID = re.compile(r"\b(\d{3}-\d{7}-\d{7})\b")
TRACKING = re.compile(r"Tracking (?:ID|number|#)\s*:?\s*([A-Z0-9]{8,40})\b", re.IGNORECASE)
CARRIER = re.compile(
    r"\b(?:Carrier|Shipped with|Shipped by|Delivered by)\s*:?\s*"
    r"(UPS|USPS|FedEx|DHL|Amazon Logistics|Amazon|OnTrac|LaserShip|Veho)\b",
    re.IGNORECASE,
)
QUANTITY = re.compile(r"^(?:Quantity|Qty)\s*:?\s*(\d+)$", re.IGNORECASE)
ARRIVAL = re.compile(
    r"^(?:Arriving|Estimated delivery|Expected delivery|Expected by|Now arriving)\s*:?\s*(.+)$",
    re.IGNORECASE,
)
DELIVERED_LINE = re.compile(r"^Delivered\s*:?\s*(.+)$", re.IGNORECASE)
SUBJECT_TITLE = re.compile(r'"(.+?)(?:\.\.\.|…)?"(?:\s+and\s+\d+\s+more\s+items?)?', re.IGNORECASE)
CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f-\x9f​-‏‪-‮⁠-⁯]")
MAX_TITLE = 200

_CARRIER_NAMES = {
    "ups": "UPS",
    "usps": "USPS",
    "fedex": "FedEx",
    "dhl": "DHL",
    "amazon": "Amazon Logistics",
    "amazon logistics": "Amazon Logistics",
    "ontrac": "OnTrac",
    "lasership": "LaserShip",
    "veho": "Veho",
}


def clean_text(value: str, limit: int = MAX_TITLE) -> str:
    """Strip control and direction-changing characters and cap the length.

    Email text is written by whoever sent it, so anything that reaches the
    model goes through here first.
    """
    value = CONTROL_CHARS.sub("", value)
    value = " ".join(value.split())
    return value if len(value) <= limit else value[: limit - 1].rstrip() + "…"


def parse_message(raw: bytes, *, now: datetime | None = None) -> ParseResult:
    msg: EmailMessage = BytesParser(policy=policy.default).parsebytes(raw)  # type: ignore[assignment]
    message_id = str(msg.get("Message-ID", "")).strip() or None
    received_at = _message_date(msg) or (now or datetime.now(UTC))
    base = {"message_id": message_id, "received_at": received_at}

    pack, reason = check_sender(msg)
    if pack is None:
        status = (
            ParseStatus.REJECTED
            if pack_for_domain(sender_domain(msg))
            else ParseStatus.UNRECOGNISED
        )
        return ParseResult(status, reason, **base)

    subject = str(msg.get("Subject", ""))
    kind = classify_subject(subject, pack)
    if kind is None:
        return ParseResult(
            ParseStatus.UNRECOGNISED, "subject does not match a known order email", **base
        )

    text, json_ld = _body_text(msg)
    structured = _from_json_ld(json_ld)

    order_ids = _unique(structured.get("order_ids", []) + ORDER_ID.findall(subject + "\n" + text))
    if not order_ids:
        return ParseResult(ParseStatus.FAILED, f"{kind} email without an order ID", **base)

    parsed = ParsedEmail(
        kind=kind,
        order_ids=order_ids,
        marketplace=pack.marketplace,
        received_at=received_at,
    )
    lines = text.split("\n")
    ref = received_at.date()

    if kind is MessageKind.ORDER_CONFIRMATION:
        parsed.items = _items(lines, pack) or _subject_items(subject)
        parsed.total = _total(text, pack)
        parsed.currency = pack.currency if parsed.total is not None else None

    if kind in (MessageKind.ORDER_CONFIRMATION, MessageKind.SHIPPED, MessageKind.OUT_FOR_DELIVERY):
        parsed.expected_start, parsed.expected_end = _arrival(lines, pack, ref)
        if structured.get("expected_end") and not parsed.expected_end:
            parsed.expected_end = structured["expected_end"]
            parsed.expected_start = parsed.expected_start or parsed.expected_end

    if kind in (MessageKind.SHIPPED, MessageKind.OUT_FOR_DELIVERY, MessageKind.DELIVERED):
        tracking = structured.get("tracking_number") or _first(TRACKING, text)
        parsed.tracking_number = tracking.upper() if tracking else None
        parsed.carrier = structured.get("carrier") or _carrier(text, parsed.tracking_number)
        if not parsed.items:
            parsed.items = _subject_items(subject)

    if kind is MessageKind.DELIVERED:
        parsed.delivered_at = _delivered_at(lines, pack, received_at)

    return ParseResult(ParseStatus.PARSED, f"parsed {kind}", email=parsed, **base)


# --- body -------------------------------------------------------------------


def _message_date(msg: EmailMessage) -> datetime | None:
    value = msg.get("Date")
    if not value:
        return None
    try:
        parsed = parsedate_to_datetime(str(value))
    except (TypeError, ValueError):
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _body_text(msg: EmailMessage) -> tuple[str, list[str]]:
    html_part = msg.get_body(preferencelist=("html",))
    if html_part is not None:
        return html_to_text(html_part.get_content())
    text_part = msg.get_body(preferencelist=("plain",))
    if text_part is not None:
        return normalise_text(text_part.get_content()), []
    return "", []


def _from_json_ld(blocks: list[str]) -> dict[str, Any]:
    """Read schema.org Order / ParcelDelivery markup if the email carries any."""
    found: dict[str, Any] = {"order_ids": []}
    for block in blocks:
        try:
            data = json.loads(block)
        except ValueError:
            continue
        for node in data if isinstance(data, list) else [data]:
            if not isinstance(node, dict):
                continue
            order = node.get("partOfOrder") if node.get("@type") == "ParcelDelivery" else node
            if isinstance(order, dict) and ORDER_ID.fullmatch(str(order.get("orderNumber", ""))):
                found["order_ids"].append(order["orderNumber"])
            if node.get("@type") == "ParcelDelivery":
                if node.get("trackingNumber"):
                    found["tracking_number"] = str(node["trackingNumber"])
                carrier = node.get("carrier") or {}
                if isinstance(carrier, dict) and carrier.get("name"):
                    found["carrier"] = _normalise_carrier(str(carrier["name"]))
                until = node.get("expectedArrivalUntil")
                if until:
                    with suppress(ValueError):
                        found["expected_end"] = date.fromisoformat(str(until)[:10])
    return found


# --- fields -----------------------------------------------------------------


def _price_pattern(pack: LocalePack) -> re.Pattern[str]:
    return re.compile(rf"^{re.escape(pack.currency_symbol)}\s*([\d,]+\.\d{{2}})$")


def _items(lines: list[str], pack: LocalePack) -> list[ParsedItem]:
    price_re = _price_pattern(pack)
    items: list[ParsedItem] = []
    for i, line in enumerate(lines):
        qty = QUANTITY.match(line)
        if not qty:
            continue
        title = None
        for back in range(i - 1, max(i - 4, -1), -1):
            candidate = lines[back]
            if _looks_like_title(candidate, price_re):
                title = candidate
                break
        if not title:
            continue
        price = None
        for ahead in lines[i + 1 : i + 3]:
            match = price_re.match(ahead)
            if match:
                price = float(match.group(1).replace(",", ""))
                break
        items.append(ParsedItem(clean_text(title), int(qty.group(1)), price))
    return items


def _looks_like_title(line: str, price_re: re.Pattern[str]) -> bool:
    if len(line) < 3 or price_re.match(line) or QUANTITY.match(line) or ORDER_ID.search(line):
        return False
    return not re.match(r"^(?:Arriving|Order|Sold by|Ship to|Total)\b", line, re.IGNORECASE)


def _subject_items(subject: str) -> list[ParsedItem]:
    match = SUBJECT_TITLE.search(subject)
    return [ParsedItem(clean_text(match.group(1)))] if match else []


def _total(text: str, pack: LocalePack) -> float | None:
    symbol = re.escape(pack.currency_symbol)
    for label in (r"Order Total", r"Grand Total", r"\bTotal"):
        match = re.search(rf"{label}\s*:?\s*{symbol}\s*([\d,]+\.\d{{2}})", text, re.IGNORECASE)
        if match:
            return float(match.group(1).replace(",", ""))
    return None


def _carrier(text: str, tracking: str | None) -> str | None:
    match = CARRIER.search(text)
    if match:
        return _normalise_carrier(match.group(1))
    if tracking:
        if tracking.startswith("1Z"):
            return "UPS"
        if tracking.startswith("TBA"):
            return "Amazon Logistics"
        if re.fullmatch(r"9[2-5]\d{18,24}", tracking):
            return "USPS"
    return None


def _normalise_carrier(name: str) -> str:
    return _CARRIER_NAMES.get(name.strip().lower(), name.strip())


def _arrival(lines: list[str], pack: LocalePack, ref: date) -> tuple[date | None, date | None]:
    for line in lines:
        match = ARRIVAL.match(line)
        if match:
            dates = parse_date_phrase(match.group(1), pack, ref)
            if dates:
                return dates[0], dates[-1]
    return None, None


def _delivered_at(lines: list[str], pack: LocalePack, received_at: datetime) -> datetime:
    for line in lines:
        match = DELIVERED_LINE.match(line)
        if match:
            dates = parse_date_phrase(match.group(1), pack, received_at.date())
            if dates and dates[0] != received_at.date():
                return datetime.combine(dates[0], datetime.min.time(), tzinfo=received_at.tzinfo)
            if dates:
                return received_at
    return received_at


def parse_date_phrase(phrase: str, pack: LocalePack, ref: date) -> list[date]:
    """Dates mentioned in a phrase like 'Thursday, December 17 - Saturday, December 19'.

    Amazon usually leaves out the year, so it is inferred from the email's own
    date: a month-day more than 60 days before the email belongs to next year.
    """
    lowered = phrase.lower()
    if lowered.startswith("today"):
        return [ref]
    if lowered.startswith("tomorrow"):
        return [ref + timedelta(days=1)]
    months = "|".join(m[:3] for m in pack.month_names)
    found: list[date] = []
    for match in re.finditer(rf"\b({months})[a-z]*\.?\s+(\d{{1,2}})(?:,?\s+(\d{{4}}))?", lowered):
        month = [m[:3] for m in pack.month_names].index(match.group(1)) + 1
        day = int(match.group(2))
        year = int(match.group(3)) if match.group(3) else ref.year
        try:
            candidate = date(year, month, day)
        except ValueError:
            continue
        if not match.group(3) and candidate < ref - timedelta(days=60):
            candidate = candidate.replace(year=year + 1)
        found.append(candidate)
    return found


# --- helpers ----------------------------------------------------------------


def _first(pattern: re.Pattern[str], text: str) -> str | None:
    match = pattern.search(text)
    return match.group(1) if match else None


def _unique(values: list[str]) -> list[str]:
    return list(dict.fromkeys(values))
