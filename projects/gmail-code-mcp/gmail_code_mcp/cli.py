"""Local-only setup commands; OAuth never starts as a side effect of a tool call."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
import time

from google.auth.transport.requests import AuthorizedSession
from google_auth_oauthlib.flow import InstalledAppFlow

from .gmail import GmailReader, SCOPES, TOKEN_URI, expected_mailbox, load_credentials, validate_sender
from .storage import ConfigurationError, CredentialStore, _crypt


def validate_client_config(config: dict) -> dict:
    installed = config.get("installed", {})
    if not installed or "web" in config:
        raise ConfigurationError("Use Google's downloaded Desktop app OAuth client JSON.")
    if installed.get("auth_uri") != "https://accounts.google.com/o/oauth2/auth":
        raise ConfigurationError("Only Google's official OAuth authorization endpoint is accepted.")
    if installed.get("token_uri") != TOKEN_URI:
        raise ConfigurationError("Only Google's official OAuth token endpoint is accepted.")
    if not installed.get("client_id", "").endswith(".apps.googleusercontent.com"):
        raise ConfigurationError("The file does not contain a Google OAuth client ID.")
    return config


def authorize(client_path: Path, store: CredentialStore, mailbox: str | None = None) -> None:
    expected = mailbox or expected_mailbox(store)
    if expected:
        expected = validate_sender(expected)
        if "@" not in expected:
            raise ConfigurationError("Choose a full email address for authorization.")
    raw = client_path.read_bytes()
    if client_path.suffix == ".dpapi":
        raw = _crypt(raw, decrypt=True)
    config = validate_client_config(json.loads(raw.decode("utf-8-sig")))
    flow = InstalledAppFlow.from_client_config(config, SCOPES, autogenerate_code_verifier=True)
    pending = CredentialStore("pending-authorization", store.path.parent)
    original_authorization_url = flow.authorization_url

    def publish_url(*args, **kwargs):
        url, state = original_authorization_url(*args, **kwargs)
        pending.save({"url": url, "created_at": time.time()})
        return url, state

    flow.authorization_url = publish_url
    print("Open the following URL in your private Background Browser sign-in window.")
    print("The browser must run on this Windows PC. Do not paste codes or tokens into chat.")
    try:
        account_options = {"login_hint": expected} if expected else {}
        creds = flow.run_local_server(
            host="127.0.0.1", port=0, open_browser=False, timeout_seconds=300,
            authorization_prompt_message="Google authorization URL (local setup only):\n{url}",
            success_message="Gmail Code MCP authorization completed. You may close this window.",
            access_type="offline", prompt="consent", include_granted_scopes="false",
            **account_options,
        )
    finally:
        pending.delete()
    granted = set(creds.granted_scopes or creds.scopes or [])
    if granted != set(SCOPES):
        raise ConfigurationError("Google did not grant exactly read-only Gmail access. Nothing was saved.")
    with AuthorizedSession(creds) as session:
        profile = GmailReader(session).get("/profile")
    mailbox = profile.get("emailAddress", "")
    if not mailbox:
        raise ConfigurationError("Google did not identify the Gmail mailbox. Nothing was saved.")
    if expected and mailbox.lower() != expected:
        raise ConfigurationError(f"Google authorized another mailbox. Choose {expected}; no new authorization was saved.")
    store.save({"credentials": json.loads(creds.to_json()), "mailbox": mailbox})
    print(f"Connected {mailbox} under profile '{store.profile}'. Authorization is encrypted for your Windows user.")


def main() -> None:
    parser = argparse.ArgumentParser(description="Read-only local Gmail verification-code MCP server.")
    sub = parser.add_subparsers(dest="command", required=True)
    auth = sub.add_parser("auth", help="Authorize Gmail with Google in your private browser.")
    auth.add_argument("--client-secrets", type=Path, required=True)
    auth.add_argument("--profile", default="default")
    auth.add_argument("--mailbox", help="Require this exact Gmail address; reject another account.")
    doctor = sub.add_parser("doctor", help="Verify authorization with a read-only Gmail profile request.")
    doctor.add_argument("--profile", default="default")
    disconnect = sub.add_parser("disconnect", help="Delete local saved authorization.")
    disconnect.add_argument("--profile", default="default")
    sub.add_parser("serve", help="Run the MCP stdio server.")
    args = parser.parse_args()
    if args.command == "serve":
        from .server import main as serve
        serve()
        return
    try:
        store = CredentialStore(args.profile)
        if args.command == "auth":
            authorize(args.client_secrets, store, args.mailbox)
        elif args.command == "doctor":
            creds, _ = load_credentials(store)
            with AuthorizedSession(creds) as session:
                result = GmailReader(session).get("/profile")
            print(f"Gmail access verified: {result.get('emailAddress', '(unknown)')}")
        elif args.command == "disconnect":
            store.delete()
            print("Local authorization deleted. To revoke Google's grant too, use https://myaccount.google.com/connections")
    except (ConfigurationError, OSError, ValueError) as exc:
        print(f"Setup failed: {exc if isinstance(exc, ConfigurationError) else 'Check the local client JSON file and file permissions.'}", file=sys.stderr)
        sys.exit(1)
    except Exception:
        print("Google authorization did not complete. Retry the local setup when ready; no secrets are printed.", file=sys.stderr)
        sys.exit(1)
