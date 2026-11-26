"""Extract code candidates without returning email bodies to the MCP client."""

from __future__ import annotations

import re
from email import policy
from email.parser import BytesParser
from html.parser import HTMLParser

MAX_MESSAGE_BYTES = 3 * 1024 * 1024
MAX_TEXT_CHARS = 160_000


class _VisibleHTML(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.chunks: list[str] = []
        self.hidden_depth = 0

    def handle_starttag(self, tag: str, attrs: list) -> None:
        if tag in {"script", "style", "head"}:
            self.hidden_depth += 1
        if tag in {"br", "p", "div", "tr", "td", "h1", "h2"}:
            self.chunks.append(" ")

    def handle_endtag(self, tag: str) -> None:
        if tag in {"script", "style", "head"} and self.hidden_depth:
            self.hidden_depth -= 1
        if tag in {"p", "div", "tr", "td", "h1", "h2"}:
            self.chunks.append(" ")

    def handle_data(self, data: str) -> None:
        if not self.hidden_depth:
            self.chunks.append(data)


def html_to_text(value: str) -> str:
    parser = _VisibleHTML()
    parser.feed(value[:MAX_TEXT_CHARS])
    return " ".join("".join(parser.chunks).split())[:MAX_TEXT_CHARS]


def parse_email(raw: bytes) -> tuple[str, str, str]:
    """Return sender, subject, and visible text; ignore attachments and quoted mail."""
    if len(raw) > MAX_MESSAGE_BYTES:
        raise ValueError("Message exceeds the parsing size limit.")
    message = BytesParser(policy=policy.default).parsebytes(raw)
    plain: list[str] = []
    html: list[str] = []

    def visit(part) -> None:
        if part.get_content_disposition() == "attachment" or part.get_filename():
            return
        if part.get_content_type() == "message/rfc822":
            return
        if part.is_multipart():
            for child in part.iter_parts():
                visit(child)
            return
        if part.get_content_type() not in {"text/plain", "text/html"}:
            return
        try:
            value = part.get_content()
        except (LookupError, UnicodeError):
            value = (part.get_payload(decode=True) or b"").decode("utf-8", "replace")
        if not isinstance(value, str):
            return
        if part.get_content_type() == "text/plain":
            plain.append(value[:MAX_TEXT_CHARS])
        else:
            html.append(html_to_text(value))

    visit(message)
    # Plain text is normally the same message without HTML navigation and styling.
    body = "\n".join(plain if plain else html)[:MAX_TEXT_CHARS]
    return str(message.get("From", "")), str(message.get("Subject", "")), body


_TOKEN = r"(?<![\w])(?:[0-9]{3}[ -][0-9]{3}|[A-Za-z0-9]{4,10})(?![\w])"
_CODE_LABEL = (
    r"(?:verification|security|authentication|confirmation|login|sign[ -]?in|"
    r"one[ -]?time|password[ -]?reset|access|email)\s+(?:verification\s+)?"
    r"(?:code|password|pin)|(?:otp|passcode)|\bcode\b"
)
_AFTER = re.compile(
    rf"(?:{_CODE_LABEL})\s*(?:is\b|:|=|–|-)?\s*[\[(*]*\s*(?P<code>{_TOKEN})",
    re.IGNORECASE,
)
_BEFORE = re.compile(
    rf"(?P<code>{_TOKEN})\s*(?:is\s+(?:your|the)\s+(?:{_CODE_LABEL})|"
    r"(?:to|for)\s+(?:log[ -]?in|sign[ -]?in|verify|verification|authenticate))",
    re.IGNORECASE,
)
_APPLICATION_FIELD = re.compile(
    rf"\b(?:security|verification)\s+code\s+field\s+(?:on|in)\s+"
    rf"(?:your|the)\s+application\s*:\s*(?P<code>{_TOKEN})",
    re.IGNORECASE,
)


def extract_codes(subject: str, body: str) -> list[str]:
    """Return ordered, deduplicated candidates; never treat an arbitrary number as OTP."""
    text = " ".join((subject + "\n" + body).split())[:MAX_TEXT_CHARS]
    # Numbers inside links, addresses, or tracking parameters are not code candidates.
    text = re.sub(r"https?://\S+|www\.\S+|\b\S+@\S+\b", " ", text)
    candidates: list[tuple[int, str]] = []
    for pattern in (_AFTER, _BEFORE, _APPLICATION_FIELD):
        for match in pattern.finditer(text):
            value = match.group("code").replace(" ", "").replace("-", "")
            if not value.isascii() or not 4 <= len(value) <= 10:
                continue
            if not any(c.isdigit() for c in value):
                continue
            # Reject expiry values, years in sentences, and mixed-case prose.
            if not value.isdigit() and value != value.upper():
                continue
            suffix = text[match.end("code"):match.end("code") + 20]
            if re.match(r"\s*(?:seconds?|minutes?|hours?|days?)\b", suffix, re.I):
                continue
            candidates.append((match.start("code"), value))
    return list(dict.fromkeys(value for _, value in sorted(candidates)))[:5]
