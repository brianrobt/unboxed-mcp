"""The one small interface every mail source implements.

Sources are read-only by contract: they may search and fetch, nothing else.
"""

from __future__ import annotations

from datetime import date
from typing import Protocol


class MailSource(Protocol):
    #: Short name used in sync_state, for example "imap:127.0.0.1:All Mail" or "gmail".
    name: str

    def search(self, since: date, senders: list[str]) -> list[str]:
        """Return stable source IDs of messages from these senders on or after `since`."""
        ...

    def fetch(self, source_id: str) -> bytes:
        """Return the raw RFC 822 bytes of one message, without changing its state."""
        ...

    def close(self) -> None: ...
