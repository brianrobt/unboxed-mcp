"""Read-only IMAP source. Works with any IMAP server, including Proton Mail Bridge.

Read-only is enforced three ways: the folder is opened with EXAMINE (imaplib's
select(readonly=True)), messages are fetched with BODY.PEEK[] so the \\Seen flag is
never set, and this module issues no STORE, COPY, MOVE, EXPUNGE or APPEND commands.
"""

from __future__ import annotations

import imaplib
import ssl
from collections.abc import Callable
from datetime import date
from typing import Any

_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def imap_date(value: date) -> str:
    # IMAP wants English month abbreviations whatever the system locale is.
    return f"{value.day:02d}-{_MONTHS[value.month - 1]}-{value.year}"


def _quote(folder: str) -> str:
    escaped = folder.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


class ImapSource:
    def __init__(
        self,
        host: str,
        user: str,
        password: str,
        *,
        port: int = 993,
        security: str = "ssl",  # "ssl", "starttls"
        folder: str = "INBOX",
        ca_file: str | None = None,
        client_factory: Callable[..., Any] | None = None,
    ) -> None:
        if security not in ("ssl", "starttls"):
            raise ValueError(
                "security must be 'ssl' or 'starttls'; plain-text IMAP is not supported"
            )
        self.host, self.port, self.user = host, port, user
        self.folder = folder
        self.name = f"imap:{host}:{folder}"
        self._password = password
        self._security = security
        self._context = ssl.create_default_context(cafile=ca_file)
        self._factory = client_factory
        self._client: Any = None
        self._uidvalidity = "0"

    # --- connection -------------------------------------------------------------

    def _connect(self) -> Any:
        if self._client is not None:
            return self._client
        if self._factory is not None:
            client = self._factory(self.host, self.port)
        elif self._security == "ssl":
            client = imaplib.IMAP4_SSL(self.host, self.port, ssl_context=self._context)
        else:
            client = imaplib.IMAP4(self.host, self.port)
        if self._security == "starttls":
            client.starttls(ssl_context=self._context)
        client.login(self.user, self._password)
        typ, _ = client.select(_quote(self.folder), readonly=True)
        if typ != "OK":
            raise RuntimeError(f"could not open IMAP folder {self.folder!r}")
        _, values = client.response("UIDVALIDITY")
        if values and values[0]:
            raw = values[0]
            self._uidvalidity = raw.decode() if isinstance(raw, bytes) else str(raw)
        self._client = client
        return client

    def close(self) -> None:
        if self._client is not None:
            try:
                self._client.logout()
            finally:
                self._client = None

    # --- MailSource ---------------------------------------------------------------

    def search(self, since: date, senders: list[str]) -> list[str]:
        client = self._connect()
        uids: set[int] = set()
        for sender in senders:
            typ, data = client.uid("SEARCH", None, "SINCE", imap_date(since), "FROM", f'"{sender}"')
            if typ != "OK":
                raise RuntimeError(f"IMAP search failed for {sender}")
            for chunk in data:
                if chunk:
                    uids.update(int(u) for u in chunk.split())
        return [self._source_id(uid) for uid in sorted(uids)]

    def fetch(self, source_id: str) -> bytes:
        client = self._connect()
        uid = source_id.rsplit(":", 1)[1]
        typ, data = client.uid("FETCH", uid, "(BODY.PEEK[])")
        if typ != "OK":
            raise RuntimeError(f"IMAP fetch failed for UID {uid}")
        for part in data:
            if isinstance(part, tuple) and len(part) == 2:
                return part[1]
        raise RuntimeError(f"IMAP returned no body for UID {uid}")

    def _source_id(self, uid: int) -> str:
        return f"{self.name}:{self._uidvalidity}:{uid}"
