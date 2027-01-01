# Cognithor Windows installer launcher.
# ASCII-only on purpose: Windows PowerShell 5.1's `irm ... | iex` chokes on a
# UTF-8 BOM, so the real TUI script (setup_windows_core.ps1, UTF-8) is loaded
# separately and executed in memory.
$ErrorActionPreference = 'Stop'
try {
    [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
} catch { }

$coreName = 'setup_windows_core.ps1'
# Resolve the latest main commit SHA via the GitHub API and download the core
# from that immutable ref. Raw branch URLs can be served stale from CDN cache
# right after a push; a commit-SHA URL is always the newest content.
$coreRef = 'HEAD'
try {
    $apiHeaders = @{ 'User-Agent' = 'cognithor-installer'; 'Accept' = 'application/vnd.github+json'; 'Cache-Control' = 'no-cache' }
    $commitUri = 'https://api.github.com/repos/TomiWebPro/Cognithor/commits/main?nocache=' + [DateTime]::UtcNow.Ticks
    $commitInfo = Invoke-RestMethod -UseBasicParsing -Uri $commitUri -Headers $apiHeaders -TimeoutSec 15
    if ($commitInfo -and $commitInfo.sha) { $coreRef = [string]$commitInfo.sha }
} catch { }
$coreUrl = 'https://raw.githubusercontent.com/TomiWebPro/Cognithor/' + $coreRef + '/scripts/setup_windows_core.ps1'
$coreText = $null

$candidates = @()
if ($PSScriptRoot) {
    $candidates += (Join-Path $PSScriptRoot $coreName)
    $script:CognithorRepoHint = Split-Path -Parent $PSScriptRoot
}
try { $candidates += (Join-Path (Get-Location).Path ('scripts\' + $coreName)) } catch { }
$candidates += (Join-Path $HOME ('Cognithor\scripts\' + $coreName))

foreach ($candidate in $candidates) {
    if ($candidate -and (Test-Path -LiteralPath $candidate)) {
        $coreText = [IO.File]::ReadAllText($candidate, [Text.Encoding]::UTF8)
        break
    }
}

if (-not $coreText) {
    try {
        $response = Invoke-WebRequest -UseBasicParsing -Uri ($coreUrl + '?t=' + [DateTime]::UtcNow.Ticks) -TimeoutSec 30
        if ($response.Content -is [byte[]]) {
            $coreText = [Text.Encoding]::UTF8.GetString($response.Content)
        } else {
            $coreText = [string]$response.Content
        }
    } catch {
        Write-Host ''
        Write-Host "  Could not download the Cognithor installer: $($_.Exception.Message)" -ForegroundColor Red
        Write-Host '  Check your internet connection and try again.' -ForegroundColor DarkGray
        return
    }
}

if ($coreText) { $coreText = $coreText.TrimStart([char]0xFEFF) }
if (-not $coreText) {
    Write-Host '  The Cognithor installer payload was empty.' -ForegroundColor Red
    return
}

& ([scriptblock]::Create($coreText))
