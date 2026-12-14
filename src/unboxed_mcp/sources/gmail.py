"""Read-only Gmail API source.

Uses only the gmail.readonly scope. The Google client libraries are an optional
extra (`pip install 'unboxed-mcp[gmail]'`) and are imported lazily.
Each user creates their own desktop OAuth client, because gmail.readonly is a
restricted scope and a shared client would need Google's verification.
"""

from __future__ import annotations

import base64
import os
from datetime import date, timedelta
from pathlib import Path
from typing import Any

SCOPES = ["https://www.googleapis.com/auth/gmail.readonly"]

_MISSING_EXTRA = (
    "Gmail support needs the optional extra: uvx --from 'unboxed-mcp[gmail]' unboxed-mcp ..."
)


def build_query(since: date, senders: list[str]) -> str:
    # Gmail reads `after:` dates at midnight Pacific time, so step back a day to be
    # safe; the sync engine skips anything it has already seen.
    after = (since - timedelta(days=1)).strftime("%Y/%m/%d")
    return f"from:({' OR '.join(senders)}) after:{after}"


class GmailSource:
    name = "gmail"

    def __init__(self, token_file: str | Path, *, service: Any = None) -> None:
        self.token_file = Path(token_file).expanduser()
        self._service = service

    def _svc(self) -> Any:
        if self._service is None:
            self._service = _build_service(self.token_file)
        return self._service

    def search(self, since: date, senders: list[str]) -> list[str]:
        messages = self._svc().users().messages()
        query = build_query(since, senders)
        ids: list[str] = []
        page_token = None
        while True:
            response = messages.list(
                userId="me", q=query, pageToken=page_token, maxResults=500
            ).execute()
            ids.extend(f"gmail:{m['id']}" for m in response.get("messages", []))
            page_token = response.get("nextPageToken")
            if not page_token:
                return ids

    def fetch(self, source_id: str) -> bytes:
        gmail_id = source_id.removeprefix("gmail:")
        message = (
            self._svc().users().messages().get(userId="me", id=gmail_id, format="raw").execute()
        )
        raw = message["raw"]
        return base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4))

    def close(self) -> None:
        self._service = None


def _build_service(token_file: Path) -> Any:
    try:
        from google.auth.transport.requests import Request
        from google.oauth2.credentials import Credentials
        from googleapiclient.discovery import build
    except ImportError as exc:  # pragma: no cover - depends on the optional extra
        raise RuntimeError(_MISSING_EXTRA) from exc

    if not token_file.exists():
        raise RuntimeError(
            f"No Gmail token at {token_file}. Run `unboxed-mcp gmail-auth` once first."
        )
    creds = Credentials.from_authorized_user_file(str(token_file), SCOPES)
    if not creds.valid and creds.expired and creds.refresh_token:
        creds.refresh(Request())
        _write_private(token_file, creds.to_json())
    return build("gmail", "v1", credentials=creds, cache_discovery=False)


def run_auth_flow(client_secrets: str | Path, token_file: str | Path) -> Path:
    """Interactive, one-time consent in the browser. Never runs over MCP."""
    try:
        from google_auth_oauthlib.flow import InstalledAppFlow
    except ImportError as exc:  # pragma: no cover
        raise RuntimeError(_MISSING_EXTRA) from exc
    flow = InstalledAppFlow.from_client_secrets_file(str(Path(client_secrets).expanduser()), SCOPES)
    creds = flow.run_local_server(port=0)
    path = Path(token_file).expanduser()
    _write_private(path, creds.to_json())
    return path


def _write_private(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_CREAT | os.O_WRONLY | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as handle:
        handle.write(content)
