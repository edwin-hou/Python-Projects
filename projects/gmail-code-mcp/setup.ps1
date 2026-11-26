[CmdletBinding()]
param([string]$ClientSecrets, [switch]$Offline, [string]$DependencyDirectory)

$ErrorActionPreference = 'Stop'
$projectRoot = $PSScriptRoot
$runtimePath = Join-Path $projectRoot '.venv\Scripts\python.exe'
$privatePath = Join-Path $projectRoot '.private'
$env:GMAIL_CODE_MCP_DATA_DIR = $privatePath
if (-not (Test-Path -LiteralPath $runtimePath)) {
    py -3.11 -m venv (Join-Path $projectRoot '.venv')
    if ($LASTEXITCODE -ne 0) { throw 'Python 3.11 or newer is needed. Install Python and rerun setup.' }
}
if ($DependencyDirectory) {
    if (-not $Offline) { throw 'DependencyDirectory is only supported with Offline.' }
    $dependencyPath = (Resolve-Path -LiteralPath $DependencyDirectory).Path
    $bridgePath = Join-Path $projectRoot '.venv\Lib\site-packages\gmail-code-runtime.pth'
    $pythonPathLiteral = ConvertTo-Json -InputObject $dependencyPath -Compress
    $bridgeLine = 'import site; site.addsitedir(' + $pythonPathLiteral + ')'
    [System.IO.File]::WriteAllText($bridgePath, $bridgeLine + [Environment]::NewLine,
        [System.Text.UTF8Encoding]::new($false))
}
if ($Offline) {
    & $runtimePath -m pip install --no-deps --no-build-isolation --disable-pip-version-check $projectRoot
} else {
    & $runtimePath -m pip install --disable-pip-version-check $projectRoot
}
if ($LASTEXITCODE -ne 0) { throw 'Dependency installation failed.' }
& $runtimePath -c 'from google.auth.transport.requests import AuthorizedSession; from google_auth_oauthlib.flow import InstalledAppFlow; from mcp import types'
if ($LASTEXITCODE -ne 0) { throw 'Required runtime dependencies are missing. Run normal setup with network access, or use Offline with DependencyDirectory pointing to an existing compatible Python environment.' }

$hostConfig = @{
    mcpServers = @{
        'gmail-codes' = @{
            command = $runtimePath
            args = @('-m', 'gmail_code_mcp', 'serve')
            env = @{ GMAIL_CODE_MCP_DATA_DIR = $privatePath }
        }
    }
}
$hostConfig | ConvertTo-Json -Depth 8 | Set-Content -LiteralPath (Join-Path $projectRoot 'mcp.local.json') -Encoding UTF8
$tomlRuntime = $runtimePath.Replace('\', '/')
$tomlPrivate = $privatePath.Replace('\', '/')
@"
[mcp_servers.gmail-codes]
command = "$tomlRuntime"
args = ["-m", "gmail_code_mcp", "serve"]
env = { GMAIL_CODE_MCP_DATA_DIR = "$tomlPrivate" }
"@ | Set-Content -LiteralPath (Join-Path $projectRoot 'codex.local.toml') -Encoding UTF8

Write-Host 'Installed. MCP connection settings are in mcp.local.json and codex.local.toml.'
if ($ClientSecrets) {
    & $runtimePath -m gmail_code_mcp auth --client-secrets $ClientSecrets
    if ($LASTEXITCODE -ne 0) { throw 'Gmail authorization did not complete.' }
} else {
    Write-Host 'Next: authorize with your downloaded Google Desktop app client JSON. See README.md.'
}
