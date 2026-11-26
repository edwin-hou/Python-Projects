import base64
from email.message import EmailMessage

import pytest

from gmail_code_mcp.cli import validate_client_config
from gmail_code_mcp.gmail import GmailReader, credentials_from_record, sender_matches, validate_sender
from gmail_code_mcp.storage import ConfigurationError, CredentialStore, validate_profile


NOW = 1_800_000_000


def message(sender="login@example.com", code="000123", age=5, labels=None):
    msg = EmailMessage()
    msg["From"] = sender
    msg["Subject"] = "PRIVATE SUBJECT NEVER RETURNED"
    msg.set_content(f"Your verification code is {code}. PRIVATE BODY NEVER RETURNED")
    return {"raw": base64.urlsafe_b64encode(msg.as_bytes()).decode().rstrip("="),
            "internalDate": str(int((NOW - age) * 1000)), "labelIds": labels or ["INBOX", "UNREAD"]}


class FakeResponse:
    status_code = 200

    def __init__(self, value):
        self.value = value

    def json(self):
        return self.value


class FakeSession:
    def __init__(self, messages, *, pages=None):
        self.messages = messages
        self.pages = pages
        self.calls = []

    def get(self, url, **kwargs):
        self.calls.append((url, kwargs))
        if url.endswith("/messages"):
            if self.pages is not None:
                return FakeResponse(self.pages[len([c for c in self.calls if c[0].endswith('/messages')]) - 1])
            return FakeResponse({"messages": [{"id": key} for key in self.messages]})
        return FakeResponse(self.messages[url.rsplit("/", 1)[-1]])


def test_filter_freshness_exact_sender_sorting_and_minimal_output():
    session = FakeSession({"old": message(age=601), "new": message(age=2),
                           "older": message(age=40, code="123456"),
                           "spoof": message(sender="login@example.com.attacker.net"),
                           "display": message(sender='"login@example.com" <evil@attacker.net>'),
                           "trash": message(labels=["TRASH"]), "sent": message(labels=["SENT"])})
    result = GmailReader(session).find_codes("login@example.com", now=NOW)
    assert [x["message_id"] for x in result["matches"]] == ["new", "older"]
    assert result["matches"][0]["codes"] == ["000123"]
    assert "PRIVATE" not in str(result)
    assert "UNREAD" not in str(result)
    assert all(c[1]["allow_redirects"] is False for c in session.calls)
    assert all(c[1]["timeout"] == 20 for c in session.calls)


@pytest.mark.parametrize("value", ["example.com OR from:attacker.net", "*", "a@example.com\n-in:anywhere",
                                   "../../secrets", "example.com)", "a@b@example.com"])
def test_reject_query_injection(value):
    with pytest.raises(ValueError):
        validate_sender(value)


def test_sender_domain_boundary():
    assert sender_matches("no-reply@accounts.example.com", "example.com")
    assert not sender_matches("no-reply@evil-example.com", "example.com")
    assert not sender_matches("x@example.com, evil@attacker.com", "example.com")


def test_bounded_pagination_and_truncation():
    pages = [{"messages": [{"id": f"m{i}"} for i in range(n, n + 20)], "nextPageToken": f"page{n}"}
             for n in (0, 20, 40)]
    session = FakeSession({f"m{i}": message(age=i) for i in range(60)}, pages=pages)
    result = GmailReader(session).find_codes("example.com", now=NOW, limit=1)
    assert result["scan_truncated"]
    assert result["scanned_messages"] == 60
    assert len(result["matches"]) == 1
    assert len(session.calls) == 63


@pytest.mark.parametrize(("minutes", "limit"), [(0, 1), (31, 1), (10, 6), (10, True)])
def test_invalid_limits_do_not_call_gmail(minutes, limit):
    session = FakeSession({})
    with pytest.raises(ValueError):
        GmailReader(session).find_codes("example.com", minutes, limit)
    assert not session.calls


def test_upstream_error_is_sanitized():
    class Session:
        def get(self, *args, **kwargs):
            class Response:
                status_code = 403
                text = "VERY PRIVATE TOKEN"
            return Response()
    with pytest.raises(ConfigurationError) as error:
        GmailReader(Session()).find_codes("example.com", now=NOW)
    assert "PRIVATE" not in str(error.value)


def test_bad_message_is_skipped():
    session = FakeSession({"bad": {"raw": "$$$", "internalDate": str(NOW * 1000)}})
    result = GmailReader(session).find_codes("example.com", now=NOW)
    assert result["matches"] == []
    assert result["skipped_messages"] == 1


def test_credentials_cannot_redirect_refresh_to_other_host():
    with pytest.raises(ConfigurationError):
        credentials_from_record({"credentials": {"token_uri": "https://attacker.net/token"}})


def test_oauth_config_rejects_non_google_endpoints():
    with pytest.raises(ConfigurationError):
        validate_client_config({"installed": {"auth_uri": "https://attacker.net/auth"}})


@pytest.mark.parametrize("value", ["../../profile", "x/y", "x\\y", "", "a" * 41])
def test_profile_path_is_contained(value):
    with pytest.raises(ConfigurationError):
        validate_profile(value)


def test_windows_dpapi_roundtrip(tmp_path):
    # Synthetic data only; this test never loads or writes real account credentials.
    store = CredentialStore("test", tmp_path)
    assert store.load() is None
    store.save({"synthetic_token": "not-a-real-refresh-token"})
    assert b"not-a-real-refresh-token" not in store.path.read_bytes()
    assert store.load() == {"synthetic_token": "not-a-real-refresh-token"}
    store.delete()
    assert store.load() is None


def test_literal_subject_filter_distinguishes_shared_sender():
    matching = message(sender="no-reply@us.greenhouse-mail.io", code="00112233")
    other = message(sender="no-reply@us.greenhouse-mail.io", code="88990011")
    # Rebuild only the synthetic subjects; never read a real mailbox in tests.
    for data, company in [(matching, "ExampleCo"), (other, "OtherCo")]:
        raw = base64.urlsafe_b64decode(data["raw"] + "=" * (-len(data["raw"]) % 4))
        raw = raw.replace(b"PRIVATE SUBJECT NEVER RETURNED", f"Security code for {company}".encode())
        data["raw"] = base64.urlsafe_b64encode(raw).decode().rstrip("=")
    session = FakeSession({"match": matching, "other": other})
    result = GmailReader(session).find_codes("us.greenhouse-mail.io", now=NOW,
                                             subject_contains="exampleco")
    assert [item["message_id"] for item in result["matches"]] == ["match"]
    assert result["matches"][0]["codes"] == ["00112233"]


def test_invalid_subject_filter_does_not_call_gmail():
    session = FakeSession({})
    with pytest.raises(ValueError):
        GmailReader(session).find_codes("example.com", subject_contains="bad\nsubject")
    assert not session.calls
