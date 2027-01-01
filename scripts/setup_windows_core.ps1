# Cognithor guided Windows installer (Windows PowerShell 5.1+ required).
<#
.SYNOPSIS
    Cognithor guided Windows installer.

.DESCRIPTION
    One-line install / setup for Cognithor on Windows 10/11.

    From the web (fresh machine, nothing installed):
        irm https://raw.githubusercontent.com/TomiWebPro/Cognithor/main/scripts/setup_windows.ps1 | iex

    From a clone:
        powershell -ExecutionPolicy Bypass -File .\scripts\setup_windows.ps1

    Safe to re-run: existing virtualenv, dependencies and databases are kept
    unless you choose to reset them.
#>

$ErrorActionPreference = 'Stop'

try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 } catch { }
try { $OutputEncoding = [System.Text.Encoding]::UTF8 } catch { }
try {
    [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
} catch { }

# ---------------------------------------------------------------------------
# Theme + small UI helpers (kept compatible with Windows PowerShell 5.1)
# ---------------------------------------------------------------------------
$script:RepoUrl = 'https://github.com/TomiWebPro/Cognithor.git'
$script:DefaultDir = Join-Path $HOME 'Cognithor'
$script:RepoDir = $null
$script:PythonExe = $null
$script:VenvPython = $null
$script:GitExe = $null
$script:LogFile = Join-Path $env:TEMP 'cognithor-setup.log'
$script:NonInteractive = ($env:COGNITHOR_SETUP_NONINTERACTIVE -in @('1', 'true', 'yes', 'on'))
$script:HasSqlCipher = $false

function Write-Plain([string]$Text, [ConsoleColor]$Color = 'Gray') {
    Write-Host $Text -ForegroundColor $Color
}

function Write-Ok([string]$Text) {
    Write-Host '  ' -NoNewline
    Write-Host '✓' -ForegroundColor Green -NoNewline
    Write-Host " $Text"
}

function Write-Info([string]$Text) {
    Write-Host '  ' -NoNewline
    Write-Host '›' -ForegroundColor Cyan -NoNewline
    Write-Host " $Text"
}

function Write-Warn([string]$Text) {
    Write-Host '  ' -NoNewline
    Write-Host '!' -ForegroundColor Yellow -NoNewline
    Write-Host " $Text" -ForegroundColor Yellow
}

function Write-Fail([string]$Text) {
    Write-Host '  ' -NoNewline
    Write-Host '✗' -ForegroundColor Red -NoNewline
    Write-Host " $Text" -ForegroundColor Red
}

function Write-Dim([string]$Text) {
    Write-Host "  $Text" -ForegroundColor DarkGray
}

function Write-Hint([string]$Text) {
    Write-Host "      $Text" -ForegroundColor DarkGray
}

function Write-Section([string]$Title) {
    Write-Host ''
    Write-Host "  $Title" -ForegroundColor White
    Write-Host ('  ' + ('─' * ($Title.Length + 2))) -ForegroundColor DarkCyan
}

function Write-Step([int]$Current, [int]$Total, [string]$Description) {
    Write-Host ''
    Write-Host '  ' -NoNewline
    Write-Host "[$Current/$Total]" -ForegroundColor Cyan -NoNewline
    Write-Host " $Description" -ForegroundColor White
}

function Write-Banner {
    $logo = @(
        '██████   ██████   ██████   ██   ██  ██████   ████████ ██   ██  ██████   ██████ ',
        '██       ██   ██  ██       ████ ██    ██       ██     ██   ██  ██   ██  ██   ██',
        '██       ██   ██  ██  ███  ██ ████    ██       ██     ████████ ██   ██  █████  ',
        '██       ██   ██  ██   ██  ██  ████   ██       ██     ██   ██  ██   ██  ██  ██ ',
        '██████   ██████    █████   ██   ██  ██████     ██     ██   ██  ██████   ██   ██ '
    )
    $tagline = 'Windows Setup  ·  guided installer'
    $badge = 'v0.1.0'
    $width = ($logo | Measure-Object -Property Length -Maximum).Maximum
    $inner = $width + 4

    $consoleWidth = 100
    try { $consoleWidth = $Host.UI.RawUI.WindowSize.Width } catch { }
    if ($consoleWidth -lt ($inner + 4)) {
        Write-Host ''
        Write-Host '  COGNITHOR' -ForegroundColor Cyan
        Write-Host '  Windows Setup  ·  guided installer' -ForegroundColor DarkGray
        Write-Host ''
        return
    }

    Write-Host ''
    Write-Host ('  ╔' + ('═' * $inner) + '╗') -ForegroundColor Cyan
    foreach ($line in $logo) {
        Write-Host '  ║  ' -ForegroundColor Cyan -NoNewline
        Write-Host $line.PadRight($width) -ForegroundColor Cyan -NoNewline
        Write-Host '  ║' -ForegroundColor Cyan
    }
    $gap = $width - $tagline.Length - $badge.Length
    if ($gap -lt 1) { $gap = 1 }
    Write-Host '  ║  ' -ForegroundColor Cyan -NoNewline
    Write-Host ($tagline + (' ' * $gap) + $badge) -ForegroundColor DarkGray -NoNewline
    Write-Host '  ║' -ForegroundColor Cyan
    Write-Host ('  ╚' + ('═' * $inner) + '╝') -ForegroundColor Cyan
    Write-Host ''
}

function Show-Panel {
    param(
        [string]$Title = '',
        [string[]]$Lines = @(),
        [ConsoleColor]$Border = 'Cyan'
    )
    $width = 0
    foreach ($line in $Lines) {
        if ($line.Length -gt $width) { $width = $line.Length }
    }
    if ($Title) {
        $need = $Title.Length + 2
        if ($need -gt $width) { $width = $need }
    }
    if ($width -lt 10) { $width = 10 }
    $inner = $width + 4

    Write-Host ('  ╭' + ('─' * $inner) + '╮') -ForegroundColor $Border
    if ($Title) {
        $label = " $Title "
        $rest = $inner - $label.Length
        Write-Host '  │' -ForegroundColor $Border -NoNewline
        Write-Host $label -ForegroundColor Yellow -NoNewline
        Write-Host ((' ' * $rest) + '│') -ForegroundColor $Border
    }
    foreach ($line in $Lines) {
        Write-Host '  │' -ForegroundColor $Border -NoNewline
        Write-Host ('  ' + $line.PadRight($width) + '  ') -NoNewline
        Write-Host '│' -ForegroundColor $Border
    }
    Write-Host ('  ╰' + ('─' * $inner) + '╯') -ForegroundColor $Border
}

function Show-LogTail([string]$Path, [int]$Tail = 12) {
    if (-not (Test-Path -LiteralPath $Path)) { return }
    try {
        Write-Dim 'Last lines of the log:'
        Get-Content -LiteralPath $Path -Tail $Tail -ErrorAction Stop | ForEach-Object {
            Write-Host "      $_" -ForegroundColor DarkGray
        }
    } catch { }
}

# Runs a child process with a spinner, captures stdout/stderr into a log file,
# and returns the exit code. Avoids deadlocks by reading both pipes async.
function Invoke-Process {
    param(
        [string]$Label,
        [string]$FilePath,
        [string]$Arguments = '',
        [string]$WorkingDirectory = '',
        [string]$LogPath = $script:LogFile,
        [int]$PollMs = 120
    )
    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = $FilePath
    $psi.Arguments = $Arguments
    if ($WorkingDirectory) { $psi.WorkingDirectory = $WorkingDirectory }
    $psi.UseShellExecute = $false
    $psi.RedirectStandardOutput = $true
    $psi.RedirectStandardError = $true
    $psi.CreateNoWindow = $true
    try {
        $psi.StandardOutputEncoding = [System.Text.Encoding]::UTF8
        $psi.StandardErrorEncoding = [System.Text.Encoding]::UTF8
    } catch { }

    $proc = New-Object System.Diagnostics.Process
    $proc.StartInfo = $psi
    [void]$proc.Start()
    $outTask = $proc.StandardOutput.ReadToEndAsync()
    $errTask = $proc.StandardError.ReadToEndAsync()

    $frames = @('|', '/', '-', '\')
    $frame = 0
    while (-not $proc.HasExited) {
        Write-Host -NoNewline "`r  "
        Write-Host -NoNewline $frames[$frame % 4] -ForegroundColor Cyan
        Write-Host -NoNewline " $Label "
        Start-Sleep -Milliseconds $PollMs
        $frame++
    }
    $proc.WaitForExit()
    $stdout = ''
    $stderr = ''
    try { $stdout = $outTask.Result } catch { }
    try { $stderr = $errTask.Result } catch { }
    $clear = ' ' * ($Label.Length + 10)
    Write-Host -NoNewline "`r$clear`r"

    $combined = (($stdout, $stderr) | Where-Object { $_ }) -join "`n"
    try { Set-Content -LiteralPath $LogPath -Value $combined -Encoding UTF8 } catch { }
    return $proc.ExitCode
}

# ---------------------------------------------------------------------------
# System discovery / installation
# ---------------------------------------------------------------------------
function Refresh-Path {
    try {
        $machine = [Environment]::GetEnvironmentVariable('Path', 'Machine')
        $user = [Environment]::GetEnvironmentVariable('Path', 'User')
        $env:Path = ($machine, $user | Where-Object { $_ }) -join ';'
    } catch { }
}

function Find-Python {
    $probes = @()
    # Prefer the `python` already on PATH (e.g. an activated/setup-python
    # toolchain) over `py -3`, which picks the newest registered Python and
    # may be a version without wheels for Pillow / sqlcipher3.
    $pyCmd = Get-Command python -ErrorAction SilentlyContinue
    if ($pyCmd) { $probes += ,@($pyCmd.Source, @()) }
    $pyLauncher = Get-Command py -ErrorAction SilentlyContinue
    if ($pyLauncher) { $probes += ,@($pyLauncher.Source, @('-3')) }
    if ($env:LOCALAPPDATA) {
        $base = Join-Path $env:LOCALAPPDATA 'Programs\Python'
        if (Test-Path -LiteralPath $base) {
            Get-ChildItem -LiteralPath $base -Directory -Filter 'Python3*' -ErrorAction SilentlyContinue | ForEach-Object {
                $candidate = Join-Path $_.FullName 'python.exe'
                if (Test-Path -LiteralPath $candidate) { $probes += ,@($candidate, @()) }
            }
        }
    }
    foreach ($probe in $probes) {
        $exe = $probe[0]
        $prefix = $probe[1]
        try {
            $real = & $exe @prefix -c "import sys; print(sys.executable)" 2>$null
            if ($LASTEXITCODE -ne 0 -or -not $real) { continue }
            $real = ($real | Select-Object -First 1).ToString().Trim()
            if (-not (Test-Path -LiteralPath $real)) { continue }
            $ver = & $real -c "import sys; print(sys.version_info[0]*100 + sys.version_info[1])" 2>$null
            if ($LASTEXITCODE -eq 0 -and [int]$ver -ge 311) { return $real }
        } catch { }
    }
    return $null
}

function Find-Git {
    $cmd = Get-Command git -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    $paths = @(
        (Join-Path $env:ProgramFiles 'Git\cmd\git.exe'),
        (Join-Path $env:LOCALAPPDATA 'Programs\Git\cmd\git.exe')
    )
    if (${env:ProgramFiles(x86)}) { $paths += (Join-Path ${env:ProgramFiles(x86)} 'Git\cmd\git.exe') }
    foreach ($p in $paths) {
        if ($p -and (Test-Path -LiteralPath $p)) { return $p }
    }
    return $null
}

function Install-With-Winget {
    param(
        [string]$Name,
        [string]$WingetId,
        [string]$ManualUrl
    )
    $winget = Get-Command winget -ErrorAction SilentlyContinue
    if (-not $winget) {
        Write-Warn "$Name is missing and winget is not available on this PC."
        Write-Hint "Install it manually: $ManualUrl"
        return $false
    }
    if ($script:NonInteractive) {
        Write-Warn "$Name is missing — install it manually: $ManualUrl"
        return $false
    }
    Write-Host ''
    $answer = Read-Host "  $Name is missing. Install it now with winget? [Y/n]"
    if ($answer -match '^\s*(n|no)\s*$') { return $false }

    $log = Join-Path $env:TEMP ("cognithor-winget-" + $WingetId + ".log")
    $code = Invoke-Process -Label "Installing $Name (may take a minute)" -FilePath $winget.Source `
        -Arguments "install --id $WingetId -e --source winget --accept-source-agreements --accept-package-agreements" `
        -LogPath $log
    if ($code -ne 0) {
        Write-Fail "$Name installation failed."
        Show-LogTail $log 8
        Write-Hint "Install it manually: $ManualUrl"
        return $false
    }
    Refresh-Path
    Write-Ok "$Name installed"
    return $true
}

# ---------------------------------------------------------------------------
# Setup steps
# ---------------------------------------------------------------------------
function Test-CognithorRepo([string]$Path) {
    if (-not $Path) { return $false }
    return ((Test-Path -LiteralPath (Join-Path $Path 'pyproject.toml')) -and
            (Test-Path -LiteralPath (Join-Path $Path 'api_service')) -and
            (Test-Path -LiteralPath (Join-Path $Path 'cli_service')))
}

function Resolve-Repo {
    $candidates = @()
    if ($PSScriptRoot) { $candidates += (Split-Path -Parent $PSScriptRoot) }
    if ($script:CognithorRepoHint) { $candidates += $script:CognithorRepoHint }
    try { $candidates += (Get-Location).Path } catch { }
    $candidates += $script:DefaultDir

    foreach ($candidate in $candidates) {
        if ($candidate -and (Test-CognithorRepo $candidate)) {
            return (Resolve-Path -LiteralPath $candidate).Path
        }
    }

    Write-Info "Cognithor isn't on this PC yet — downloading it to:"
    Write-Hint $script:DefaultDir
    if (Test-Path -LiteralPath $script:DefaultDir) {
        # Folder exists but is not a valid checkout — back it up instead of deleting.
        $stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
        $backup = "$($script:DefaultDir).backup-$stamp"
        Write-Warn "That folder already exists but isn't Cognithor — moving it to $backup"
        Move-Item -LiteralPath $script:DefaultDir -Destination $backup
    }

    $log = Join-Path $env:TEMP 'cognithor-setup-clone.log'
    $code = Invoke-Process -Label 'Downloading Cognithor' -FilePath $script:GitExe `
        -Arguments "clone --depth 1 `"$($script:RepoUrl)`" `"$($script:DefaultDir)`"" `
        -LogPath $log
    if ($code -ne 0 -or -not (Test-CognithorRepo $script:DefaultDir)) {
        Write-Fail 'Could not download Cognithor.'
        Show-LogTail $log 10
        throw 'download-failed'
    }
    return (Resolve-Path -LiteralPath $script:DefaultDir).Path
}

function Show-CredentialsCard([string]$Username, [string]$Password, [string]$FilePath) {
    $inner = 60
    $border = '  ' + '╭' + ('─' * $inner) + '╮'
    $bottom = '  ' + '╰' + ('─' * $inner) + '╯'
    $space = ' ' * $inner
    $pad = { param([string]$s) $s + (' ' * [Math]::Max(0, $inner - $s.Length)) }

    Write-Host ''
    Write-Host $border -ForegroundColor Cyan
    Write-Host '  │' -ForegroundColor Cyan -NoNewline
    Write-Host (& $pad ' Your admin login — save this now ') -ForegroundColor Yellow -NoNewline
    Write-Host '│' -ForegroundColor Cyan
    Write-Host '  │' -ForegroundColor Cyan -NoNewline
    Write-Host $space -NoNewline
    Write-Host '│' -ForegroundColor Cyan

    Write-Host '  │' -ForegroundColor Cyan -NoNewline
    Write-Host (& $pad "   username   $Username") -ForegroundColor White -NoNewline
    Write-Host '│' -ForegroundColor Cyan

    Write-Host '  │' -ForegroundColor Cyan -NoNewline
    $shown = $Password
    if ($shown.Length -gt ($inner - 14)) { $shown = $shown.Substring(0, $inner - 14) }
    Write-Host (& $pad "   password   $shown") -ForegroundColor Green -NoNewline
    Write-Host '│' -ForegroundColor Cyan

    Write-Host '  │' -ForegroundColor Cyan -NoNewline
    Write-Host $space -NoNewline
    Write-Host '│' -ForegroundColor Cyan
    Write-Host '  │' -ForegroundColor Cyan -NoNewline
    Write-Host (& $pad '   Cognithor will not show this password again.') -NoNewline
    Write-Host '│' -ForegroundColor Cyan
    Write-Host $bottom -ForegroundColor Cyan
    Write-Host "  One-time file: $FilePath" -ForegroundColor DarkGray
    Write-Host ''
}

function Get-BootstrapFile {
    $override = [Environment]::GetEnvironmentVariable('COGNITHOR_BOOTSTRAP_FILE')
    if ($override) { return $override }
    return (Join-Path $HOME '.config\cognithor\bootstrap-admin-password')
}

function Test-SqlCipherDriver {
    $log = Join-Path $env:TEMP 'cognithor-setup-cipher.log'
    $code = Invoke-Process -Label 'Checking SQLCipher driver' -FilePath $script:VenvPython `
        -Arguments '-c "import sqlcipher3.dbapi2"' -WorkingDirectory $script:RepoDir -LogPath $log
    return ($code -eq 0)
}

function Ensure-SqlCipherDriver {
    if (Test-SqlCipherDriver) { return $true }
    $log = Join-Path $env:TEMP 'cognithor-setup-cipher.log'
    $null = Invoke-Process -Label 'Installing SQLCipher driver' -FilePath $script:VenvPython `
        -Arguments '-m pip install --disable-pip-version-check --no-input --only-binary :all: sqlcipher3==0.7.0' `
        -WorkingDirectory $script:RepoDir -LogPath $log
    return (Test-SqlCipherDriver)
}

function Test-DatabaseEncrypted {
    param([string]$Path)
    if (-not (Test-Path -LiteralPath $Path)) { return $false }
    try {
        $stream = [System.IO.File]::OpenRead($Path)
        try {
            $buffer = New-Object byte[] 16
            $read = $stream.Read($buffer, 0, 16)
            if ($read -lt 16) { return $false }
            $magic = [System.Text.Encoding]::ASCII.GetString($buffer)
            return (-not $magic.StartsWith('SQLite format 3'))
        } finally {
            $stream.Close()
        }
    } catch {
        return $false
    }
}

function Invoke-Onboarding {
    param([ValidateSet('init', 'reset')] [string]$Mode)

    # Default: SQLCipher-encrypted databases. Fall back to plain-text only if
    # the SQLCipher driver could not be installed on this machine.
    $encFlag = if ($script:HasSqlCipher) { '' } else { ' --no-encrypt' }
    $arguments = if ($Mode -eq 'reset') {
        "-m cli_service.onboarding reset --force$encFlag"
    } else {
        "-m cli_service.onboarding init$encFlag"
    }
    $log = Join-Path $env:TEMP 'cognithor-setup-onboarding.log'
    $label = if ($Mode -eq 'reset') { 'Resetting databases' } else { 'Preparing databases' }
    $code = Invoke-Process -Label $label -FilePath $script:VenvPython -Arguments $arguments `
        -WorkingDirectory $script:RepoDir -LogPath $log
    if ($code -ne 0) {
        Write-Fail 'Database initialisation failed.'
        Show-LogTail $log 12
        throw 'onboarding-failed'
    }
}

function Remove-CredentialFile([string]$Path) {
    if (-not (Test-Path -LiteralPath $Path)) { return $true }
    for ($attempt = 0; $attempt -lt 5; $attempt++) {
        try {
            try { [System.IO.File]::SetAttributes($Path, [System.IO.FileAttributes]::Normal) } catch { }
            Remove-Item -LiteralPath $Path -Force -ErrorAction Stop
        } catch {
            Start-Sleep -Milliseconds 300
        }
        if (-not (Test-Path -LiteralPath $Path)) { return $true }
    }
    try {
        [System.IO.File]::Delete($Path)
    } catch { }
    return (-not (Test-Path -LiteralPath $Path))
}

function Show-CredentialsIfAny {
    $credFile = Get-BootstrapFile
    if (-not (Test-Path -LiteralPath $credFile)) { return }
    $username = 'admin'
    $password = ''
    try {
        foreach ($line in (Get-Content -LiteralPath $credFile -ErrorAction Stop)) {
            if ($line -match '^username=(.*)$') { $username = $Matches[1] }
            elseif ($line -match '^password=(.*)$') { $password = $Matches[1] }
        }
    } catch { }
    if (-not $password) {
        Write-Warn "Found a credential file but couldn't read it: $credFile"
        return
    }
    Write-Ok 'Admin account created'
    Show-CredentialsCard -Username $username -Password $password -FilePath $credFile

    if ($script:NonInteractive) {
        if (Remove-CredentialFile $credFile) {
            Write-Ok 'One-time password file deleted'
        } else {
            Write-Warn "Could not delete $credFile - remove it manually."
        }
        return
    }

    # Two-step, opt-in deletion: Enter or Y keeps the file (safe default).
    # Deleting requires answering n AND typing the exact confirmation phrase.
    $keepAnswer = Read-Host '  Keep the one-time password file? [Y/n]  (n = delete it now)'
    if ($null -eq $keepAnswer) { return }
    if ($keepAnswer -match '^\s*(n|no)\s*$') {
        $confirmDelete = Read-Host '  Type "Confirm, I want it deleted" exactly to delete the one-time file, or press Enter to keep it'
        if ($null -ne $confirmDelete -and $confirmDelete.Trim() -ceq 'Confirm, I want it deleted') {
            if (Remove-CredentialFile $credFile) {
                Write-Ok 'One-time password file deleted'
            } else {
                Write-Warn "Could not delete $credFile - remove it manually."
            }
        } else {
            Write-Ok 'One-time password file kept'
            Write-Hint "Delete it later: $credFile"
        }
    } else {
        Write-Ok 'One-time password file kept'
        Write-Hint "Delete it later: $credFile"
    }
}

# ---------------------------------------------------------------------------
# Next-steps menu
# ---------------------------------------------------------------------------
function Start-ApiServer {
    Write-Host ''
    Write-Info 'Starting the API server — press Ctrl+C to stop it.'
    Write-Hint 'Health check: http://127.0.0.1:4464/health'
    Write-Hint 'Keep this window open while you use Cognithor.'
    Write-Host ''
    Push-Location -LiteralPath $script:RepoDir
    try {
        & $script:VenvPython -m cli_service.server
    } finally {
        Pop-Location
    }
    Write-Host ''
    Write-Ok 'API server stopped'
}

function Start-InteractiveCli {
    Write-Host ''
    Write-Info 'Opening the management CLI. Choose Account/Agent Management to create an agent.'
    Write-Hint 'When you are done, go Back to main menu and Quit to return here.'
    Write-Host ''
    Push-Location -LiteralPath $script:RepoDir
    try {
        & $script:VenvPython -m cli_service.server -i
    } finally {
        Pop-Location
    }
    Write-Host ''
}

function Start-Simulator {
    Write-Host ''
    Write-Info 'Starting the simulator. Type quit inside it to leave.'
    Write-Host ''
    Push-Location -LiteralPath $script:RepoDir
    try {
        & $script:VenvPython -m cli_service.server -s
    } finally {
        Pop-Location
    }
    Write-Host ''
}

function Show-ConnectionDetails {
    Write-Host ''
    Show-Panel -Title 'Connection details' -Lines @(
        'API URL      http://127.0.0.1:4464',
        'Health       http://127.0.0.1:4464/health',
        'Login        POST /token  {"username":"admin","password":"<your password>"}',
        "Install dir  $($script:RepoDir)",
        "Databases    $($script:RepoDir)\data",
        '',
        'Start the server:   .\.venv\Scripts\python.exe -m cli_service.server',
        'Management CLI:     .\.venv\Scripts\python.exe -m cli_service.server -i',
        'Simulator:          .\.venv\Scripts\python.exe -m cli_service.server -s',
        'Re-run this setup:  .\scripts\setup_windows.ps1'
    )
    Write-Host ''
}

function Show-NextStepsMenu {
    if ($script:NonInteractive) {
        Write-Host ''
        Show-Panel -Title 'What next?' -Lines @(
            '[1]  Start the API server now',
            '[2]  Create your first agent (interactive menu)',
            '[3]  Start the simulator',
            '[4]  Show connection details & commands',
            '[q]  Quit'
        )
        Write-Hint 'Non-interactive mode - setup complete.'
        return
    }
    while ($true) {
        Write-Host ''
        Show-Panel -Title 'What next?' -Lines @(
            '[1]  Start the API server now',
            '[2]  Create your first agent (interactive menu)',
            '[3]  Start the simulator',
            '[4]  Show connection details & commands',
            '[q]  Quit'
        )
        Write-Host ''
        $choice = Read-Host '  Select an option [1]'
        if ($null -eq $choice) { return }
        $choice = $choice.Trim().ToLower()
        if ($choice -eq '') { $choice = '1' }

        switch ($choice) {
            '1' { Start-ApiServer }
            '2' { Start-InteractiveCli }
            '3' { Start-Simulator }
            '4' { Show-ConnectionDetails }
            'q' { return }
            'quit' { return }
            '0' { return }
            default {
                Write-Warn "Unknown option '$choice' — choose 1, 2, 3, 4 or q."
            }
        }
    }
}

# ---------------------------------------------------------------------------
# Main flow
# ---------------------------------------------------------------------------
function Invoke-Setup {
    Write-Banner

    # --- 1/6 system check ---------------------------------------------------
    Write-Step 1 6 'Checking your system'
    try {
        $os = [Environment]::OSVersion.VersionString
        Write-Ok "Windows detected ($os)"
    } catch {
        Write-Ok 'Windows detected'
    }

    $script:PythonExe = Find-Python
    if (-not $script:PythonExe) {
        Write-Warn 'Python 3.11 or newer was not found.'
        [void](Install-With-Winget -Name 'Python 3.12' -WingetId 'Python.Python.3.12' -ManualUrl 'https://www.python.org/downloads/windows/')
        $script:PythonExe = Find-Python
    }
    if (-not $script:PythonExe) {
        Write-Fail 'Python 3.11+ is required. Install it from https://www.python.org/downloads/windows/ and run this again.'
        throw 'missing-python'
    }
    $pyVersion = & $script:PythonExe -c "import sys; print('.'.join(map(str, sys.version_info[:3])))" 2>$null
    Write-Ok "Python $pyVersion  ($($script:PythonExe))"

    $script:GitExe = Find-Git
    if (-not $script:GitExe) {
        # Git is only required when Cognithor still has to be downloaded.
        $localRepo = $false
        $tryPaths = @()
        if ($PSScriptRoot) { $tryPaths += (Split-Path -Parent $PSScriptRoot) }
        if ($script:CognithorRepoHint) { $tryPaths += $script:CognithorRepoHint }
        try { $tryPaths += (Get-Location).Path } catch { }
        $tryPaths += $script:DefaultDir
        foreach ($p in $tryPaths) { if ($p -and (Test-CognithorRepo $p)) { $localRepo = $true; break } }

        if ($localRepo) {
            Write-Ok 'git not found (not needed — Cognithor is already here)'
        } else {
            Write-Warn 'git was not found (needed to download Cognithor).'
            [void](Install-With-Winget -Name 'Git' -WingetId 'Git.Git' -ManualUrl 'https://git-scm.com/download/win')
            $script:GitExe = Find-Git
            if (-not $script:GitExe) {
                Write-Fail 'Git is required to download Cognithor. Install it from https://git-scm.com/download/win and run this again.'
                throw 'missing-git'
            }
            Write-Ok "Git ready  ($($script:GitExe))"
        }
    } else {
        $gitVersion = (& $script:GitExe --version 2>$null | Select-Object -First 1)
        Write-Ok "$gitVersion"
    }

    # --- 2/6 locate or download the repo ------------------------------------
    Write-Step 2 6 'Locating Cognithor'
    try {
        $script:RepoDir = Resolve-Repo
    } catch {
        Write-Host ''
        Write-Fail 'Setup stopped. You can re-run this script — nothing was left half-installed in your user files.'
        Write-Hint "Logs are in $env:TEMP\cognithor-setup*.log"
        return
    }
    Write-Ok "Cognithor lives at $($script:RepoDir)"

    # --- 3/6 virtual environment --------------------------------------------
    Write-Step 3 6 'Setting up the virtual environment'
    $venvDir = Join-Path $script:RepoDir '.venv'
    $venvPython = Join-Path $venvDir 'Scripts\python.exe'
    if (Test-Path -LiteralPath $venvPython) {
        Write-Ok 'Virtual environment already exists — reusing it'
    } else {
        $log = Join-Path $env:TEMP 'cognithor-setup-venv.log'
        $code = Invoke-Process -Label 'Creating virtual environment' -FilePath $script:PythonExe `
            -Arguments "-m venv `"$venvDir`"" -WorkingDirectory $script:RepoDir -LogPath $log
        if ($code -ne 0 -or -not (Test-Path -LiteralPath $venvPython)) {
            Write-Fail 'Could not create the virtual environment.'
            Show-LogTail $log 10
            return
        }
        Write-Ok "Virtual environment created at $venvDir"
    }
    $script:VenvPython = $venvPython

    # --- 4/6 dependencies ----------------------------------------------------
    Write-Step 4 6 'Installing dependencies'
    $requirements = Join-Path $script:RepoDir 'requirements-windows.txt'
    if (-not (Test-Path -LiteralPath $requirements)) {
        Write-Fail "Missing $requirements — the checkout looks incomplete."
        return
    }
    $log = Join-Path $env:TEMP 'cognithor-setup-pip.log'
    $code = Invoke-Process -Label 'Installing Cognithor dependencies' -FilePath $script:VenvPython `
        -Arguments "-m pip install --disable-pip-version-check --no-input -r `"$requirements`"" `
        -WorkingDirectory $script:RepoDir -LogPath $log
    if ($code -ne 0) {
        Write-Fail 'Dependency installation failed.'
        Show-LogTail $log 12
        if ($log) { Write-Hint "Full log: $log" }
        return
    }
    $code = Invoke-Process -Label 'Registering Cognithor' -FilePath $script:VenvPython `
        -Arguments "-m pip install --disable-pip-version-check --no-input --no-deps -e `"$($script:RepoDir)`"" `
        -WorkingDirectory $script:RepoDir -LogPath $log
    if ($code -ne 0) {
        Write-Fail 'Could not register the Cognithor package.'
        Show-LogTail $log 12
        return
    }
    Write-Ok 'Dependencies installed'

    # SQLCipher is installed and verified by default so new databases are encrypted.
    $script:HasSqlCipher = Ensure-SqlCipherDriver
    if ($script:HasSqlCipher) {
        Write-Ok 'SQLCipher encryption driver installed'
    } else {
        Write-Warn 'SQLCipher driver could not be installed - databases will stay plain-text'
        Write-Hint "Install manually: .\.venv\Scripts\python.exe -m pip install sqlcipher3==0.7.0"
        Show-LogTail (Join-Path $env:TEMP 'cognithor-setup-cipher.log') 8
    }

    # --- 5/6 databases -------------------------------------------------------
    Write-Step 5 6 'Preparing databases'
    $dbPath = Join-Path $script:RepoDir 'data\cognithor.db'
    try {
        if (Test-Path -LiteralPath $dbPath) {
            Write-Ok 'Existing Cognithor data found'
            if (Test-DatabaseEncrypted $dbPath) {
                Write-Ok 'Existing databases are encrypted (SQLCipher)'
            } else {
                Write-Warn 'Existing databases are plain-text SQLite'
                Write-Hint 'Encrypt them from the management CLI: Database Management -> Encrypt database'
            }
            if ($script:NonInteractive) {
                Write-Info 'Non-interactive mode: keeping existing databases'
            } else {
                $answer = Read-Host '  Keep existing data? [Y/n]  (your agents, providers, notes and runs are preserved)'
                if ($null -eq $answer) { throw 'cancelled' }
                if ($answer -match '^\s*(n|no)\s*$') {
                    Write-Host ''
                    Write-Warn 'Starting fresh will erase agents, providers, notes, runs and settings.'
                    $confirmReset = Read-Host "  Type RESET (exact uppercase) to wipe everything, or press Enter to keep your data"
                    if ($null -eq $confirmReset) { throw 'cancelled' }
                    if ($confirmReset -ceq 'RESET') {
                        $backupDir = Join-Path $script:RepoDir ('data\backups\pre-reset-' + (Get-Date -Format 'yyyyMMdd-HHmmss'))
                        try {
                            New-Item -ItemType Directory -Path $backupDir -Force | Out-Null
                            $backedUp = 0
                            foreach ($fileName in @('cognithor.db', 'cognithor_logs.db')) {
                                $source = Join-Path $script:RepoDir ('data\' + $fileName)
                                if (Test-Path -LiteralPath $source) {
                                    Copy-Item -LiteralPath $source -Destination (Join-Path $backupDir $fileName) -Force -ErrorAction Stop
                                    $backedUp++
                                }
                            }
                            Write-Ok "Backed up $backedUp database file(s) to $backupDir"
                        } catch {
                            Write-Warn "Could not back up the existing databases — reset cancelled."
                            Write-Hint "Backup failed: $($_.Exception.Message)"
                            throw 'cancelled'
                        }
                        Invoke-Onboarding -Mode reset
                        Write-Ok 'Databases reset and freshly initialised'
                        if ($script:HasSqlCipher) {
                            Write-Ok 'New databases are encrypted with SQLCipher'
                        } else {
                            Write-Warn 'New databases are plain-text (SQLCipher driver unavailable)'
                        }
                        Write-Dim "Previous databases were backed up to $backupDir"
                    } else {
                        Write-Ok 'Reset not confirmed — keeping existing databases'
                    }
                } else {
                    Write-Ok 'Keeping existing databases'
                }
            }
        } else {
            Invoke-Onboarding -Mode init
            if ($script:HasSqlCipher) {
                Write-Ok 'Encrypted databases created in data\ (SQLCipher)'
            } else {
                Write-Warn 'Plain-text databases created in data\ (SQLCipher driver unavailable)'
            }
        }
    } catch {
        if ("$($_.Exception.Message)" -eq 'cancelled') {
            Write-Warn 'Cancelled — no changes made.'
            return
        }
        if ("$($_.Exception.Message)" -eq 'onboarding-failed') {
            Write-Hint "Log: $env:TEMP\cognithor-setup-onboarding.log"
            return
        }
        throw
    }

    Show-CredentialsIfAny

    # --- 6/6 done + menu -----------------------------------------------------
    Write-Step 6 6 'You are ready'
    Write-Ok 'Cognithor is installed and initialised'
    Write-Dim "Setup log: $script:LogFile"
    Show-NextStepsMenu
    Write-Host ''
    Write-Host '  Thanks for trying Cognithor. Bye!' -ForegroundColor Cyan
    Write-Host ''
}

try {
    Invoke-Setup
} catch {
    Write-Host ''
    Write-Fail "Setup failed: $($_.Exception.Message)"
    Write-Hint "Logs: $env:TEMP\cognithor-setup*.log"
    Write-Host ''
}
