# Gmail Verification Codes MCP

A Windows-local MCP server that returns recent verification-code candidates from your own Gmail. It exposes `gmail_code_status` and `get_gmail_verification_codes`.

For a browser agent such as Muse, start with [MUSE_HANDOFF.md](MUSE_HANDOFF.md). It covers using an existing Gmail API integration and, when the agent's host supports it, connecting this standalone MCP server. Publishing source does not transfer another application's Google authorization.

The lookup requires one expected sender email address or domain, searches the last 10 minutes by default (maximum 30), and returns codes from at most 3 messages (maximum 5). It returns the sender and arrival time, without message subjects or bodies. All Gmail operations are GET requests. Messages are not sent, deleted, changed, or marked as read.

Google's `gmail.readonly` permission can read mailbox contents; Google does not offer a general-purpose OAuth permission limited to verification codes. The narrower limits are enforced by this server. Sender matching is not proof that the email is authentic. Codes are candidates and can be expired or superseded.

## Install

Requires Windows and Python 3.11+. Extract to a permanent folder, then run from PowerShell:

```powershell
.\setup.ps1
```

Setup creates a Python virtual environment and writes `mcp.local.json` and `codex.local.toml` with the exact local executable path. Merge the relevant server entry into your MCP client's settings. The portable `mcp.json` assumes `.venv` has been created in this folder. Do not upload this as a hosted server: stdio runs on your Windows PC.

If all dependencies are already installed in that environment, `setup.ps1 -Offline` installs only this local package and generates the configurations without contacting a package index.

For a local managed runtime that already supplies compatible dependencies, `setup.ps1 -Offline -DependencyDirectory 'C:\path\to\Lib\site-packages'` adds an explicit local runtime reference inside the virtual environment. Setup verifies the required imports before reporting success. The dependency directory must remain available on that PC; it is not included in the source archive.

On the PC where the OAuth client has already been configured, run `connect-gmail.cmd`, leave the console open, and tell the assistant `running`. It can then open the pending Google consent URL in Background Browser. That temporary URL is stored with Windows encryption and deleted when authorization finishes or times out. Downloaded source archives deliberately exclude this PC's encrypted client configuration and account credentials.

## Authorize Gmail

Create a Google Cloud project, enable the Gmail API, configure a personal OAuth app in Testing mode, add your Gmail address as a test user, and create a **Desktop app** client. Download its client JSON locally. Do not paste it into chat or commit it to source control.

```powershell
.\setup.ps1 -ClientSecrets 'C:\path\to\client_secret.json'
```

The auth command prints a Google authorization URL in the local console and opens no browser automatically. Open the URL using your private Background Browser setup on the same PC. Google redirects to a temporary loopback listener; OAuth state and PKCE protect this flow. Complete any password/MFA prompts directly in that browser. No code or token needs to be pasted into chat.

To select a specific account, pass `auth --mailbox 'you@gmail.com'`. The address is supplied to Google's account chooser and checked against Gmail's profile before authorization is saved. Setting `GMAIL_CODE_MCP_EXPECTED_MAILBOX`, or placing the address in `.private/mailbox.txt`, also makes runtime requests reject saved authorization for another mailbox. Account selection alone does not authorize the app; the Google consent flow must finish.

For an existing install, you can authorize directly:

```powershell
$env:GMAIL_CODE_MCP_DATA_DIR = Join-Path $PWD '.private'
.\.venv\Scripts\python.exe -m gmail_code_mcp auth --client-secrets 'C:\path\to\client_secret.json'
.\.venv\Scripts\python.exe -m gmail_code_mcp doctor
```

`--client-secrets` also accepts a Windows-DPAPI-encrypted `.dpapi` client config. This build's setup uses `.private` inside the install folder for user-bound encrypted credentials. Without `GMAIL_CODE_MCP_DATA_DIR`, the default is `%LOCALAPPDATA%\GmailCodeMCP`. There is no plaintext token fallback. Anyone who can execute code as your Windows user can use your saved authorization; DPAPI does not protect against that.

Google can expire refresh tokens for OAuth apps in Testing mode (commonly after 7 days), and organizational accounts can restrict OAuth apps. Reauthorize locally when requested. Keep the application private unless you separately complete Google's requirements for distribution.

## Use

Example MCP arguments (illustrative domain):

```json
{"sender":"login@example.com","minutes":10,"limit":1,"profile":"default"}
```

The server scans at most 60 matching messages and reports `scan_truncated` and `skipped_messages`. It detects common 4–10 digit codes, six-digit grouped codes, and uppercase alphanumeric codes containing at least one digit. It ignores attachments, script/style text, and link URLs. It may miss other formats, image-only codes, or non-English phrasing; it never invents a code.

Use a specific sender when known. Multiple distinct candidates in one message are flagged `ambiguous`. Code retrieval does not itself authorize an assistant to perform unrelated account actions. The MCP tool instructions restrict use to the user's intended verification flow and treat mail-derived fields as untrusted data.

An optional `subject_contains` parameter performs a literal, case-insensitive subject check. For example, Greenhouse recruiting codes for Stripe use `sender: "no-reply@us.greenhouse-mail.io"` and `subject_contains: "Stripe"`; other employers can share that sender. The extractor supports the application-code format with a code in a separate HTML heading. Tests for that format use synthetic values only.

Codes are returned to your MCP client/model and may therefore be retained in that host's conversation or logs. The server does not write code logs or persist message bodies, and it never prints OAuth tokens to protocol stdout.

## Disconnect

```powershell
$env:GMAIL_CODE_MCP_DATA_DIR = Join-Path $PWD '.private'
.\.venv\Scripts\python.exe -m gmail_code_mcp disconnect
```

This deletes local saved authorization. Revoke the Google-side grant at <https://myaccount.google.com/connections> if desired. For another mailbox, authorize with `--profile work` and pass that profile in tool calls.

## Development

```powershell
python -m pip install -e '.[test]'
python -m pytest -q
```

Tests cover MIME and HTML parsing, false positives, sender/search injection, freshness, bounded pagination, error redaction, DPAPI encryption, and real stdio subprocess requests validated against official MCP SDK models. Tests use synthetic mail and credentials, not your inbox.

The stdio transport uses a serial newline-delimited JSON-RPC loop with official MCP schema models. It supports initialization and stateless discovery, tool listing, tool calls, and ping; no resources, prompts, tasks, or cancellation are advertised. It does not require a listening server or async networking. OAuth setup alone uses a temporary local callback listener.

References: [Gmail Python quickstart](https://developers.google.com/workspace/gmail/api/quickstart/python), [Gmail OAuth scopes](https://developers.google.com/workspace/gmail/api/auth/scopes), [Gmail message listing](https://developers.google.com/workspace/gmail/api/reference/rest/v1/users.messages/list), [official MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk).
