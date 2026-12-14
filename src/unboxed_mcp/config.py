"""Settings, read from environment variables so MCP client configs can set them."""

from __future__ import annotations

import os
import shlex
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

APP = "unboxed-mcp"


def data_dir() -> Path:
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / APP
    if sys.platform == "win32":
        return Path(os.environ.get("LOCALAPPDATA", Path.home())) / APP
    return Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share")) / APP


def config_dir() -> Path:
    if sys.platform in ("darwin", "win32"):
        return data_dir()
    return Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / APP


@dataclass
class ImapSettings:
    host: str
    user: str
    port: int
    security: str
    folder: str
    ca_file: str | None
    password: str | None
    password_cmd: str | None

    def resolve_password(self) -> str:
        if self.password_cmd:
            result = subprocess.run(  # noqa: S603 - the user's own command, no shell
                shlex.split(self.password_cmd),
                capture_output=True,
                text=True,
                check=True,
                timeout=30,
            )
            return result.stdout.rstrip("\n")
        if self.password:
            return self.password
        raise RuntimeError("Set UNBOXED_IMAP_PASSWORD_CMD (recommended) or UNBOXED_IMAP_PASSWORD.")


@dataclass
class Settings:
    source: str  # "imap", "gmail" or "none"
    db_path: Path
    auto_sync_minutes: int
    default_days_back: int
    gmail_token_file: Path
    imap: ImapSettings | None

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None) -> Settings:
        env = dict(os.environ if env is None else env)
        source = env.get("UNBOXED_SOURCE", "none").strip().lower()
        if source not in ("imap", "gmail", "none"):
            raise ValueError("UNBOXED_SOURCE must be 'imap', 'gmail' or 'none'")

        imap = None
        if source == "imap":
            security = env.get("UNBOXED_IMAP_SECURITY", "ssl").lower()
            missing = [k for k in ("UNBOXED_IMAP_HOST", "UNBOXED_IMAP_USER") if not env.get(k)]
            if missing:
                raise ValueError(f"Missing settings for IMAP: {', '.join(missing)}")
            ca_file = env.get("UNBOXED_IMAP_CA_FILE")
            imap = ImapSettings(
                host=env["UNBOXED_IMAP_HOST"],
                user=env["UNBOXED_IMAP_USER"],
                port=int(env.get("UNBOXED_IMAP_PORT", "993" if security == "ssl" else "143")),
                security=security,
                folder=env.get("UNBOXED_IMAP_FOLDER", "INBOX"),
                ca_file=str(Path(ca_file).expanduser()) if ca_file else None,
                password=env.get("UNBOXED_IMAP_PASSWORD"),
                password_cmd=env.get("UNBOXED_IMAP_PASSWORD_CMD"),
            )

        return cls(
            source=source,
            db_path=Path(env.get("UNBOXED_DB_PATH", data_dir() / "orders.db")).expanduser(),
            auto_sync_minutes=int(env.get("UNBOXED_AUTO_SYNC_MINUTES", "30")),
            default_days_back=int(env.get("UNBOXED_DEFAULT_DAYS_BACK", "90")),
            gmail_token_file=Path(
                env.get("UNBOXED_GMAIL_TOKEN_FILE", config_dir() / "gmail-token.json")
            ).expanduser(),
            imap=imap,
        )

    def open_source(self):  # -> MailSource | None
        if self.source == "imap" and self.imap is not None:
            from .sources.imap import ImapSource

            return ImapSource(
                self.imap.host,
                self.imap.user,
                self.imap.resolve_password(),
                port=self.imap.port,
                security=self.imap.security,
                folder=self.imap.folder,
                ca_file=self.imap.ca_file,
            )
        if self.source == "gmail":
            from .sources.gmail import GmailSource

            return GmailSource(self.gmail_token_file)
        return None
