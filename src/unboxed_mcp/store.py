"""Local SQLite store for orders, shipments and the messages they came from.

Status is derived from events, never overwritten blindly, because Amazon's emails
can arrive out of order (a delivery email before the shipping one).
"""

from __future__ import annotations

import os
import sqlite3
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, date, datetime
from functools import wraps
from pathlib import Path
from typing import Any

from . import PARSER_VERSION
from .models import STATUS_RANK, MessageKind, ParsedEmail, ParseResult, ParseStatus

SCHEMA = """
CREATE TABLE IF NOT EXISTS orders (
    order_id        TEXT PRIMARY KEY,
    marketplace     TEXT NOT NULL,
    order_date      TEXT,
    first_seen_at   TEXT,
    total_amount    REAL,
    currency        TEXT,
    status          TEXT NOT NULL,
    expected_start  TEXT,
    expected_end    TEXT,
    updated_at      TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS order_items (
    order_id  TEXT NOT NULL REFERENCES orders(order_id),
    position  INTEGER NOT NULL,
    title     TEXT NOT NULL,
    quantity  INTEGER NOT NULL DEFAULT 1,
    price     REAL,
    PRIMARY KEY (order_id, position)
);
CREATE TABLE IF NOT EXISTS shipments (
    shipment_key     TEXT PRIMARY KEY,
    order_id         TEXT NOT NULL REFERENCES orders(order_id),
    carrier          TEXT,
    tracking_number  TEXT,
    status           TEXT NOT NULL,
    expected_start   TEXT,
    expected_end     TEXT,
    delivered_at     TEXT,
    updated_at       TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS events (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id     TEXT NOT NULL REFERENCES orders(order_id),
    kind         TEXT NOT NULL,
    occurred_at  TEXT NOT NULL,
    source_id    TEXT NOT NULL,
    UNIQUE (order_id, kind, source_id)
);
CREATE TABLE IF NOT EXISTS messages (
    source_id       TEXT PRIMARY KEY,
    message_id      TEXT,
    received_at     TEXT,
    kind            TEXT,
    parse_status    TEXT NOT NULL,
    reason          TEXT,
    parser_version  INTEGER NOT NULL,
    seen_at         TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sync_state (
    source          TEXT PRIMARY KEY,
    last_synced_at  TEXT NOT NULL,
    cursor          TEXT
);
CREATE INDEX IF NOT EXISTS idx_messages_message_id ON messages(message_id);
CREATE INDEX IF NOT EXISTS idx_shipments_order ON shipments(order_id);
"""


