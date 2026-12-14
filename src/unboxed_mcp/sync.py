"""Pull new Amazon mail from a source into the store."""

from __future__ import annotations

import logging
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime, timedelta

from .locales import all_senders
from .models import ParseStatus
from .parsing import parse_message
from .sources.base import MailSource
from .store import OrderStore

log = logging.getLogger(__name__)


@dataclass
class SyncReport:
    source: str
    messages_found: int = 0
    already_seen: int = 0
    parsed: int = 0
    unrecognised: int = 0
    rejected: int = 0
    failed: int = 0
    errors: int = 0
    orders_touched: list[str] = field(default_factory=list)
    synced_at: str = ""

    def as_dict(self) -> dict:
        data = asdict(self)
        data["orders_touched"] = len(self.orders_touched)
        return data


def sync(
    source: MailSource,
    store: OrderStore,
    *,
    days_back: int = 90,
    reparse: bool = False,
    now: datetime | None = None,
) -> SyncReport:
    now = now or datetime.now(UTC)
    since = (now - timedelta(days=max(1, days_back))).date()
    report = SyncReport(source=source.name)
    retry = {ParseStatus.FAILED.value, ParseStatus.UNRECOGNISED.value}

    source_ids = source.search(since, all_senders())
    report.messages_found = len(source_ids)
    touched: set[str] = set()

    for source_id in source_ids:
        previous = store.message_status(source_id)
        if previous is not None and not (reparse and previous in retry):
            report.already_seen += 1
            continue
        try:
            raw = source.fetch(source_id)
            result = parse_message(raw, now=now)
        except Exception:  # one bad message must not stop the sync
            log.exception("could not fetch or parse %s", source_id)
            report.errors += 1
            continue
        if result.status is ParseStatus.PARSED and store.seen_message_id(result.message_id):
            report.already_seen += 1
            continue
        touched.update(store.record(source_id, result))
        setattr(report, result.status.value, getattr(report, result.status.value) + 1)

    store.set_sync_state(source.name)
    report.orders_touched = sorted(touched)
    report.synced_at = now.isoformat(timespec="seconds")
    return report
