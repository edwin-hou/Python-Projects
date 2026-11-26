"""Bounded Gmail GET requests using the official Google authentication library."""

from __future__ import annotations

import base64
from datetime import datetime, timezone
from email.utils import getaddresses
import json
import os
import re
import time
from urllib.parse import quote

from google.auth.exceptions import GoogleAuthError
from google.auth.transport.requests import AuthorizedSession, Request
from google.oauth2.credentials import Credentials
from requests import RequestException

from .extraction import MAX_MESSAGE_BYTES, extract_codes, parse_email
from .storage import ConfigurationError, CredentialStore

SCOPES = ["https://www.googleapis.com/auth/gmail.readonly"]
GMAIL_ROOT = "https://gmail.googleapis.com/gmail/v1/users/me"
TOKEN_URI = "https://oauth2.googleapis.com/token"
MAX_SCANNED = 60


def validate_subject_filter(value: str | None) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip() or len(value) > 120:
        raise ValueError("subject_contains must contain 1-120 characters.")
    if any(ord(char) < 32 or ord(char) == 127 for char in value):
        raise ValueError("subject_contains cannot contain control characters.")
    return value.strip()


def expected_mailbox(store: CredentialStore) -> str | None:
    value = os.environ.get("GMAIL_CODE_MCP_EXPECTED_MAILBOX", "").strip()
    settings_path = store.path.parent / "mailbox.txt"
    if not value and settings_path.exists():
        value = settings_path.read_text(encoding="utf-8-sig").strip()
    if not value:
        return None
    if "@" not in value:
        raise ConfigurationError("The configured Gmail mailbox must be an email address.")
    try:
        return validate_sender(value)
    except ValueError as exc:
        raise ConfigurationError("The configured Gmail mailbox is invalid.") from exc


def validate_sender(sender: str) -> str:
    value = sender.strip().lower()
    # Accept only one mailbox or domain, never Gmail search operators or wildcards.
    domain = r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}"
    if len(value) > 254 or not re.fullmatch(rf"(?:[a-z0-9._%+-]+@)?{domain}", value):
        raise ValueError("sender must be one exact email address or domain, such as login@example.com or example.com.")
    return value


def sender_matches(header: str, expected: str) -> bool:
    addresses = getaddresses([header])
    if len(addresses) != 1:
        return False
    actual = addresses[0][1].lower()
    if "@" in expected:
        return actual == expected
    domain = actual.rpartition("@")[2]
    return domain == expected or domain.endswith("." + expected)


def credentials_from_record(record: dict) -> Credentials:
    info = record.get("credentials", {})
    if info.get("token_uri") != TOKEN_URI or set(info.get("scopes", [])) != set(SCOPES):
        raise ConfigurationError("Stored authorization must use only Google's read-only Gmail scope. Reauthorize locally.")
    if not info.get("client_id", "").endswith(".apps.googleusercontent.com"):
        raise ConfigurationError("Stored OAuth client is not a Google client.")
    return Credentials.from_authorized_user_info(info, SCOPES)


def load_credentials(store: CredentialStore) -> tuple[Credentials, dict]:
    record = store.load()
    if record is None:
        raise ConfigurationError("Gmail is not connected. Run the local 'auth' command first; never paste tokens into chat.")
    expected = expected_mailbox(store)
    if expected and record.get("mailbox", "").lower() != expected:
        raise ConfigurationError(f"Saved authorization belongs to another mailbox. Authorize {expected} locally.")
    creds = credentials_from_record(record)
    if not creds.valid:
        if not creds.refresh_token:
            raise ConfigurationError("Gmail authorization expired. Run the local 'auth' command again.")
        try:
            creds.refresh(Request())
        except (GoogleAuthError, RequestException) as exc:
            raise ConfigurationError("Google authorization could not be refreshed. Reconnect using the local 'auth' command.") from exc
        record["credentials"] = json.loads(creds.to_json())
        store.save(record)
    return creds, record


