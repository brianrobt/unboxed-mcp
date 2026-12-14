from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from unboxed_mcp.store import OrderStore

FIXTURES = Path(__file__).parent / "fixtures" / "emails"


def load(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


class FakeSource:
    """A mailbox in memory. Records what was asked so tests can check it."""

    name = "fake"

    def __init__(self, files: list[str]) -> None:
        self.messages = {f"fake:{name}": load(name) for name in files}
        self.searches: list[tuple[date, list[str]]] = []
        self.fetched: list[str] = []
        self.closed = False

    def search(self, since: date, senders: list[str]) -> list[str]:
        self.searches.append((since, senders))
        return list(self.messages)

    def fetch(self, source_id: str) -> bytes:
        self.fetched.append(source_id)
        return self.messages[source_id]

    def close(self) -> None:
        self.closed = True


ALL_FIXTURES = sorted(p.name for p in FIXTURES.glob("*.eml"))


@pytest.fixture
def store(tmp_path: Path) -> OrderStore:
    s = OrderStore(tmp_path / "orders.db")
    yield s
    s.close()
