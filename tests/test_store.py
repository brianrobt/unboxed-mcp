from datetime import date

from unboxed_mcp.parsing import parse_message

from conftest import load


def record(store, *names):
    for name in names:
        store.record(f"test:{name}", parse_message(load(name)))


def test_full_lifecycle(store):
    record(store, "order_confirmation.eml", "shipped.eml", "out_for_delivery.eml", "delivered.eml")
    order = store.get_order("111-0000000-0000001")
    assert order["status"] == "delivered"
    assert order["total_amount"] == 69.47
    assert [i["title"] for i in order["items"]] == [
        "Kids Inline Skates, Adjustable Size, Purple",
        "Knee and Elbow Pads Set for Kids",
    ]
    # The delivered email has no tracking number but lands on the same shipment.
    assert len(order["shipments"]) == 1
    shipment = order["shipments"][0]
    assert shipment["tracking_number"] == "1Z999AA10123456784"
    assert shipment["status"] == "delivered"
    assert shipment["delivered_at"].startswith("2026-12-10")
    assert [e["kind"] for e in order["events"]] == [
        "ordered",
        "shipped",
        "out_for_delivery",
        "delivered",
    ]


def test_out_of_order_emails_never_move_status_backwards(store):
    record(store, "delivered.eml", "shipped.eml", "order_confirmation.eml")
    order = store.get_order("111-0000000-0000001")
    assert order["status"] == "delivered"
    assert all(s["status"] == "delivered" for s in order["shipments"])
    # Confirmation arriving last still fills in the details.
    assert order["total_amount"] == 69.47
    assert len(order["items"]) == 2


def test_recording_twice_is_idempotent(store):
    record(store, "order_confirmation.eml", "shipped.eml")
    record(store, "order_confirmation.eml", "shipped.eml")
    order = store.get_order("111-0000000-0000001")
    assert len(order["events"]) == 2
    assert len(order["items"]) == 2
    assert len(order["shipments"]) == 1


def test_cancelled_overrides(store):
    record(store, "order_confirmation_legacy.eml", "cancelled.eml")
    assert store.get_order("111-0000000-0000002")["status"] == "cancelled"
    assert store.list_orders(status="cancelled")[0]["order_id"] == "111-0000000-0000002"


def test_shipping_mail_alone_creates_an_order(store):
    record(store, "shipped_json_ld.eml")
    order = store.get_order("111-0000000-0000003")
    assert order["status"] == "shipped"
    assert order["items"][0]["title"] == "Picture Book Set"


def test_list_search_and_upcoming(store):
    record(
        store,
        "order_confirmation.eml",
        "shipped.eml",
        "order_confirmation_legacy.eml",
        "shipped_json_ld.eml",
    )
    # Order 3 is known only from shipping mail, so it sorts by when it was first seen.
    assert [o["order_id"] for o in store.list_orders()] == [
        "111-0000000-0000003",
        "111-0000000-0000001",
        "111-0000000-0000002",
    ]
    assert [o["order_id"] for o in store.list_orders(since=date(2026, 12, 5))] == [
        "111-0000000-0000003",
        "111-0000000-0000001",
    ]
    assert [o["order_id"] for o in store.list_orders(until=date(2026, 12, 1))] == [
        "111-0000000-0000002"
    ]
    assert [o["order_id"] for o in store.search_orders("skates")] == ["111-0000000-0000001"]
    assert store.search_orders("111-0000000-0000002")[0]["status"] == "ordered"

    upcoming = store.upcoming_deliveries(date(2026, 12, 9), days=7)
    ids = [d["order_id"] for d in upcoming]
    assert ids == ["111-0000000-0000001", "111-0000000-0000002", "111-0000000-0000003"]
    assert upcoming[0]["carrier"] == "UPS"


def test_messages_and_counts(store):
    record(store, "order_confirmation.eml", "promo.eml", "spoofed.eml")
    counts = store.message_counts()
    assert counts["messages_by_status"] == {"parsed": 1, "unrecognised": 1, "rejected": 1}
    assert counts["orders"] == 1


def test_database_file_is_owner_only(tmp_path):
    from unboxed_mcp.store import OrderStore

    path = tmp_path / "sub" / "orders.db"
    OrderStore(path).close()
    assert oct(path.stat().st_mode & 0o777) == "0o600"
