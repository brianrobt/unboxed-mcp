from datetime import date

import pytest

from unboxed_mcp.sources.imap import ImapSource, imap_date

from conftest import load

ALLOWED = {"login", "starttls", "select", "response", "SEARCH", "FETCH", "logout"}


class FakeImap:
    """Records every command; the test fails if anything could change the mailbox."""

    def __init__(self, host, port):
        self.commands: list[tuple] = []
        self.messages = {101: load("order_confirmation.eml"), 102: load("shipped.eml")}

    def starttls(self, ssl_context=None):
        self.commands.append(("starttls",))

    def login(self, user, password):
        self.commands.append(("login", user))

    def select(self, mailbox, readonly=False):
        self.commands.append(("select", mailbox, readonly))
        return "OK", [b"2"]

    def response(self, code):
        self.commands.append(("response", code))
        return code, [b"777"]

    def uid(self, command, *args):
        self.commands.append((command, *args))
        if command == "SEARCH":
            sender = args[-1]
            hits = {
                '"auto-confirm@amazon.com"': b"101",
                '"shipment-tracking@amazon.com"': b"102 101",
            }
            return "OK", [hits.get(sender, b"")]
        if command == "FETCH":
            uid = int(args[0])
            return "OK", [(f"{uid} (UID {uid} BODY[] {{1}}".encode(), self.messages[uid]), b")"]
        raise AssertionError(f"unexpected IMAP command {command}")

    def logout(self):
        self.commands.append(("logout",))

    def __getattr__(self, name):  # store, copy, expunge, append, move...
        raise AssertionError(f"IMAP write-capable method called: {name}")


def make(security="ssl"):
    clients = []

    def factory(host, port):
        clients.append(FakeImap(host, port))
        return clients[-1]

    source = ImapSource(
        "127.0.0.1",
        "alex@example.com",
        "secret",
        port=1143,
        security=security,
        folder="All Mail",
        client_factory=factory,
    )
    return source, clients


def test_search_and_fetch_are_read_only():
    source, clients = make("starttls")
    ids = source.search(
        date(2026, 12, 1), ["auto-confirm@amazon.com", "shipment-tracking@amazon.com"]
    )
    assert ids == ["imap:127.0.0.1:All Mail:777:101", "imap:127.0.0.1:All Mail:777:102"]
    assert source.fetch(ids[0]) == load("order_confirmation.eml")
    source.close()

    commands = clients[0].commands
    assert commands[0] == ("starttls",)
    assert ("select", '"All Mail"', True) in commands  # EXAMINE, not SELECT
    assert ("SEARCH", None, "SINCE", "01-Dec-2026", "FROM", '"auto-confirm@amazon.com"') in commands
    assert ("FETCH", "101", "(BODY.PEEK[])") in commands  # PEEK keeps messages unread
    assert {c[0] for c in commands} <= ALLOWED
    assert commands[-1] == ("logout",)


def test_plain_text_imap_is_refused():
    with pytest.raises(ValueError):
        ImapSource("mail.example.com", "u", "p", security="none")


def test_imap_date_is_english_whatever_the_locale():
    assert imap_date(date(2026, 3, 5)) == "05-Mar-2026"