def _iso(value: date | datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _locked(method: Callable[..., Any]) -> Callable[..., Any]:
    """MCP runs tool functions in worker threads; one lock keeps SQLite use serial."""

    @wraps(method)
    def wrapper(self: OrderStore, *args: Any, **kwargs: Any) -> Any:
        with self._lock:
            return method(self, *args, **kwargs)

    return wrapper


class OrderStore:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        if str(path) != ":memory:":
            self.path.parent.mkdir(parents=True, exist_ok=True)
            if not self.path.exists():
                # Create the file owner-only before SQLite writes anything to it.
                fd = os.open(self.path, os.O_CREAT | os.O_WRONLY, 0o600)
                os.close(fd)
        self._lock = threading.RLock()
        self.conn = sqlite3.connect(str(path), check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.executescript(SCHEMA)

    @_locked
    def close(self) -> None:
        self.conn.close()

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        with self.conn:
            yield self.conn

    # --- messages and sync state -------------------------------------------

    @_locked
    def message_status(self, source_id: str) -> str | None:
        row = self.conn.execute(
            "SELECT parse_status FROM messages WHERE source_id = ?", (source_id,)
        ).fetchone()
        return row["parse_status"] if row else None

    @_locked
    def seen_message_id(self, message_id: str | None) -> bool:
        """True when the same email already arrived through another source id."""
        if not message_id:
            return False
        row = self.conn.execute(
            "SELECT 1 FROM messages WHERE message_id = ? AND parse_status = ?",
            (message_id, ParseStatus.PARSED.value),
        ).fetchone()
        return row is not None

    @_locked
    def record(self, source_id: str, result: ParseResult) -> list[str]:
        """Save one message's outcome and apply it. Returns the order IDs touched."""
        touched: list[str] = []
        with self.transaction() as conn:
            conn.execute(
                """INSERT INTO messages (source_id, message_id, received_at, kind,
                       parse_status, reason, parser_version, seen_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(source_id) DO UPDATE SET
                       message_id=excluded.message_id, received_at=excluded.received_at,
                       kind=excluded.kind, parse_status=excluded.parse_status,
                       reason=excluded.reason, parser_version=excluded.parser_version,
                       seen_at=excluded.seen_at""",
                (
                    source_id,
                    result.message_id,
                    _iso(result.received_at),
                    result.email.kind.value if result.email else None,
                    result.status.value,
                    result.reason,
                    PARSER_VERSION,
                    _now(),
                ),
            )
            if result.status is ParseStatus.PARSED and result.email is not None:
                for order_id in result.email.order_ids:
                    self._apply(conn, order_id, result.email, source_id)
                    touched.append(order_id)
        return touched

    @_locked
    def set_sync_state(self, source: str, cursor: str | None = None) -> None:
        with self.transaction() as conn:
            conn.execute(
                """INSERT INTO sync_state (source, last_synced_at, cursor) VALUES (?, ?, ?)
                   ON CONFLICT(source) DO UPDATE SET
                       last_synced_at=excluded.last_synced_at,
                       cursor=COALESCE(excluded.cursor, sync_state.cursor)""",
                (source, _now(), cursor),
            )

    @_locked
    def sync_state(self, source: str) -> dict[str, Any] | None:
        row = self.conn.execute("SELECT * FROM sync_state WHERE source = ?", (source,)).fetchone()
        return dict(row) if row else None

    @_locked
    def message_counts(self) -> dict[str, Any]:
        by_status = {
            r["parse_status"]: r["n"]
            for r in self.conn.execute(
                "SELECT parse_status, COUNT(*) AS n FROM messages GROUP BY parse_status"
            )
        }
        by_kind = {
            r["kind"]: r["n"]
            for r in self.conn.execute(
                "SELECT kind, COUNT(*) AS n FROM messages WHERE kind IS NOT NULL GROUP BY kind"
            )
        }
        orders = self.conn.execute("SELECT COUNT(*) AS n FROM orders").fetchone()["n"]
        return {"messages_by_status": by_status, "messages_by_kind": by_kind, "orders": orders}

    # --- applying parsed email -----------------------------------------------

    def _apply(
        self, conn: sqlite3.Connection, order_id: str, email: ParsedEmail, source_id: str
    ) -> None:
        now = _now()
        conn.execute(
            """INSERT INTO orders (order_id, marketplace, first_seen_at, status, updated_at)
               VALUES (?, ?, ?, ?, ?) ON CONFLICT(order_id) DO UPDATE SET
                   first_seen_at = MIN(orders.first_seen_at, excluded.first_seen_at)""",
            (
                order_id,
                email.marketplace,
                email.received_at.date().isoformat(),
                MessageKind.ORDER_CONFIRMATION.value,
                now,
            ),
        )
        conn.execute(
            """INSERT OR IGNORE INTO events (order_id, kind, occurred_at, source_id)
               VALUES (?, ?, ?, ?)""",
            (order_id, email.kind.value, _iso(email.received_at), source_id),
        )

        if email.kind is MessageKind.ORDER_CONFIRMATION:
            single_order = len(email.order_ids) == 1
            conn.execute(
                """UPDATE orders SET order_date = ?,
                       total_amount = COALESCE(?, total_amount),
                       currency = COALESCE(?, currency) WHERE order_id = ?""",
                (
                    email.received_at.date().isoformat(),
                    email.total if single_order else None,
                    email.currency if single_order else None,
                    order_id,
                ),
            )
            if email.items and single_order:
                conn.execute("DELETE FROM order_items WHERE order_id = ?", (order_id,))
                conn.executemany(
                    """INSERT INTO order_items (order_id, position, title, quantity, price)
                       VALUES (?, ?, ?, ?, ?)""",
                    [
                        (order_id, i, item.title, item.quantity, item.price)
                        for i, item in enumerate(email.items)
                    ],
                )
        elif email.items:
            # Shipping mail can be the first we see of an order (older than the window).
            has_items = conn.execute(
                "SELECT 1 FROM order_items WHERE order_id = ?", (order_id,)
            ).fetchone()
            if not has_items:
                conn.executemany(
                    """INSERT INTO order_items (order_id, position, title, quantity, price)
                       VALUES (?, ?, ?, ?, ?)""",
                    [
                        (order_id, i, it.title, it.quantity, it.price)
                        for i, it in enumerate(email.items)
                    ],
                )

        if email.expected_end and email.kind is MessageKind.ORDER_CONFIRMATION:
            conn.execute(
                "UPDATE orders SET expected_start = ?, expected_end = ? WHERE order_id = ?",
                (_iso(email.expected_start), _iso(email.expected_end), order_id),
            )

        if email.kind in (
            MessageKind.SHIPPED,
            MessageKind.OUT_FOR_DELIVERY,
            MessageKind.DELIVERED,
        ):
            self._apply_shipment(conn, order_id, email, now)

        conn.execute(
            "UPDATE orders SET status = ?, updated_at = ? WHERE order_id = ?",
            (self._derive_status(conn, order_id), now, order_id),
        )

    def _apply_shipment(
        self, conn: sqlite3.Connection, order_id: str, email: ParsedEmail, now: str
    ) -> None:
        key = self._shipment_key(conn, order_id, email.tracking_number)
        row = conn.execute("SELECT * FROM shipments WHERE shipment_key = ?", (key,)).fetchone()
        new_status = email.kind.value
        if row is not None and STATUS_RANK[row["status"]] > STATUS_RANK[new_status]:
            new_status = row["status"]  # never move a shipment backwards
        conn.execute(
            """INSERT INTO shipments (shipment_key, order_id, carrier, tracking_number, status,
                   expected_start, expected_end, delivered_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(shipment_key) DO UPDATE SET
                   carrier = COALESCE(excluded.carrier, shipments.carrier),
                   tracking_number = COALESCE(excluded.tracking_number, shipments.tracking_number),
                   status = excluded.status,
                   expected_start = COALESCE(excluded.expected_start, shipments.expected_start),
                   expected_end = COALESCE(excluded.expected_end, shipments.expected_end),
                   delivered_at = COALESCE(excluded.delivered_at, shipments.delivered_at),
                   updated_at = excluded.updated_at""",
            (
                key,
                order_id,
                email.carrier,
                email.tracking_number,
                new_status,
                _iso(email.expected_start),
                _iso(email.expected_end),
                _iso(email.delivered_at),
                now,
            ),
        )

    @staticmethod
    def _shipment_key(conn: sqlite3.Connection, order_id: str, tracking: str | None) -> str:
        if tracking:
            # A shipment first seen without a tracking number gets it attached here.
            untracked = conn.execute(
                "SELECT shipment_key FROM shipments WHERE order_id = ? AND tracking_number IS NULL",
                (order_id,),
            ).fetchall()
            existing = conn.execute(
                "SELECT 1 FROM shipments WHERE shipment_key = ?", (tracking,)
            ).fetchone()
            if not existing and len(untracked) == 1:
                conn.execute(
                    "UPDATE shipments SET shipment_key = ? WHERE shipment_key = ?",
                    (tracking, untracked[0]["shipment_key"]),
                )
            return tracking
        open_shipments = conn.execute(
            "SELECT shipment_key FROM shipments WHERE order_id = ? AND status != ?",
            (order_id, MessageKind.DELIVERED.value),
        ).fetchall()
        if len(open_shipments) == 1:
            return open_shipments[0]["shipment_key"]
        all_shipments = conn.execute(
            "SELECT shipment_key FROM shipments WHERE order_id = ?", (order_id,)
        ).fetchall()
        if len(all_shipments) == 1:
            return all_shipments[0]["shipment_key"]
        return f"{order_id}:shipment"

    @staticmethod
    def _derive_status(conn: sqlite3.Connection, order_id: str) -> str:
        kinds = {
            r["kind"]
            for r in conn.execute("SELECT kind FROM events WHERE order_id = ?", (order_id,))
        }
        if MessageKind.CANCELLED.value in kinds:
            return MessageKind.CANCELLED.value
        ranked = [k for k in kinds if k in STATUS_RANK]
        return max(ranked, key=lambda k: STATUS_RANK[k]) if ranked else "ordered"

    # --- queries ----------------------------------------------------------------

    @_locked
    def list_orders(
        self,
        status: str | None = None,
        since: date | None = None,
        until: date | None = None,
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        clauses, params = [], []
        if status:
            clauses.append("status = ?")
            params.append(status)
        if since:
            clauses.append("COALESCE(order_date, first_seen_at) >= ?")
            params.append(since.isoformat())
        if until:
            clauses.append("COALESCE(order_date, first_seen_at) <= ?")
            params.append(until.isoformat())
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        rows = self.conn.execute(
            f"SELECT * FROM orders {where} "
            "ORDER BY COALESCE(order_date, first_seen_at) DESC, order_id DESC LIMIT ?",
            (*params, max(1, min(limit, 200))),
        ).fetchall()
        return [self._summary(r) for r in rows]

    @_locked
    def search_orders(self, query: str, limit: int = 20) -> list[dict[str, Any]]:
        query = query.strip()
        if not query:
            return []
        like = f"%{query}%"
        rows = self.conn.execute(
            """SELECT DISTINCT o.* FROM orders o
               LEFT JOIN order_items i ON i.order_id = o.order_id
               WHERE o.order_id LIKE ? OR i.title LIKE ?
               ORDER BY COALESCE(o.order_date, o.first_seen_at) DESC LIMIT ?""",
            (like, like, max(1, min(limit, 200))),
        ).fetchall()
        return [self._summary(r) for r in rows]

    @_locked
    def get_order(self, order_id: str) -> dict[str, Any] | None:
        row = self.conn.execute("SELECT * FROM orders WHERE order_id = ?", (order_id,)).fetchone()
        if row is None:
            return None
        order = dict(row)
        order["items"] = self._items(order_id)
        order["shipments"] = self.get_tracking(order_id)
        order["events"] = [
            {"kind": r["kind"], "occurred_at": r["occurred_at"]}
            for r in self.conn.execute(
                "SELECT kind, occurred_at FROM events WHERE order_id = ? ORDER BY occurred_at",
                (order_id,),
            )
        ]
        return order

    @_locked
    def get_tracking(self, order_id: str) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            """SELECT carrier, tracking_number, status, expected_start, expected_end, delivered_at
               FROM shipments WHERE order_id = ? ORDER BY updated_at""",
            (order_id,),
        ).fetchall()
        return [dict(r) for r in rows]

    @_locked
    def upcoming_deliveries(self, today: date, days: int = 7) -> list[dict[str, Any]]:
        end = date.fromordinal(today.toordinal() + max(0, days)).isoformat()
        start = today.isoformat()
        shipments = self.conn.execute(
            """SELECT s.*, o.order_id FROM shipments s JOIN orders o USING (order_id)
               WHERE o.status != 'cancelled' AND (
                   (s.status != 'delivered'
                    AND COALESCE(s.expected_end, s.expected_start) >= ?
                    AND COALESCE(s.expected_start, s.expected_end) <= ?)
                   OR substr(s.delivered_at, 1, 10) = ?)""",
            (start, end, start),
        ).fetchall()
        pending_orders = self.conn.execute(
            """SELECT * FROM orders o WHERE status = 'ordered'
               AND COALESCE(expected_end, expected_start) >= ?
               AND COALESCE(expected_start, expected_end) <= ?
               AND NOT EXISTS (SELECT 1 FROM shipments s WHERE s.order_id = o.order_id)""",
            (start, end),
        ).fetchall()
        results = [
            {
                "order_id": r["order_id"],
                "status": r["status"],
                "carrier": r["carrier"],
                "tracking_number": r["tracking_number"],
                "expected_start": r["expected_start"],
                "expected_end": r["expected_end"],
                "delivered_at": r["delivered_at"],
                "items": [i["title"] for i in self._items(r["order_id"])],
            }
            for r in shipments
        ] + [
            {
                "order_id": r["order_id"],
                "status": r["status"],
                "carrier": None,
                "tracking_number": None,
                "expected_start": r["expected_start"],
                "expected_end": r["expected_end"],
                "delivered_at": None,
                "items": [i["title"] for i in self._items(r["order_id"])],
            }
            for r in pending_orders
        ]
        return sorted(
            results,
            key=lambda d: (
                d["delivered_at"] is None,
                d["expected_start"] or d["expected_end"] or "",
            ),
        )

    def _items(self, order_id: str) -> list[dict[str, Any]]:
        return [
            {"title": r["title"], "quantity": r["quantity"], "price": r["price"]}
            for r in self.conn.execute(
                "SELECT * FROM order_items WHERE order_id = ? ORDER BY position", (order_id,)
            )
        ]

    def _summary(self, row: sqlite3.Row) -> dict[str, Any]:
        return {
            "order_id": row["order_id"],
            "order_date": row["order_date"],
            "status": row["status"],
            "total": row["total_amount"],
            "currency": row["currency"],
            "items": [i["title"] for i in self._items(row["order_id"])],
            "expected_end": row["expected_end"],
        }
