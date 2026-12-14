import asyncio
import json
from datetime import UTC, datetime

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from unboxed_mcp.config import Settings
from unboxed_mcp.server import build_server

from conftest import ALL_FIXTURES, FakeSource

NOW = datetime(2026, 12, 9, 15, 0, tzinfo=UTC)


@pytest.fixture
def setup(store, tmp_path):
    settings = Settings.from_env(
        {"UNBOXED_DB_PATH": str(tmp_path / "unused.db"), "UNBOXED_AUTO_SYNC_MINUTES": "0"}
    )
    settings.source = "fake"
    sources = []

    def factory():
        sources.append(FakeSource(ALL_FIXTURES))
        return sources[-1]

    server = build_server(settings, store=store, source_factory=factory, clock=lambda: NOW)
    return server, sources


def call(server, name, args=None):
    try:
        result = asyncio.run(server.call_tool(name, args or {}))
    except ToolError as exc:
        return {"error": str(exc)}
    assert not result.is_error
    return json.loads(result.content[0].text)


def test_tool_list_and_annotations(setup):
    server, _ = setup
    tools = {t.name: t for t in asyncio.run(server.list_tools())}
    assert set(tools) == {
        "sync_mail",
        "list_orders",
        "get_order",
        "search_orders",
        "get_tracking",
        "upcoming_deliveries",
        "get_sync_status",
    }
    assert all(t.annotations.read_only_hint for t in tools.values())


def test_sync_then_query(setup):
    server, sources = setup
    report = call(server, "sync_mail", {"days_back": 30})
    assert report["parsed"] == 7
    assert sources[0].closed

    order = call(server, "get_order", {"order_id": "111-0000000-0000001"})["order"]
    assert order["status"] == "delivered"

    tracking = call(server, "get_tracking", {"order_id": "111-0000000-0000001"})
    assert tracking["shipments"][0]["carrier"] == "UPS"

    found = call(server, "search_orders", {"query": "stroller"})["orders"]
    assert found[0]["status"] == "cancelled"

    delivered = call(server, "list_orders", {"status": "delivered"})
    assert [o["order_id"] for o in delivered["orders"]] == ["111-0000000-0000001"]
    assert delivered["last_synced_at"]

    status = call(server, "get_sync_status")
    assert status["messages_by_status"]["rejected"] == 1


def test_upcoming_deliveries_uses_today(setup):
    server, _ = setup
    call(server, "sync_mail")
    upcoming = call(server, "upcoming_deliveries", {"days": 7})
    assert upcoming["today"] == "2026-12-09"
    # Order 1 was delivered on Dec 10 in the fixtures, so only order 3 is still coming.
    assert [d["order_id"] for d in upcoming["deliveries"]] == ["111-0000000-0000003"]


@pytest.mark.parametrize(
    ("tool", "args"),
    [
        ("get_order", {"order_id": "not-an-order"}),
        ("list_orders", {"status": "lost"}),
        ("list_orders", {"since": "last week"}),
        ("sync_mail", {"days_back": 0}),
    ],
)
def test_bad_inputs_are_errors(setup, tool, args):
    server, _ = setup
    result = call(server, tool, args)
    assert "error" in result
    assert type(result) is dict


def test_sync_failure_is_reported_not_crashed(store, tmp_path):
    settings = Settings.from_env(
        {"UNBOXED_DB_PATH": str(tmp_path / "u.db"), "UNBOXED_AUTO_SYNC_MINUTES": "0"}
    )
    settings.source = "fake"

    class Broken(FakeSource):
        def search(self, since, senders):
            raise ConnectionRefusedError("127.0.0.1:1143")

    server = build_server(
        settings, store=store, source_factory=lambda: Broken([]), clock=lambda: NOW
    )
    assert "Mail sync failed: ConnectionRefusedError" in call(server, "sync_mail")["error"]


def test_no_source_configured(store, tmp_path):
    settings = Settings.from_env({"UNBOXED_DB_PATH": str(tmp_path / "u.db")})
    server = build_server(settings, store=store)
    assert "No mail source configured" in call(server, "sync_mail")["error"]
    # Reads still answer from the store, and auto-sync stays off with no source.
    assert call(server, "list_orders")["orders"] == []


def test_resources(setup):
    server, _ = setup
    call(server, "sync_mail")
    recent = list(asyncio.run(server.read_resource("unboxed://orders/recent")))
    assert len(json.loads(recent[0].content)) == 3
    one = list(asyncio.run(server.read_resource("unboxed://orders/111-0000000-0000003")))
    assert json.loads(one[0].content)["shipments"][0]["tracking_number"] == "TBA000000000001"
