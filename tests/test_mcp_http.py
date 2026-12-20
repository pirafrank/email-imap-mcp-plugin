import asyncio
import pytest
from starlette.testclient import TestClient

from email_imap.mcp_server import (
    _StaticTokenVerifier,
    _parse_allowed_hosts,
    create_server,
    main,
)

ALL_TOOLS = {
    "email_list_folders",
    "email_search",
    "email_unread",
    "email_starred",
    "email_read",
    "email_download_attachment",
    "email_save_draft",
}
READ_ONLY_TOOLS = {
    "email_list_folders",
    "email_search",
    "email_unread",
    "email_starred",
    "email_read",
}

INIT_PAYLOAD = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {
        "protocolVersion": "2025-03-26",
        "capabilities": {},
        "clientInfo": {"name": "test-client", "version": "0.1.0"},
    },
}


def _tool_names(server) -> set[str]:
    tools = asyncio.run(server.list_tools())
    return {t.name for t in tools}


def test_tool_registration_default_and_read_only():
    assert _tool_names(create_server()) == ALL_TOOLS
    assert _tool_names(create_server(read_only=True)) == READ_ONLY_TOOLS


def test_settings_propagation_and_allowed_hosts():
    default_server = create_server()
    assert default_server.settings.host == "127.0.0.1"
    assert default_server.settings.port == 8000
    assert default_server.settings.stateless_http is False
    assert default_server.settings.auth is None
    assert default_server._token_verifier is None

    configured = create_server(
        host="0.0.0.0",
        port=9000,
        stateless_http=True,
        auth_token="secret-token",
        allowed_hosts=["192.168.1.50:9000", "email-mcp.lan:9000"],
    )
    assert configured.settings.host == "0.0.0.0"
    assert configured.settings.port == 9000
    assert configured.settings.stateless_http is True
    assert configured.settings.transport_security is not None
    assert configured.settings.transport_security.enable_dns_rebinding_protection is True
    assert configured.settings.transport_security.allowed_hosts == [
        "192.168.1.50:9000",
        "email-mcp.lan:9000",
    ]
    assert configured.settings.auth is not None
    assert configured._token_verifier is not None


def test_parse_allowed_hosts():
    assert _parse_allowed_hosts(None) is None
    assert _parse_allowed_hosts([]) is None
    assert _parse_allowed_hosts([" , "]) is None
    assert _parse_allowed_hosts(["192.168.1.50:8000, email-mcp.lan:8000", "localhost:8000"]) == [
        "192.168.1.50:8000",
        "email-mcp.lan:8000",
        "localhost:8000",
    ]


def test_static_token_verifier():
    verifier = _StaticTokenVerifier("super-secret")
    valid = asyncio.run(verifier.verify_token("super-secret"))
    assert valid is not None and valid.token == "super-secret"
    assert asyncio.run(verifier.verify_token("wrong")) is None
    assert asyncio.run(verifier.verify_token("super-secret-extra")) is None
    assert asyncio.run(verifier.verify_token("")) is None
    assert asyncio.run(verifier.verify_token("é")) is None


def test_main_defaults_and_env_precedence(monkeypatch):
    calls = []

    class FakeServer:
        def run(self, *, transport):
            calls.append(("run", transport))

    def fake_create_server(config_path, **kwargs):
        calls.append(("create", config_path, kwargs))
        return FakeServer()

    monkeypatch.setattr("email_imap.mcp_server.create_server", fake_create_server)
    monkeypatch.delenv("EMAIL_IMAP_MCP_TOKEN", raising=False)

    main([])
    assert calls[-2][2]["auth_token"] is None
    assert calls[-1] == ("run", "stdio")

    monkeypatch.setenv("EMAIL_IMAP_MCP_TOKEN", "env-token")
    main(
        [
            "--transport",
            "streamable-http",
            "--host",
            "0.0.0.0",
            "--port",
            "8123",
            "--stateless-http",
            "--read-only",
            "--allowed-hosts",
            "192.168.1.50:8123, email-mcp.lan:8123",
            "--allowed-hosts",
            "127.0.0.1:8123",
        ]
    )
    assert calls[-2][2] == {
        "host": "0.0.0.0",
        "port": 8123,
        "stateless_http": True,
        "read_only": True,
        "auth_token": "env-token",
        "allowed_hosts": [
            "192.168.1.50:8123",
            "email-mcp.lan:8123",
            "127.0.0.1:8123",
        ],
    }
    assert calls[-1] == ("run", "streamable-http")

    main(["--transport", "streamable-http", "--auth-token", "cli-token"])
    assert calls[-2][2]["auth_token"] == "cli-token"

    main(["--transport", "streamable-http", "--auth-token", ""])
    assert calls[-2][2]["auth_token"] is None


def test_main_warns_on_non_loopback_without_token(monkeypatch, capsys):
    class FakeServer:
        def run(self, *, transport):
            pass

    monkeypatch.setattr("email_imap.mcp_server.create_server", lambda *a, **kw: FakeServer())
    monkeypatch.delenv("EMAIL_IMAP_MCP_TOKEN", raising=False)

    main(["--transport", "streamable-http", "--host", "0.0.0.0"])
    captured = capsys.readouterr()
    assert "Warning:" in captured.err
    assert "EMAIL_IMAP_MCP_TOKEN" in captured.err
    assert "--allowed-hosts" in captured.err


def test_http_bearer_auth_and_allowed_hosts():
    server = create_server(
        host="0.0.0.0",
        port=8000,
        stateless_http=True,
        auth_token="test-token",
        allowed_hosts=["email-mcp.lan:8000"],
    )
    app = server.streamable_http_app()
    headers = {
        "Accept": "application/json, text/event-stream",
        "Host": "email-mcp.lan:8000",
    }

    with TestClient(app) as client:
        # Missing token -> 401
        resp = client.post("/mcp", json=INIT_PAYLOAD, headers=headers)
        assert resp.status_code == 401

        # Wrong token -> 401
        resp = client.post(
            "/mcp",
            json=INIT_PAYLOAD,
            headers={**headers, "Authorization": "Bearer wrong-token"},
        )
        assert resp.status_code == 401

        # Valid token + allowed Host -> 200
        resp = client.post(
            "/mcp",
            json=INIT_PAYLOAD,
            headers={**headers, "Authorization": "Bearer test-token"},
        )
        assert resp.status_code == 200
        assert "email-imap" in resp.text

        # Valid token + disallowed Host -> 421
        resp = client.post(
            "/mcp",
            json=INIT_PAYLOAD,
            headers={
                **headers,
                "Host": "evil.example:8000",
                "Authorization": "Bearer test-token",
            },
        )
        assert resp.status_code == 421
