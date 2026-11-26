$ErrorActionPreference = 'Stop'
$projectRoot = $PSScriptRoot
Set-Location -LiteralPath $projectRoot
$env:GMAIL_CODE_MCP_DATA_DIR = Join-Path $projectRoot '.private'
$runtimePath = Join-Path $projectRoot '.venv\Scripts\python.exe'
$clientConfig = Join-Path $projectRoot '.private\oauth-client.dpapi'
$mailboxPath = Join-Path $projectRoot '.private\mailbox.txt'
if (Test-Path -LiteralPath $mailboxPath) {
    $env:GMAIL_CODE_MCP_EXPECTED_MAILBOX = (Get-Content -LiteralPath $mailboxPath -Raw).Trim()
    Write-Host ('Connecting Gmail account: ' + $env:GMAIL_CODE_MCP_EXPECTED_MAILBOX)
}
if (-not (Test-Path -LiteralPath $runtimePath)) { throw 'Run setup.ps1 first.' }
if (-not (Test-Path -LiteralPath $clientConfig)) { throw 'The encrypted Google client configuration is missing.' }
Write-Host 'Leave this window open and tell your assistant: running.'
Write-Host 'The assistant can open the pending Google permission page in Background Browser.'
& $runtimePath -m gmail_code_mcp auth --client-secrets $clientConfig
if ($LASTEXITCODE -ne 0) { throw 'Google authorization did not finish. No password or token should be shared in chat.' }
& $runtimePath -m gmail_code_mcp doctor
if ($LASTEXITCODE -ne 0) { throw 'Gmail connection verification failed.' }
Write-Host 'Gmail is connected. You can close this window.'
