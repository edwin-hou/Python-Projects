from email.message import EmailMessage

import pytest

from gmail_code_mcp.extraction import extract_codes, html_to_text, parse_email


@pytest.mark.parametrize(("subject", "body", "expected"), [
    ("Your verification code", "Your verification code is 012345. Expires in 10 minutes.", ["012345"]),
    ("Sign in", "Use 654321 to sign in.", ["654321"]),
    ("123456 is your security code", "", ["123456"]),
    ("Login code: A3B7X", "", ["A3B7X"]),
    ("Email code: 123-456", "", ["123456"]),
    ("Verification", "Your verification code is 123 456", ["123456"]),
    ("Sale", "Order 987654 ships on 2026-11-26. Save 1234 dollars!", []),
    ("Verification code", "Expires in 2026 minutes. Visit https://example.com/code/123456", []),
    ("Security", "Your code is 2026 minutes old.", []),
    ("Verification code: 123456", "Code: 123456. Code: 789012.", ["123456", "789012"]),
    ("Account", "Code: https://example.com/123456", []),
    ("Account", "Code: 123456789012", []),
    ("OTP", "Code: lowercase1", []),
])
def test_candidates(subject, body, expected):
    assert extract_codes(subject, body) == expected


def test_html_ignores_scripts_styles_and_link_attributes():
    value = '<head>Code: 999999</head><style>Code: 888888</style><a href="https://x/777777">Sign in</a><p>Your verification code:</p><b>000123</b>'
    assert extract_codes("", html_to_text(value)) == ["000123"]


def test_mime_ignores_attachments_and_prefers_plain_text():
    msg = EmailMessage()
    msg["From"] = "Example <login@example.com>"
    msg["Subject"] = "Verification"
    msg.set_content("Code: 001234")
    msg.add_alternative("<p>Code: 555555</p>", subtype="html")
    msg.add_attachment(b"Code: 999999", maintype="text", subtype="plain", filename="secret.txt")
    sender, subject, body = parse_email(msg.as_bytes())
    assert sender == "Example <login@example.com>"
    assert extract_codes(subject, body) == ["001234"]


def test_html_only_and_encoded_subject():
    msg = EmailMessage()
    msg["From"] = "login@example.com"
    msg["Subject"] = "Vérification"
    msg.set_content("<div>Security code: <b>004321</b></div>", subtype="html")
    _, subject, body = parse_email(msg.as_bytes())
    assert subject == "Vérification"
    assert extract_codes(subject, body) == ["004321"]


def test_greenhouse_application_format_uses_synthetic_code():
    # Regression for the observed message format; no real email or code is stored.
    body = html_to_text('<p>Copy and paste this code into the security code field on your application:</p>'
                        '<h1>00112233</h1><p>After you enter the code, resubmit your application.</p>'
                        '<footer>Copyright 2026, 18 West 18th Street</footer>')
    assert extract_codes("Security code for your application to Example", body) == ["00112233"]
