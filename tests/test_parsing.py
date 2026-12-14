from datetime import date

import pytest

from unboxed_mcp.locales import EN_US
from unboxed_mcp.models import MessageKind, ParseStatus
from unboxed_mcp.parsing import parse_message
from unboxed_mcp.parsing.amazon import clean_text, parse_date_phrase

from conftest import load


def parsed(name):
    result = parse_message(load(name))
    assert result.status is ParseStatus.PARSED, result.reason
    return result.email


def test_order_confirmation_html():
    email = parsed("order_confirmation.eml")
    assert email.kind is MessageKind.ORDER_CONFIRMATION
    assert email.order_ids == ["111-0000000-0000001"]
    assert [(i.title, i.quantity, i.price) for i in email.items] == [
        ("Kids Inline Skates, Adjustable Size, Purple", 1, 49.99),
        ("Knee and Elbow Pads Set for Kids", 1, 14.99),
    ]
    assert email.total == 69.47 and email.currency == "USD"
    assert email.expected_start == email.expected_end == date(2026, 12, 10)


def test_order_confirmation_legacy_plain_text():
    email = parsed("order_confirmation_legacy.eml")
    assert email.order_ids == ["111-0000000-0000002"]
    assert email.items[0].title == "Doll Stroller for Toddlers, Pink"
    assert email.total == 26.53
    assert email.expected_end == date(2026, 12, 12)


def test_shipped_has_carrier_tracking_and_arrival():
    email = parsed("shipped.eml")
    assert email.kind is MessageKind.SHIPPED
    assert email.carrier == "UPS"
    assert email.tracking_number == "1Z999AA10123456784"
    assert email.expected_end == date(2026, 12, 10)
    assert email.items[0].title == "Kids Inline Skates, Adjustable"  # from the subject


def test_out_for_delivery_today_resolves_to_email_date():
    email = parsed("out_for_delivery.eml")
    assert email.kind is MessageKind.OUT_FOR_DELIVERY
    assert email.expected_start == date(2026, 12, 10)
    assert email.carrier == "UPS"  # inferred from the 1Z tracking number


def test_delivered_uses_email_time():
    email = parsed("delivered.eml")
    assert email.kind is MessageKind.DELIVERED
    assert email.delivered_at.date() == date(2026, 12, 10)
    assert email.tracking_number is None


def test_json_ld_is_read_before_text():
    email = parsed("shipped_json_ld.eml")
    assert email.order_ids == ["111-0000000-0000003"]  # only present in the markup
    assert email.tracking_number == "TBA000000000001"
    assert email.carrier == "Amazon Logistics"
    assert email.expected_end == date(2026, 12, 16)


def test_cancelled():
    email = parsed("cancelled.eml")
    assert email.kind is MessageKind.CANCELLED
    assert email.order_ids == ["111-0000000-0000002"]


@pytest.mark.parametrize(
    ("name", "status"),
    [
        ("spoofed.eml", ParseStatus.REJECTED),
        ("promo.eml", ParseStatus.UNRECOGNISED),
        ("lookalike.eml", ParseStatus.UNRECOGNISED),
    ],
)
def test_untrusted_or_unknown_mail_is_not_parsed(name, status):
    result = parse_message(load(name))
    assert result.status is status
    assert result.email is None


def test_order_email_without_order_id_fails_cleanly():
    raw = (
        b'From: auto-confirm@amazon.com\r\nSubject: Ordered: "Thing"\r\n'
        b"Date: Mon, 07 Dec 2026 09:15:00 +0000\r\n\r\nThanks!\r\n"
    )
    result = parse_message(raw)
    assert result.status is ParseStatus.FAILED


@pytest.mark.parametrize(
    ("phrase", "ref", "expected"),
    [
        ("Thursday, December 10", date(2026, 12, 7), [date(2026, 12, 10)]),
        ("Jan 3 - Jan 5", date(2026, 12, 28), [date(2027, 1, 3), date(2027, 1, 5)]),
        ("December 12, 2026", date(2026, 12, 1), [date(2026, 12, 12)]),
        ("tomorrow by 10 PM", date(2026, 12, 9), [date(2026, 12, 10)]),
        ("soon", date(2026, 12, 9), []),
    ],
)
def test_date_phrases(phrase, ref, expected):
    assert parse_date_phrase(phrase, EN_US, ref) == expected


def test_clean_text_strips_control_characters_and_caps_length():
    assert clean_text("a‮b\x00c") == "abc"
    assert len(clean_text("x" * 500)) == 200
