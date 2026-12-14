from datetime import UTC, date, datetime

from unboxed_mcp.locales import all_senders
from unboxed_mcp.sync import sync

from conftest import ALL_FIXTURES, FakeSource

NOW = datetime(2026, 12, 14, 15, 0, tzinfo=UTC)


def test_sync_end_to_end(store):
    source = FakeSource(ALL_FIXTURES)
    report = sync(source, store, days_back=30, now=NOW)

    assert source.searches == [(date(2026, 11, 14), all_senders())]
    assert report.messages_found == len(ALL_FIXTURES)
    assert (report.parsed, report.unrecognised, report.rejected, report.failed) == (7, 2, 1, 0)
    assert report.orders_touched == [
        "111-0000000-0000001",
        "111-0000000-0000002",
        "111-0000000-0000003",
    ]
    assert store.get_order("111-0000000-0000001")["status"] == "delivered"
    assert store.sync_state("fake") is not None


def test_second_sync_fetches_nothing_new(store):
    sync(FakeSource(ALL_FIXTURES), store, now=NOW)
    again = FakeSource(ALL_FIXTURES)
    report = sync(again, store, now=NOW)
    assert again.fetched == []
    assert report.already_seen == len(ALL_FIXTURES)


def test_reparse_retries_only_unrecognised_and_failed(store):
    sync(FakeSource(ALL_FIXTURES), store, now=NOW)
    again = FakeSource(ALL_FIXTURES)
    sync(again, store, reparse=True, now=NOW)
    assert sorted(again.fetched) == ["fake:lookalike.eml", "fake:promo.eml"]


def test_same_email_through_two_sources_counts_once(store):
    sync(FakeSource(["shipped.eml"]), store, now=NOW)
    other = FakeSource(["shipped.eml"])
    other.messages = {"other:1": other.messages["fake:shipped.eml"]}
    report = sync(other, store, now=NOW)
    assert report.parsed == 0 and report.already_seen == 1


def test_one_broken_message_does_not_stop_the_sync(store):
    source = FakeSource(["shipped.eml"])
    source.messages["fake:broken"] = None  # fetch returns None, parsing raises
    report = sync(source, store, now=NOW)
    assert report.errors == 1
    assert report.parsed == 1
