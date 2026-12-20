import os
from pathlib import Path
import pytest

from email_imap.config import ConfigError, load_config, resolve_servers
from email_imap.core import EmailClient, build_search_criteria, extract_text_body
from email.message import EmailMessage

def test_presets_custom_and_dates():
    servers, error = resolve_servers({"address": "x@fastmail.com"})
    assert not error and servers.smtp_port == 465
    servers, error = resolve_servers({"address": "x@example.test", "imap_host": "i", "smtp_host": "s", "imap_port": 1993})
    assert not error and servers.imap_port == 1993
    criteria, error = build_search_criteria(text="café", since="2026-02-03")
    assert not error and criteria.startswith(b"CHARSET UTF-8")
    assert build_search_criteria(since="2026-02-31")[0] is None

def test_config_env_and_no_secret_leak(tmp_path, monkeypatch):
    monkeypatch.setenv("EMAIL_TEST_PASSWORD", "secret-value")
    path = tmp_path / "config.toml"
    path.write_text('''[defaults]\naccount = "work"\ndownload_dir = "~/Downloads/mail"\n[accounts.work]\naddress = "me@example.test"\napp_password = "${EMAIL_TEST_PASSWORD}"\n[accounts.work.server]\nimap_host = "imap.example.test"\nsmtp_host = "smtp.example.test"\n''')
    config = load_config(path)
    assert config.account().app_password == "secret-value"
    assert "secret-value" not in repr({"address": config.account().address})
    monkeypatch.delenv("EMAIL_TEST_PASSWORD")
    with pytest.raises(ConfigError, match="unresolved"):
        load_config(path)

class FakeIMAP:
    def __init__(self, *_): self.calls = []
    def login(self, *_): return ("OK", [])
    def select(self, folder, readonly=False): self.calls.append(("select", folder, readonly)); return ("OK", [b"1"])
    def uid(self, command, uid, payload=None):
        self.calls.append((command, uid, payload))
        if command == "SEARCH": return ("OK", [b"1 2"])
        msg = EmailMessage(); msg["From"] = "sender@example.test"; msg["Subject"] = "Hello"; msg.set_content("body")
        return ("OK", [(b"FLAGS (\\Seen) BODYSTRUCTURE", msg.as_bytes())])
    def logout(self): pass

