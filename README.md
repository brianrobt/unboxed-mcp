# Unboxed

**An MCP server for Amazon order emails.** Unboxed tracks your orders by reading
the order, shipping and delivery emails already in your own mailbox. Ask Claude (or any MCP client)
"what's arriving this week?" or "did the printer ink ship?" and it answers from a
small local database built from those emails.

> Unboxed is an independent open source project. It is not affiliated with,
> endorsed by, or connected to Amazon. Amazon is a trademark of Amazon.com, Inc.

## What it does and doesn't do

- Reads mail only, from Gmail (API, read-only scope) or any IMAP server,
  including Proton Mail through Proton Bridge.
- Never signs in to, scrapes or automates amazon.com.
- Never changes your mailbox: IMAP folders are opened read-only and messages are
  fetched with `BODY.PEEK[]`, so nothing is marked as read.
- Keeps everything on your machine in one SQLite file (owner-only permissions).
- Returns short, cleaned fields (order number, items, dates, carrier, tracking
  number), never raw email bodies or links.

Status: early (v0.1). The parsers are built against made-up samples modelled on
US (amazon.com) emails. Amazon changes its email templates, so expect gaps until
it has been checked against more real mail.

## Tools

| Tool | What it returns |
| --- | --- |
| `sync_mail` | Reads new Amazon emails and updates the local database |
| `list_orders` | Orders, newest first, filterable by status and date |
| `get_order` | One order with its items, shipments and event history |
| `search_orders` | Orders whose item names match a phrase |
| `get_tracking` | Carrier, tracking number and expected or delivered date |
| `upcoming_deliveries` | Shipments expected in the next N days |
| `get_sync_status` | Source, last sync time and parse counts |

Read tools sync automatically when the last sync is older than
`UNBOXED_AUTO_SYNC_MINUTES`. There are also two resources
(`unboxed://orders/recent`, `unboxed://orders/{order_id}`) and a
`delivery_briefing` prompt.

## Install

Requires Python 3.11+ and [uv](https://docs.astral.sh/uv/).

```bash
# IMAP only
uvx unboxed-mcp --version

# with Gmail support
uvx --from 'unboxed-mcp[gmail]' unboxed-mcp --version
```

## Configure a mail source

All settings are environment variables.

| Variable | Default | Meaning |
| --- | --- | --- |
| `UNBOXED_SOURCE` | `none` | `imap`, `gmail` or `none` |
| `UNBOXED_DB_PATH` | platform data dir `/orders.db` | Where the database lives |
| `UNBOXED_AUTO_SYNC_MINUTES` | `30` | Auto-sync before reads if older than this (0 turns it off) |
| `UNBOXED_DEFAULT_DAYS_BACK` | `90` | How far back the first sync looks |
| `UNBOXED_IMAP_HOST` / `UNBOXED_IMAP_USER` | | IMAP server and user name |
| `UNBOXED_IMAP_PORT` | `993` (ssl) or `143` (starttls) | IMAP port |
| `UNBOXED_IMAP_SECURITY` | `ssl` | `ssl` or `starttls` (plain text is refused) |
| `UNBOXED_IMAP_FOLDER` | `INBOX` | Folder to search |
| `UNBOXED_IMAP_CA_FILE` | | Extra CA certificate, e.g. Proton Bridge's |
| `UNBOXED_IMAP_PASSWORD_CMD` | | Command that prints the password (recommended) |
| `UNBOXED_IMAP_PASSWORD` | | Password in plain text (avoid if you can) |
| `UNBOXED_GMAIL_TOKEN_FILE` | platform config dir `/gmail-token.json` | Saved Gmail token |

### Proton Mail (Proton Bridge)

Bridge listens on `127.0.0.1:1143` with STARTTLS and a self-signed certificate.
Export Bridge's certificate (Bridge settings, then Export TLS certificates) and
store the Bridge password in your keychain, then:

```bash
export UNBOXED_SOURCE=imap
export UNBOXED_IMAP_HOST=127.0.0.1
export UNBOXED_IMAP_PORT=1143
export UNBOXED_IMAP_SECURITY=starttls
export UNBOXED_IMAP_USER='you@proton.me'
export UNBOXED_IMAP_CA_FILE="$HOME/.config/protonmail/bridge/cert.pem"
# macOS keychain example
export UNBOXED_IMAP_PASSWORD_CMD='security find-generic-password -s proton-bridge -w'
```

### Gmail

You use your own Google Cloud OAuth client, so no third party ever sees your mail.

1. In Google Cloud Console, create a project, enable the Gmail API, and create an
   OAuth client of type **Desktop app**. Download its JSON.
2. Run the one-time consent flow (opens a browser, asks only for read-only access):

   ```bash
   uvx --from 'unboxed-mcp[gmail]' unboxed-mcp \
     gmail-auth --client-secrets ~/Downloads/client_secret.json
   ```

3. Set `UNBOXED_SOURCE=gmail`. The token is saved with owner-only permissions.

## Add it to Claude

Claude Code:

```bash
claude mcp add unboxed -e UNBOXED_SOURCE=gmail \
  -- uvx --from 'unboxed-mcp[gmail]' unboxed-mcp
```

Claude Desktop (`claude_desktop_config.json`), Proton Bridge example:

```json
{
  "mcpServers": {
    "unboxed": {
      "command": "uvx",
      "args": ["unboxed-mcp"],
      "env": {
        "UNBOXED_SOURCE": "imap",
        "UNBOXED_IMAP_HOST": "127.0.0.1",
        "UNBOXED_IMAP_PORT": "1143",
        "UNBOXED_IMAP_SECURITY": "starttls",
        "UNBOXED_IMAP_USER": "you@proton.me",
        "UNBOXED_IMAP_CA_FILE": "/Users/you/.config/protonmail/bridge/cert.pem",
        "UNBOXED_IMAP_PASSWORD_CMD": "security find-generic-password -s proton-bridge -w"
      }
    }
  }
}
```

## Command line

```bash
unboxed-mcp            # run the MCP server over stdio (same as `serve`)
unboxed-mcp sync       # sync once and print a report
unboxed-mcp sync --days-back 365 --reparse
unboxed-mcp status     # counts and last sync time
```

## Privacy and security

- Only messages from Amazon's sending addresses are fetched. A message is
  rejected if its `Authentication-Results` header shows DKIM or DMARC failing
  for the Amazon domain, so a spoofed "Your order shipped" email doesn't become
  an order.
- Text taken from emails is cleaned (control and direction-changing characters
  removed, length capped) before it reaches the model, to blunt prompt
  injection hidden in an email.
- Nothing is sent anywhere except to your mail provider.
- Delete the database file to forget everything.

## Development

```bash
uv venv && uv pip install -e '.[dev,gmail]'
pytest
ruff check . && ruff format --check .
```

Every test email in `tests/fixtures/emails/` is made up. Please never commit real
email, even with names removed; see the README in that folder for how to add a
sample.

## License

MIT
