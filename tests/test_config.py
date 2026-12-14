import sys

import pytest

from unboxed_mcp.config import Settings


def test_defaults_without_a_source(tmp_path):
    s = Settings.from_env({"UNBOXED_DB_PATH": str(tmp_path / "x.db")})
    assert s.source == "none"
    assert s.auto_sync_minutes == 30
    assert s.open_source() is None


def test_proton_bridge_style_imap(tmp_path):
    s = Settings.from_env(
        {
            "UNBOXED_SOURCE": "imap",
            "UNBOXED_IMAP_HOST": "127.0.0.1",
            "UNBOXED_IMAP_PORT": "1143",
            "UNBOXED_IMAP_SECURITY": "starttls",
            "UNBOXED_IMAP_USER": "alex@example.com",
            "UNBOXED_IMAP_PASSWORD_CMD": f"{sys.executable} -c \"print('from-keychain')\"",
            "UNBOXED_IMAP_FOLDER": "All Mail",
            "UNBOXED_DB_PATH": str(tmp_path / "x.db"),
        }
    )
    assert s.imap.port == 1143 and s.imap.folder == "All Mail"
    assert s.imap.resolve_password() == "from-keychain"


def test_missing_imap_settings_are_named():
    with pytest.raises(ValueError, match="UNBOXED_IMAP_HOST"):
        Settings.from_env({"UNBOXED_SOURCE": "imap", "UNBOXED_IMAP_USER": "u"})


def test_unknown_source_is_refused():
    with pytest.raises(ValueError):
        Settings.from_env({"UNBOXED_SOURCE": "pop3"})
