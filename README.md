# email-imap-mcp-plugin

Standalone IMAP/SMTP access for Codex. Mailbox reads use read-only folder selection and `BODY.PEEK`; the plugin does not delete, move, or flag messages. Saving drafts (to the account's Drafts folder) and attachment downloads are the only write-capable operations. The plugin cannot send mail: there is no send tool or command.

## Install

1. Install the executables (`email-imap` and `email-imap-mcp`) onto your PATH:

   ```sh
   uv tool install git+https://github.com/pirafrank/email-imap-mcp-plugin.git
   # or
   pipx install git+https://github.com/pirafrank/email-imap-mcp-plugin.git
   # then
   which email-imap-mcp              # should print a path
   ```

   Re-run `uv` with `--reinstall` or `pipx` with `--force` to update to a newer commit later.

2. Create the config file (see [Configuration](#configuration)), then verify:

   ```sh
   email-imap check --account NAME   # reports login status and unread_inbox
   ```

3. Register the MCP server with your client. All clients just launch `email-imap-mcp` over stdio; add `--config /path/to/config.toml` after it for a non-default config. Restart the client (or start a new session) afterwards, since MCP servers load at session start.

   **Claude Code** — from your project directory, either use the bundled `.mcp.json` (approve `email-imap` when prompted) or run:

   ```sh
   claude mcp add email-imap --scope user -- email-imap-mcp
   ```

   Check with `/mcp`.

   **Codex** — register the server directly:

   ```sh
   codex mcp add email-imap -- email-imap-mcp
   codex mcp list
   ```

   This writes to `~/.codex/config.toml`; the equivalent manual entry is:

   ```toml
   [mcp_servers.email-imap]
   command = "email-imap-mcp"
   # args = ["--config", "/path/to/config.toml"]
   ```

   The repo also contains a Codex plugin manifest in `.codex-plugin/` (with `.mcp.json` and the `skills/email-imap` skill); the direct registration above does not depend on it.

   **pi** — add the server globally (`~/.pi/agent/mcp.json`) or, with `-l`, for the current project only (`.pi/mcp.json`, trusted projects only):

   ```sh
   pi mcp add email-imap -- email-imap-mcp
   pi mcp list            # shows state, tools and errors
   ```

   Optional flags: `--description "Read mail via IMAP"` (shown in the system prompt) and `--exposure direct` (default is `codemode`; `direct` exposes each tool individually).

   **Orca (orca.dev)** — Orca runs agents (Claude Code, Codex, pi, ...) in its terminals and does not have a separate MCP registry; its `orca plugin` system is for Orca UI plugins, not MCP servers. Register `email-imap-mcp` with the agent you run inside Orca using the matching section above, then start a new agent session in an Orca workspace.

If the client reports `Executable not found in $PATH: email-imap-mcp`, the install in step 1 is missing or `~/.local/bin` is not on the PATH seen by the client.

MCP tools: `email_list_folders`, `email_search`, `email_unread`, `email_starred`, `email_read`, `email_download_attachment`, `email_save_draft`.

## Streamable HTTP (Open WebUI & LiteLLM)

In addition to the default `stdio` transport, `email-imap-mcp` can run over `streamable-http` (or `sse`) for remote/containerized clients such as **Open WebUI** or **LiteLLM Proxy**.

```sh
EMAIL_IMAP_MCP_TOKEN="$(openssl rand -hex 32)" \
email-imap-mcp \
  --transport streamable-http \
  --host 0.0.0.0 \
  --port 8000 \
  --allowed-hosts "192.168.1.50:8000,email-mcp.lan:8000" \
  --stateless-http
```

Key flags:

- `--transport {stdio,streamable-http,sse}` (default: `stdio`).
- `--host` / `--port` (default: `127.0.0.1:8000`).
- `--stateless-http`: enables stateless Streamable HTTP (recommended behind proxies or reconnect-heavy clients).
- `--read-only`: omits `email_download_attachment` and `email_save_draft`, exposing only the 5 read-only tools.
- `--auth-token` / `EMAIL_IMAP_MCP_TOKEN`: requires `Authorization: Bearer <token>` on HTTP/SSE requests. Prefer the environment variable (e.g., via a systemd `EnvironmentFile` with mode `0600`) so the secret does not appear in `ps`. `--auth-token` overrides `EMAIL_IMAP_MCP_TOKEN` when both are set (passing `--auth-token ""` disables auth even if the env var is set).
- `--allowed-hosts`: comma-separated (or repeated) list of allowed `Host` header values for DNS-rebinding protection when clients connect via a LAN IP or hostname. When omitted on a non-loopback `--host` (e.g. `0.0.0.0`), DNS-rebinding protection is disabled and a warning is printed to stderr.

### Open WebUI

1. Go to **Admin Panel → Settings → External Tools → `+` (Add Connection)**.
2. Set **Type** to `MCP (Streamable HTTP)`.
3. Set **URL** to `http://<lxc-ip-or-host>:8000/mcp`.
4. Set **Auth Type** to `Bearer` and paste the value of `EMAIL_IMAP_MCP_TOKEN`.

### LiteLLM Proxy

For a remote HTTP server (e.g., running in an LXC container):

```yaml
mcp_servers:
  email_imap:
    transport: "http"
    url: "http://192.168.1.50:8000/mcp"
    headers:
      Authorization: "Bearer os.environ/EMAIL_IMAP_MCP_TOKEN"
```

If LiteLLM runs on the same host/container as `email-imap-mcp`, you can also use `stdio`:

```yaml
mcp_servers:
  email_imap:
    transport: "stdio"
    command: "email-imap-mcp"
```

### LAN Security Checklist

- Restrict port `8000` with a firewall (on the LXC or Proxmox host) so only Open WebUI / LiteLLM can reach it.
- Plain HTTP sends both the bearer token and email contents in cleartext on the LAN; put **Caddy** or **Nginx** (TLS) in front of it, or connect over **Tailscale** / **WireGuard**.
- Use `--read-only` if write/download tools are not needed, or enable tool-call confirmation in Open WebUI for `email_download_attachment` and `email_save_draft`.

## Configuration

By default, the file is `~/.config/email-imap/config.toml` (Windows: `%APPDATA%/email-imap/config.toml`). Use `--config PATH` to override it.

```toml
[defaults]
account = "personal"
download_dir = "~/Downloads/email-imap"
attachment_roots = ["~/Documents/to-send"]

[accounts.personal]
address = "email@gmail.com"
app_password = "${EMAIL_IMAP_PERSONAL_PASSWORD}"
display_name = "Francesco"
# drafts_folder = "Drafts"   # optional; auto-detected via the \Drafts IMAP flag

[accounts.personal.server]
# Optional for Gmail, iCloud, and Fastmail presets.
# imap_host = "imap.example.com"
# imap_port = 993
# smtp_host = "smtp.example.com"
# smtp_port = 587
```

Supported presets are Gmail, iCloud, and Fastmail. Custom providers (e.g. Zoho: `imap.zoho.eu`/`smtp.zoho.eu`, port 465; use `.com`, `.in`, etc. for your data center) must configure both hosts. Password references are resolved from the environment and are never shown by `accounts` or status output.

## CLI

`check`, `folders`, `search`, `unread`, `starred`, `read UID`, `download UID FILENAME`, `draft`, and `accounts` are available. Mailbox commands accept `--account NAME`, and all commands support `--json` for stable machine-readable output. Search supports `--from`, `--to`, `--subject`, `--text`, `--since`, `--before`, `--unread`, `--starred` (`--flagged`), `--max-results` (default and maximum 50), and `--before-uid`. Search is newest-first and paginated: when more results remain, the response has `next_before_uid`; pass it as `--before-uid` (MCP: `before_uid`) for the next page. `unread` lists every unread INBOX message; it counts first and skips fetching when there are none. `starred` lists starred/flagged messages across the mailbox (using the `\Flagged` or `\All` special-use folder when available, or searching non-Trash/Spam folders with `FLAGGED` on providers like Zoho Mail).

Example:

```sh
email-imap search --account personal --unread --json
email-imap draft --to friend@example.com --subject Hello --body 'Hi!'
```

Attachments to include in a draft must be inside `download_dir` or a configured `attachment_roots` entry. Downloaded names are sanitized and collisions receive a numeric suffix.

## Troubleshooting

Use an app password, not the normal account password. For custom providers verify IMAP/SMTP ports and whether SMTP uses STARTTLS (587) or implicit TLS (465). Configuration errors are reported on stderr with exit code 1.

## Credits

email-imap has been developed as part of [OpenWorker](https://github.com/andrewyng/openworker). It has been extracted and refactor to work as a standalone plugin for Codex. 

## License

This project is licensed under the MIT License.