class GmailReader:
    def __init__(self, session):
        self.session = session

    def get(self, suffix: str, params: dict | None = None) -> dict:
        try:
            response = self.session.get(GMAIL_ROOT + suffix, params=params, timeout=20,
                                        allow_redirects=False)
        except (RequestException, GoogleAuthError) as exc:
            raise ConfigurationError("Gmail connection failed. No messages were changed.") from exc
        if response.status_code != 200:
            # Never propagate an upstream body or exception containing tokens/mail data.
            if response.status_code in {401, 403}:
                raise ConfigurationError("Google denied access. Check Gmail API enablement and local authorization.")
            if response.status_code == 429:
                raise ConfigurationError("Google rate limited this request. Try again later.")
            raise ConfigurationError(f"Gmail returned HTTP {response.status_code}. No messages were changed.")
        try:
            result = response.json()
            if not isinstance(result, dict):
                raise ValueError()
            return result
        except ValueError as exc:
            raise ConfigurationError("Gmail returned an invalid response.") from exc

    def find_codes(self, sender: str, minutes: int = 10, limit: int = 3,
                   *, now: float | None = None, subject_contains: str | None = None) -> dict:
        expected = validate_sender(sender)
        required_subject = validate_subject_filter(subject_contains)
        if type(minutes) is not int or not 1 <= minutes <= 30:
            raise ValueError("minutes must be an integer from 1 to 30.")
        if type(limit) is not int or not 1 <= limit <= 5:
            raise ValueError("limit must be an integer from 1 to 5.")
        current = time.time() if now is None else now
        cutoff = current - minutes * 60
        query = f"after:{int(cutoff) - 1} from:({expected}) -in:sent -in:drafts"
        refs: list[dict] = []
        page_token = None
        truncated = False
        for _ in range(3):
            params = {"q": query, "maxResults": 20, "includeSpamTrash": "false"}
            if page_token:
                params["pageToken"] = page_token
            listing = self.get("/messages", params)
            refs.extend(listing.get("messages", [])[:20])
            page_token = listing.get("nextPageToken")
            if not page_token:
                break
        truncated = bool(page_token)
        found = []
        skipped = 0
        for ref in refs[:MAX_SCANNED]:
            message_id = ref.get("id", "")
            if not re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", message_id):
                skipped += 1
                continue
            data = self.get(f"/messages/{message_id}", {"format": "raw"})
            try:
                received = int(data.get("internalDate", 0)) / 1000
                if not cutoff <= received <= current + 60:
                    continue
                if set(data.get("labelIds", [])) & {"SPAM", "TRASH", "DRAFT", "SENT"}:
                    continue
                encoded = data.get("raw", "")
                if not isinstance(encoded, str) or len(encoded) > (MAX_MESSAGE_BYTES * 4 // 3 + 4):
                    skipped += 1
                    continue
                raw = base64.b64decode(encoded + "=" * (-len(encoded) % 4), altchars=b"-_", validate=True)
                header, subject, body = parse_email(raw)
                if not sender_matches(header, expected):
                    continue
                if required_subject and required_subject.casefold() not in subject.casefold():
                    continue
                codes = extract_codes(subject, body)
                if codes:
                    address = getaddresses([header])[0][1].lower()
                    found.append({"message_id": message_id, "sender": address,
                                  "received_at": datetime.fromtimestamp(received, timezone.utc).isoformat(),
                                  "age_seconds": max(0, int(current - received)),
                                  "codes": codes, "ambiguous": len(codes) > 1,
                                  "gmail_url": f"https://mail.google.com/mail/u/0/#all/{message_id}",
                                  "_received": received})
            except (ValueError, TypeError, KeyError, IndexError):
                skipped += 1
        found.sort(key=lambda item: item["_received"], reverse=True)
        for item in found:
            del item["_received"]
        return {"matches": found[:limit], "scanned_messages": len(refs),
                "skipped_messages": skipped, "scan_truncated": truncated,
                "window_minutes": minutes,
                "note": "Candidates may be expired or superseded. Sender matching does not authenticate an email's origin."}


def get_codes(sender: str, minutes: int, limit: int, profile: str,
              subject_contains: str | None = None) -> dict:
    # Reject invalid arguments before loading credentials or making any network request.
    validate_sender(sender)
    validate_subject_filter(subject_contains)
    if type(minutes) is not int or not 1 <= minutes <= 30 or type(limit) is not int or not 1 <= limit <= 5:
        raise ValueError("Use minutes 1-30 and limit 1-5.")
    store = CredentialStore(profile)
    creds, record = load_credentials(store)
    with AuthorizedSession(creds) as session:
        result = GmailReader(session).find_codes(sender, minutes, limit, subject_contains=subject_contains)
    # Persist any automatic Google-library refresh, encrypted at rest.
    updated = json.loads(creds.to_json())
    if updated != record["credentials"]:
        record["credentials"] = updated
        store.save(record)
    result["profile"] = profile
    result["mailbox"] = record.get("mailbox", "")
    for item in result["matches"]:
        item["gmail_url"] = ("https://mail.google.com/mail/?authuser=" +
                             quote(result["mailbox"], safe="") + "#all/" + item["message_id"])
    return result
