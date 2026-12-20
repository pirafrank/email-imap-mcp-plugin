from __future__ import annotations
import argparse
import hmac
import os
import sys
from .config import load_config
from .core import EmailClient

_LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}


class _StaticTokenVerifier:
    def __init__(self, expected_token: str) -> None:
        self._expected_token_bytes = expected_token.encode("utf-8")

    async def verify_token(self, token: str):
        from mcp.server.auth.provider import AccessToken

        if not token or not hmac.compare_digest(
            token.encode("utf-8"), self._expected_token_bytes
        ):
            return None
        return AccessToken(
            token=token,
            client_id="bearer-client",
            scopes=[],
        )


def _parse_allowed_hosts(values: list[str] | None) -> list[str] | None:
    if not values:
        return None
    hosts = [item.strip() for raw in values for item in raw.split(",") if item.strip()]
    return hosts or None


def create_server(
    config_path=None,
    *,
    host: str = "127.0.0.1",
    port: int = 8000,
    stateless_http: bool = False,
    read_only: bool = False,
    auth_token: str | None = None,
    allowed_hosts: list[str] | None = None,
):
    from mcp.server.auth.settings import AuthSettings
    from mcp.server.fastmcp import FastMCP
    from mcp.server.transport_security import TransportSecuritySettings

    token_verifier = None
    auth = None
    if auth_token:
        issuer_host = f"[{host}]" if ":" in host and not host.startswith("[") else host
        token_verifier = _StaticTokenVerifier(auth_token)
        auth = AuthSettings(
            issuer_url=f"http://{issuer_host}:{port}",
            resource_server_url=None,
            validate_token_resource=False,
        )

    transport_security = None
    if allowed_hosts:
        transport_security = TransportSecuritySettings(
            enable_dns_rebinding_protection=True,
            allowed_hosts=list(allowed_hosts),
        )

    mcp = FastMCP(
        "email-imap",
        host=host,
        port=port,
        stateless_http=stateless_http,
        token_verifier=token_verifier,
        auth=auth,
        transport_security=transport_security,
    )

    def client(): return EmailClient(load_config(config_path))

    @mcp.tool(description="Read-only: list mailbox folders and message counts.")
    def email_list_folders(account: str = "") -> dict: return client().folders(account or None)

    @mcp.tool(description="Read-only: search a mailbox, newest first; never marks messages read. Max 50 per page; if the result has next_before_uid, pass it as before_uid to get the next page. Set starred_only=True to filter for starred/flagged messages.")
    def email_search(account: str = "", folder: str = "INBOX", from_address: str = "", to_address: str = "", subject: str = "", text: str = "", since: str = "", before: str = "", unread_only: bool = False, starred_only: bool = False, max_results: int = 50, before_uid: str = "") -> dict:
        return client().search(account or None, folder, max_results, before_uid, from_address=from_address, to_address=to_address, subject=subject, text=text, since=since, before=before, unread_only=unread_only, starred_only=starred_only)

    @mcp.tool(description="Read-only: list ALL unread INBOX messages (headers only, newest first); counts first and skips fetching if none. Never marks messages read.")
    def email_unread(account: str = "") -> dict: return client().unread(account or None)

    @mcp.tool(description="Read-only: list starred/flagged messages across the mailbox (headers only, newest first); works across providers like Gmail and Zoho Mail. Never marks messages read.")
    def email_starred(account: str = "", max_results: int = 50) -> dict: return client().starred(account or None, max_results)

    @mcp.tool(description="Read-only: read one message by UID with decoded body and attachment metadata.")
    def email_read(uid: str, account: str = "", folder: str = "INBOX") -> dict: return client().read(uid, account or None, folder)

    if not read_only:
        @mcp.tool(description="Risk: downloads an attachment into the configured download directory; requires approval.")
        def email_download_attachment(uid: str, filename: str, account: str = "", folder: str = "INBOX") -> dict: return client().download(uid, filename, account or None, folder)

        @mcp.tool(description="Write: saves a plain-text message to the account's Drafts folder for the user to review. Does NOT send; there is no send tool.")
        def email_save_draft(to: str, subject: str, body: str, account: str = "", cc: str = "", bcc: str = "", reply_to_uid: str = "", folder: str = "INBOX", attachments: list[str] | None = None) -> dict: return client().save_draft(to, subject, body, account or None, cc, bcc, reply_to_uid, folder, attachments)

    return mcp


def main(argv: list[str] | None = None):
    p = argparse.ArgumentParser()
    p.add_argument("--config")
    p.add_argument("--transport", choices=["stdio", "streamable-http", "sse"], default="stdio")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8000)
    p.add_argument("--stateless-http", action="store_true")
    p.add_argument("--read-only", action="store_true")
    p.add_argument("--auth-token", default=None)
    p.add_argument("--allowed-hosts", action="append", default=None)
    args = p.parse_args(argv)

    raw_token = args.auth_token if args.auth_token is not None else os.environ.get("EMAIL_IMAP_MCP_TOKEN")
    auth_token = raw_token or None
    allowed_hosts = _parse_allowed_hosts(args.allowed_hosts)

    if args.transport != "stdio" and args.host not in _LOOPBACK_HOSTS:
        if not auth_token:
            print(
                "Warning: exposing MCP over HTTP on a non-loopback host without EMAIL_IMAP_MCP_TOKEN / --auth-token.",
                file=sys.stderr,
            )
        if not allowed_hosts:
            print(
                "Warning: DNS-rebinding protection is disabled on a non-loopback host without --allowed-hosts; any Host header will be accepted.",
                file=sys.stderr,
            )

    create_server(
        args.config,
        host=args.host,
        port=args.port,
        stateless_http=args.stateless_http,
        read_only=args.read_only,
        auth_token=auth_token,
        allowed_hosts=allowed_hosts,
    ).run(transport=args.transport)

