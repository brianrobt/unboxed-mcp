import base64
from datetime import date

from unboxed_mcp.sources.gmail import SCOPES, GmailSource, build_query

from conftest import load


class _Call:
    def __init__(self, value):
        self.value = value

    def execute(self):
        return self.value


class FakeMessages:
    def __init__(self):
        self.list_calls = []
        self.raw = {"a1": load("shipped.eml"), "a2": load("delivered.eml")}

    def list(self, userId, q, pageToken=None, maxResults=None):
        self.list_calls.append((userId, q, pageToken))
        if pageToken is None:
            return _Call({"messages": [{"id": "a1"}], "nextPageToken": "p2"})
        return _Call({"messages": [{"id": "a2"}]})

    def get(self, userId, id, format):
        assert format == "raw"
        encoded = base64.urlsafe_b64encode(self.raw[id]).decode().rstrip("=")
        return _Call({"id": id, "raw": encoded})


class FakeService:
    def __init__(self):
        self.msgs = FakeMessages()

    def users(self):
        return self

    def messages(self):
        return self.msgs


def test_scope_is_read_only():
    assert SCOPES == ["https://www.googleapis.com/auth/gmail.readonly"]


def test_query_is_narrow():
    q = build_query(date(2026, 12, 1), ["auto-confirm@amazon.com", "shipment-tracking@amazon.com"])
    assert q == "from:(auto-confirm@amazon.com OR shipment-tracking@amazon.com) after:2026/11/30"


def test_search_pages_and_fetch_decodes(tmp_path):
    service = FakeService()
    source = GmailSource(tmp_path / "token.json", service=service)
    ids = source.search(date(2026, 12, 1), ["shipment-tracking@amazon.com"])
    assert ids == ["gmail:a1", "gmail:a2"]
    assert [c[2] for c in service.msgs.list_calls] == [None, "p2"]
    assert source.fetch("gmail:a1") == load("shipped.eml")
