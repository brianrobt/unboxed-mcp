"""Command line: `serve` (the default, used by MCP clients), `sync`, `status`, `gmail-auth`."""

from __future__ import annotations

import argparse
import json
import logging
import sys

from . import __version__
from .config import Settings


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        prog="unboxed-mcp",
        description="Unboxed: an unofficial MCP server for Amazon order emails.",
    )
    parser.add_argument("--version", action="version", version=__version__)
    sub = parser.add_subparsers(dest="command")
    sub.add_parser("serve", help="run the MCP server over stdio (default)")
    sync_p = sub.add_parser("sync", help="sync mail once and print a report")
    sync_p.add_argument("--days-back", type=int, default=None)
    sync_p.add_argument("--reparse", action="store_true")
    sub.add_parser("status", help="print sync status and counts")
    auth_p = sub.add_parser("gmail-auth", help="one-time Gmail consent in the browser")
    auth_p.add_argument("--client-secrets", required=True, help="OAuth desktop client JSON")
    args = parser.parse_args(argv)

    # stdout carries the MCP protocol, so logs always go to stderr.
    logging.basicConfig(level=logging.INFO, stream=sys.stderr, format="%(levelname)s %(message)s")
    settings = Settings.from_env()
    command = args.command or "serve"

    if command == "serve":
        from .server import build_server

        build_server(settings).run("stdio")
    elif command == "sync":
        from .store import OrderStore
        from .sync import sync

        source = settings.open_source()
        if source is None:
            sys.exit("Set UNBOXED_SOURCE to 'imap' or 'gmail' first.")
        try:
            report = sync(
                source,
                OrderStore(settings.db_path),
                days_back=args.days_back or settings.default_days_back,
                reparse=args.reparse,
            )
        finally:
            source.close()
        print(json.dumps(report.as_dict(), indent=2))
    elif command == "status":
        from .store import OrderStore

        store = OrderStore(settings.db_path)
        print(json.dumps({"db_path": str(settings.db_path), **store.message_counts()}, indent=2))
    elif command == "gmail-auth":
        from .sources.gmail import run_auth_flow

        path = run_auth_flow(args.client_secrets, settings.gmail_token_file)
        print(f"Saved Gmail token to {path}", file=sys.stderr)