def test_reads_are_readonly_and_peek(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text('''[accounts.a]\naddress = "me@example.test"\napp_password = "pw"\n[accounts.a.server]\nimap_host = "imap.example.test"\nsmtp_host = "smtp.example.test"\n''')
    made = []
    def factory(*args):
        value = FakeIMAP(*args); made.append(value); return value
    client = EmailClient(load_config(path), imap_factory=factory)
    assert client.read("1", "a")["body"] == "body\n"
    assert made[0].calls[0] == ("select", '"INBOX"', True)
    assert made[0].calls[1][2] == "(BODY.PEEK[])"


def test_check_reports_inbox_unread_count(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text('''[accounts.a]\naddress = "me@example.test"\napp_password = "pw"\n[accounts.a.server]\nimap_host = "i"\nsmtp_host = "s"\n''')
    class SMTP:
        def login(self, *_): pass
        def quit(self): pass
    made = []
    def factory(*args):
        made.append(FakeIMAP(*args)); return made[-1]
    result = EmailClient(load_config(path), imap_factory=factory, smtp_factory=lambda *_: SMTP()).check("a")
    assert result["unread_inbox"] == 2
    assert made[0].calls[0] == ("select", '"INBOX"', True)
    assert ("SEARCH", "UNSEEN", None) in made[0].calls

def test_save_draft_appends_to_drafts_and_never_sends(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text('''[accounts.a]\naddress = "me@example.test"\napp_password = "pw"\n[accounts.a.server]\nimap_host = "imap.example.test"\nsmtp_host = "smtp.example.test"\n''')
    class DraftIMAP(FakeIMAP):
        def list(self): return ("OK", [b'(\\HasNoChildren) "/" "INBOX"', b'(\\HasNoChildren \\Drafts) "/" "Entwuerfe"'])
        def append(self, *args): self.calls.append(("append", *args)); return ("OK", [])
    imap = DraftIMAP()
    def no_smtp(*_): raise AssertionError("SMTP must not be used")
    client = EmailClient(load_config(path), imap_factory=lambda *_: imap, smtp_factory=no_smtp)
    result = client.save_draft("you@example.test", "Hi", "body")
    assert result["ok"] and result["sent"] is False and result["folder"] == "Entwuerfe"
    call = [c for c in imap.calls if c[0] == "append"][0]
    assert call[1] == '"Entwuerfe"' and call[2] == "(\\Draft)" and b"Subject: Hi" in call[4]
    assert not hasattr(client, "send")

def test_save_draft_reply_unfolds_folded_references(tmp_path):
    # Regression: a folded References header (CRLF + tab) in the original raised
    # ValueError ("Header values may not contain linefeed...") before APPEND.
    path = tmp_path / "config.toml"
    path.write_text('''[accounts.a]\naddress = "me@example.test"\napp_password = "pw"\n[accounts.a.server]\nimap_host = "imap.example.test"\nsmtp_host = "smtp.example.test"\n''')
    class ReplyIMAP(FakeIMAP):
        def list(self): return ("OK", [b'(\\HasNoChildren) "/" "INBOX"', b'(\\HasNoChildren \\Drafts) "/" "Drafts"'])
        def append(self, *args): self.calls.append(("append", *args)); return ("OK", [])
        def uid(self, command, uid, payload=None):
            self.calls.append((command, uid, payload))
            raw = (b"Message-ID: <parent@zoho.eu>\r\n"
                   b"References: <a@x> <b@x> <c@x>\r\n"
                   b"\t<d@x> <e@x>\r\n"
                   b"Subject: Hello\r\n\r\n")
            return ("OK", [(b"HEADER.FIELDS", raw)])
    imap = ReplyIMAP()
    client = EmailClient(load_config(path), imap_factory=lambda *_: imap, smtp_factory=lambda *_: (_ for _ in ()).throw(AssertionError("SMTP must not be used")))
    result = client.save_draft("you@example.test", "", "body", reply_to_uid="45131")
    assert result["ok"] and result["subject"] == "Re: Hello"
    payload = [c for c in imap.calls if c[0] == "append"][0][4]
    assert b"In-Reply-To: <parent@zoho.eu>" in payload
    assert b"References: <a@x> <b@x> <c@x> <d@x> <e@x> <parent@zoho.eu>" in payload
    assert b"\t" not in payload.split(b"\r\n\r\n", 1)[0]

def test_save_draft_reply_unfolds_folded_subject(tmp_path):
    # Regression: a folded Subject also raised the same linefeed ValueError when
    # deriving the reply subject from the original message.
    path = tmp_path / "config.toml"
    path.write_text('''[accounts.a]\naddress = "me@example.test"\napp_password = "pw"\n[accounts.a.server]\nimap_host = "imap.example.test"\nsmtp_host = "smtp.example.test"\n''')
    class ReplyIMAP(FakeIMAP):
        def list(self): return ("OK", [b'(\\HasNoChildren) "/" "INBOX"', b'(\\HasNoChildren \\Drafts) "/" "Drafts"'])
        def append(self, *args): self.calls.append(("append", *args)); return ("OK", [])
        def uid(self, command, uid, payload=None):
            self.calls.append((command, uid, payload))
            raw = (b"Message-ID: <parent@zoho.eu>\r\n"
                   b"Subject: Hello\r\n world\r\n\r\n")
            return ("OK", [(b"HEADER.FIELDS", raw)])
    imap = ReplyIMAP()
    client = EmailClient(load_config(path), imap_factory=lambda *_: imap, smtp_factory=lambda *_: (_ for _ in ()).throw(AssertionError("SMTP must not be used")))
    result = client.save_draft("you@example.test", "", "body", reply_to_uid="45131")
    assert result["ok"] and result["subject"] == "Re: Hello world"
    payload = [c for c in imap.calls if c[0] == "append"][0][4]
    assert b"Subject: Re: Hello world" in payload.split(b"\r\n\r\n", 1)[0]

def _cfg(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text('''[accounts.a]\naddress = "me@example.test"\napp_password = "pw"\n[accounts.a.server]\nimap_host = "imap.example.test"\nsmtp_host = "smtp.example.test"\n''')
    return load_config(path)

class ManyIMAP(FakeIMAP):
    def __init__(self, n, *_): super().__init__(); self.n = n
    def uid(self, command, uid, payload=None):
        if command == "SEARCH": return ("OK", [" ".join(str(i) for i in range(1, self.n + 1)).encode()])
        return super().uid(command, uid, payload)

def test_search_paginates_50_at_a_time(tmp_path):
    client = EmailClient(_cfg(tmp_path), imap_factory=lambda *_: ManyIMAP(120))
    first = client.search(max_results=500)
    assert len(first["messages"]) == 50 and first["messages"][0]["uid"] == "120" and first["next_before_uid"] == "71"
    second = client.search(max_results=50, before_uid=first["next_before_uid"])
    assert second["messages"][0]["uid"] == "70" and second["next_before_uid"] == "21"
    last = client.search(before_uid=second["next_before_uid"])
    assert len(last["messages"]) == 20 and "next_before_uid" not in last

def test_unread_counts_then_skips_fetch_when_empty(tmp_path):
    imap = ManyIMAP(0); imap.uid = lambda c, u, p=None: (imap.calls.append((c, u, p)) or ("OK", [b""]))
    result = EmailClient(_cfg(tmp_path), imap_factory=lambda *_: imap).unread()
    assert result["unread"] == 0 and result["messages"] == [] and all(c[0] == "SEARCH" for c in imap.calls if c[0] in ("SEARCH", "FETCH"))
    result = EmailClient(_cfg(tmp_path), imap_factory=lambda *_: ManyIMAP(70)).unread()
    assert result["unread"] == 70 and len(result["messages"]) == 70

def test_search_starred_only_and_summary_flag(tmp_path):
    assert build_search_criteria(starred_only=True) == (b"FLAGGED", "")
    assert build_search_criteria(flagged_only=True) == (b"FLAGGED", "")
    assert build_search_criteria(unread_only=True, starred_only=True) == (b"UNSEEN FLAGGED", "")
    class FlaggedIMAP(FakeIMAP):
        def uid(self, command, uid, payload=None):
            self.calls.append((command, uid, payload))
            if command == "SEARCH": return ("OK", [b"5"])
            msg = EmailMessage(); msg["From"] = "a@b.test"; msg["Subject"] = "Star"; msg.set_content("x")
            return ("OK", [(b"FLAGS (\\Seen \\Flagged) BODYSTRUCTURE", msg.as_bytes())])
    imap = FlaggedIMAP()
    res = EmailClient(_cfg(tmp_path), imap_factory=lambda *_: imap).search(starred_only=True)
    assert ("SEARCH", b"FLAGGED", None) in imap.calls
    assert res["messages"][0]["starred"] is True and res["messages"][0]["unread"] is False

def test_starred_gmail_special_use_folder(tmp_path):
    class GmailIMAP(FakeIMAP):
        def list(self):
            return ("OK", [b'(\\HasNoChildren) "/" "INBOX"', b'(\\HasNoChildren \\Flagged) "/" "[Gmail]/Starred"', b'(\\HasNoChildren \\All) "/" "[Gmail]/All Mail"'])
        def uid(self, command, uid, payload=None):
            self.calls.append((command, uid, payload))
            if command == "SEARCH": return ("OK", [b"10 11"])
            msg = EmailMessage(); msg["From"] = "a@b.test"; msg["Subject"] = "Starred"; msg["Date"] = "Mon, 01 Jan 2026 10:00:00 +0000"; msg.set_content("x")
            return ("OK", [(b"FLAGS (\\Seen \\Flagged) BODYSTRUCTURE", msg.as_bytes())])
    imap = GmailIMAP()
    res = EmailClient(_cfg(tmp_path), imap_factory=lambda *_: imap).starred()
    assert res["ok"] and res["starred"] == 2 and res["folder"] == "[Gmail]/Starred"
    assert [c for c in imap.calls if c[0] == "select"] == [("select", '"[Gmail]/Starred"', True)]
    assert ("SEARCH", "ALL", None) in imap.calls
    assert res["messages"][0]["folder"] == "[Gmail]/Starred"

def test_starred_zoho_scans_non_trash_folders_and_sorts(tmp_path):
    class ZohoIMAP(FakeIMAP):
        def __init__(self): super().__init__(); self.current = None
        def list(self):
            return ("OK", [b'(\\HasNoChildren) "/" "INBOX"', b'(\\HasNoChildren) "/" "Work"', b'(\\HasNoChildren) "/" "Empty"', b'(\\HasNoChildren \\Trash) "/" "Trash"', b'(\\HasNoChildren \\Junk) "/" "Spam"'])
        def select(self, folder, readonly=False):
            self.current = folder.strip('"')
            return super().select(folder, readonly=readonly)
        def uid(self, command, uid, payload=None):
            self.calls.append((command, uid, payload))
            if command == "SEARCH":
                if self.current == "INBOX": return ("OK", [b"1"])
                if self.current == "Work": return ("OK", [b"2"])
                return ("OK", [b""])
            msg = EmailMessage(); msg["From"] = "a@b.test"
            if self.current == "INBOX":
                msg["Subject"] = "Older"; msg["Date"] = "Mon, 01 Jan 2026 10:00:00 +0000"
            else:
                msg["Subject"] = "Newer"; msg["Date"] = "Tue, 02 Jan 2026 10:00:00 +0000"
            msg.set_content("x")
            return ("OK", [(b"FLAGS (\\Flagged) BODYSTRUCTURE", msg.as_bytes())])
    imap = ZohoIMAP()
    res = EmailClient(_cfg(tmp_path), imap_factory=lambda *_: imap).starred()
    selected = [c[1] for c in imap.calls if c[0] == "select"]
    assert selected == ['"INBOX"', '"Work"', '"Empty"']
    assert res["starred"] == 2
    assert [(m["subject"], m["folder"]) for m in res["messages"]] == [("Newer", "Work"), ("Older", "INBOX")]

def test_mcp_and_cli_expose_starred(tmp_path, monkeypatch, capsys):
    from email_imap import cli, mcp_server
    cfg_path = tmp_path / "config.toml"
    cfg_path.write_text('''[accounts.a]\naddress = "me@example.test"\napp_password = "pw"\n[accounts.a.server]\nimap_host = "imap.example.test"\nsmtp_host = "smtp.example.test"\n''')
    server = mcp_server.create_server(str(cfg_path))
    tool_names = set(server._tool_manager._tools.keys())
    assert {"email_search", "email_starred"}.issubset(tool_names)
    called = {}
    monkeypatch.setattr(cli.EmailClient, "search", lambda self, *a, **kw: (called.update(kw) or {"ok": True, "total_matches": 0, "messages": []}))
    monkeypatch.setattr(cli.EmailClient, "starred", lambda self, account=None, max_results=50: {"ok": True, "starred": 0, "messages": []})
    assert cli.main(["--config", str(cfg_path), "search", "--flagged"]) if False else cli.main(["search", "--config", str(cfg_path), "--flagged"]) == 0
    assert called["starred_only"] is True
    assert cli.main(["starred", "--config", str(cfg_path)]) == 0
    assert "0 starred" in capsys.readouterr().out
