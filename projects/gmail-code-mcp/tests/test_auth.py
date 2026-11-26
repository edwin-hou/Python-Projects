import json
from pathlib import Path

import pytest

from gmail_code_mcp import cli
from gmail_code_mcp.gmail import SCOPES, TOKEN_URI
from gmail_code_mcp.storage import ConfigurationError, CredentialStore


@pytest.mark.parametrize("requested_mailbox", [None, "synthetic@example.com", "wrong@example.com"])
def test_authorization_is_local_pkce_readonly_and_encrypted(tmp_path, monkeypatch, requested_mailbox):
    config = {"installed": {"client_id": "synthetic.apps.googleusercontent.com",
                           "auth_uri": "https://accounts.google.com/o/oauth2/auth",
                           "token_uri": TOKEN_URI, "client_secret": "synthetic-not-a-secret"}}
    client_path = tmp_path / "client.json"
    client_path.write_text(json.dumps(config))
    store = CredentialStore("test", tmp_path)
    observed = {}

    class Credentials:
        granted_scopes = SCOPES

        def to_json(self):
            return json.dumps({"token": "synthetic-token", "scopes": SCOPES})

    class Flow:
        def authorization_url(self, **kwargs):
            return "https://accounts.google.com/o/oauth2/auth?synthetic=true", "synthetic-state"

        def run_local_server(self, **kwargs):
            observed.update(kwargs)
            self.authorization_url()
            pending = CredentialStore("pending-authorization", tmp_path).load()
            assert pending["url"].startswith("https://accounts.google.com/")
            return Credentials()

    def from_config(actual, scopes, **kwargs):
        assert actual == config
        assert scopes == SCOPES
        assert kwargs["autogenerate_code_verifier"] is True
        return Flow()

    class Session:
        def __init__(self, creds):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

    class Reader:
        def __init__(self, session):
            pass

        def get(self, suffix):
            assert suffix == "/profile"
            return {"emailAddress": "synthetic@example.com"}

    monkeypatch.setattr(cli.InstalledAppFlow, "from_client_config", from_config)
    monkeypatch.setattr(cli, "AuthorizedSession", Session)
    monkeypatch.setattr(cli, "GmailReader", Reader)
    if requested_mailbox == "wrong@example.com":
        with pytest.raises(ConfigurationError, match="another mailbox"):
            cli.authorize(client_path, store, requested_mailbox)
        assert store.load() is None
        assert CredentialStore("pending-authorization", tmp_path).load() is None
        assert observed["login_hint"] == requested_mailbox
        return
    cli.authorize(client_path, store, requested_mailbox)
    assert observed["host"] == "127.0.0.1"
    assert observed["port"] == 0
    assert observed["open_browser"] is False
    assert observed["include_granted_scopes"] == "false"
    if requested_mailbox:
        assert observed["login_hint"] == requested_mailbox
    assert CredentialStore("pending-authorization", tmp_path).load() is None
    assert store.load()["mailbox"] == "synthetic@example.com"
    assert b"synthetic-token" not in store.path.read_bytes()


def test_wrong_saved_mailbox_is_rejected_before_access(tmp_path):
    from gmail_code_mcp.gmail import load_credentials
    (tmp_path / "mailbox.txt").write_text("desired@example.com")
    store = CredentialStore("default", tmp_path)
    store.save({"mailbox": "other@example.com", "credentials": {}})
    with pytest.raises(ConfigurationError, match="another mailbox"):
        load_credentials(store)
