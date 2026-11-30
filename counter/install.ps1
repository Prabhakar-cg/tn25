<#
.SYNOPSIS
  Installs or updates the Tn25 counter on a Windows PC.

.DESCRIPTION
  Sets up the Tn25 counter as two Windows services (WinSW): Tn25Counter runs Django in counter
  mode with a local SQLite database, and Tn25CounterWorker syncs with the server in the
  background. Adds a desktop shortcut that opens the cashier screen in a full-screen browser
  window. The data folder (database, device token, secret key) is readable only by SYSTEM and
  Administrators. Every downloaded tool is checked against a pinned SHA-256.
  Safe to run again: it updates the app in place and keeps data and settings.

.EXAMPLE
  # From a clone of the repository, in PowerShell opened "Run as administrator":
  Set-ExecutionPolicy -Scope Process Bypass
  .\counter\install.ps1

.EXAMPLE
  .\counter\install.ps1 -DryRun   # print every step without changing anything (used in CI)
#>
[CmdletBinding()]
param(
    [switch]$DryRun,
    [string]$InstallDir = "$env:ProgramFiles\Tn25",
    [string]$DataDir = "$env:ProgramData\Tn25",
    [ValidateRange(1024, 65535)][int]$Port = 8765
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'

# Pinned tools (update together with their checksums).
$UvVersion = '0.11.32'
$UvUrl = "https://github.com/astral-sh/uv/releases/download/$UvVersion/uv-x86_64-pc-windows-msvc.zip"
$UvSha256 = 'acfde570451cfdb8689fa159a138ee805ba4e241c466432750302c86254b0984'
$WinSwVersion = 'v2.12.0'
$WinSwUrl = "https://github.com/winsw/winsw/releases/download/$WinSwVersion/WinSW-x64.exe"
$WinSwSha256 = '05b82d46ad331cc16bdc00de5c6332c1ef818df8ceefcd49c726553209b3a0da'
$PythonVersion = '3.12'
$ServiceId = 'Tn25Counter'
$WorkerId = 'Tn25CounterWorker'

$RepoDir = Split-Path -Parent $PSScriptRoot
$AppDir = Join-Path $InstallDir 'app'
$BinDir = Join-Path $InstallDir 'bin'
$ServiceExe = Join-Path $BinDir 'tn25-counter.exe'
$ServiceXml = Join-Path $BinDir 'tn25-counter.xml'
$WorkerExe = Join-Path $BinDir 'tn25-counter-worker.exe'
$WorkerXml = Join-Path $BinDir 'tn25-counter-worker.xml'
$EnvFile = Join-Path $DataDir 'counter.env'
$Url = "http://127.0.0.1:$Port/"

function Step([string]$Description, [scriptblock]$Action) {
    Write-Host "==> $Description"
    if ($DryRun) { Write-Host '    (dry run: skipped)'; return }
    & $Action
}

function Get-VerifiedFile([string]$Uri, [string]$Sha256, [string]$OutFile) {
    $tmp = "$OutFile.download"
    Invoke-WebRequest -Uri $Uri -OutFile $tmp -UseBasicParsing
    $actual = (Get-FileHash -Algorithm SHA256 -Path $tmp).Hash.ToLowerInvariant()
    if ($actual -ne $Sha256) {
        Remove-Item -LiteralPath $tmp -Force
        throw "Checksum mismatch for $Uri (expected $Sha256, got $actual). Install stopped."
    }
    Move-Item -LiteralPath $tmp -Destination $OutFile -Force
}

function Wait-ServiceStopped([string]$Id, [string]$Exe) {
    # WinSW `stop` returns before shutdown finishes; `stopwait` waits for the Stopped state.
    if (-not (Get-Service -Name $Id -ErrorAction SilentlyContinue)) { return }
    & $Exe stopwait | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "Could not stop the $Id service (exit $LASTEXITCODE)" }
    if ((Get-Service -Name $Id).Status -ne 'Stopped') { throw "The $Id service did not stop" }
}

function Wait-CounterServiceStopped {
    # The worker depends on the web service, so it stops first.
    if (Test-Path $WorkerExe) { Wait-ServiceStopped -Id $WorkerId -Exe $WorkerExe }
    if (Test-Path $ServiceExe) { Wait-ServiceStopped -Id $ServiceId -Exe $ServiceExe }
}

function Protect-AdminOnlyPath([string]$Path, [switch]$Folder) {
    # Replace the whole ACL so that only SYSTEM (S-1-5-18) and Administrators (S-1-5-32-544)
    # have access; this also removes any extra grant made earlier. SIDs work in any language.
    $allowed = @('S-1-5-18', 'S-1-5-32-544')
    if ($Folder) {
        $sec = New-Object Security.AccessControl.DirectorySecurity
        $inherit = [Security.AccessControl.InheritanceFlags]'ContainerInherit, ObjectInherit'
    } else {
        $sec = New-Object Security.AccessControl.FileSecurity
        $inherit = [Security.AccessControl.InheritanceFlags]::None
    }
    $sec.SetAccessRuleProtection($true, $false)
    foreach ($sid in $allowed) {
        $id = New-Object Security.Principal.SecurityIdentifier $sid
        $sec.AddAccessRule((New-Object Security.AccessControl.FileSystemAccessRule(
                    $id, 'FullControl', $inherit, [Security.AccessControl.PropagationFlags]::None, 'Allow')))
    }
    Set-Acl -LiteralPath $Path -AclObject $sec
    $acl = Get-Acl -LiteralPath $Path
    $others = $acl.Access | Where-Object {
        $_.IdentityReference.Translate([Security.Principal.SecurityIdentifier]).Value -notin $allowed
    }
    return ($acl.AreAccessRulesProtected -and -not $others)
}

if (-not (Test-Path (Join-Path $RepoDir 'server\manage.py'))) {
    throw "Run this script from a clone of the tn25 repository ($RepoDir has no server\manage.py)."
}
if (-not $DryRun) {
    $principal = New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())
    if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
        throw 'Please run PowerShell as administrator.'
    }
}

Write-Host "Tn25 counter install: $InstallDir (data: $DataDir, port: $Port)"

Step 'Creating folders' {
    New-Item -ItemType Directory -Force -Path $InstallDir, $BinDir, $AppDir, $DataDir, (Join-Path $DataDir 'logs') | Out-Null
}

Step "Installing uv $UvVersion (checksum verified)" {
    $uvExe = Join-Path $BinDir 'uv.exe'
    $current = if (Test-Path $uvExe) { (& $uvExe --version).Split(' ')[1] } else { '' }
    if ($current -ne $UvVersion) {
        $zip = Join-Path $env:TEMP "uv-$UvVersion.zip"
        Get-VerifiedFile -Uri $UvUrl -Sha256 $UvSha256 -OutFile $zip
        Expand-Archive -LiteralPath $zip -DestinationPath $BinDir -Force
        Remove-Item -LiteralPath $zip -Force
    }
}

Step "Installing WinSW $WinSwVersion (checksum verified)" {
    # One copy per service: WinSW finds its settings by its own file name.
    foreach ($exe in $ServiceExe, $WorkerExe) {
        if (-not (Test-Path $exe) -or
            (Get-FileHash -Algorithm SHA256 $exe).Hash.ToLowerInvariant() -ne $WinSwSha256) {
            Wait-CounterServiceStopped
            Get-VerifiedFile -Uri $WinSwUrl -Sha256 $WinSwSha256 -OutFile $exe
        }
    }
}

Step 'Locking the data folder to SYSTEM and Administrators' {
    # The database holds the device token that lets this PC talk to the server.
    if (-not (Protect-AdminOnlyPath -Path $DataDir -Folder)) {
        throw "Could not restrict $DataDir to SYSTEM and Administrators; stopping"
    }
}

Step 'Stopping the running service (if any)' {
    Wait-CounterServiceStopped
}

Step 'Copying application code' {
    $src = Join-Path $RepoDir 'server'
    robocopy $src $AppDir /MIR /XD .venv var __pycache__ /XF .env /NFL /NDL /NJH /NJS /NP | Out-Null
    if ($LASTEXITCODE -ge 8) { throw "Copy failed (robocopy exit $LASTEXITCODE)" }
    $global:LASTEXITCODE = 0
}

Step "Installing Python $PythonVersion and counter dependencies" {
    $env:UV_PYTHON_INSTALL_DIR = Join-Path $InstallDir 'python'
    $env:UV_CACHE_DIR = Join-Path $InstallDir 'cache'
    Push-Location $AppDir
    try {
        & (Join-Path $BinDir 'uv.exe') python install $PythonVersion
        if ($LASTEXITCODE -ne 0) { throw 'Python install failed' }
        & (Join-Path $BinDir 'uv.exe') sync --frozen --no-dev --extra counter
        if ($LASTEXITCODE -ne 0) { throw 'Dependency install failed' }
    } finally { Pop-Location }
}

Step 'Creating counter settings (kept on update) and locking them down' {
    $isNew = -not (Test-Path $EnvFile)
    if ($isNew) { New-Item -ItemType File -Path $EnvFile | Out-Null }   # empty until locked down
    # Every run, before any secret is written, so a loosened file is repaired too.
    if (-not (Protect-AdminOnlyPath -Path $EnvFile)) {
        if ($isNew) { Remove-Item -LiteralPath $EnvFile -Force }
        throw "Could not restrict $EnvFile to SYSTEM and Administrators; stopping before the service starts"
    }
    if ($isNew) {
        $bytes = New-Object byte[] 48
        [Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
        $secret = [Convert]::ToBase64String($bytes)
        Set-Content -LiteralPath $EnvFile -Encoding ascii -Value @(
            'TN25_MODE=counter',
            'DJANGO_DEBUG=false',
            "DJANGO_SECRET_KEY=$secret",
            'DJANGO_ALLOWED_HOSTS=127.0.0.1,localhost'
        )
    }
}

Step 'Writing the service definitions' {
    # One pass, so a placeholder-like text inside a path is never replaced again.
    $values = @{
        APP_DIR  = [Security.SecurityElement]::Escape($AppDir)
        DATA_DIR = [Security.SecurityElement]::Escape($DataDir)
        PORT     = "$Port"
    }
    $pairs = @{ 'tn25-counter.xml' = $ServiceXml; 'tn25-counter-worker.xml' = $WorkerXml }
    foreach ($name in $pairs.Keys) {
        $template = Get-Content -Raw -LiteralPath (Join-Path $PSScriptRoot $name)
        $xml = [regex]::Replace($template, '__(APP_DIR|DATA_DIR|PORT)__',
            [Text.RegularExpressions.MatchEvaluator] { param($m) $values[$m.Groups[1].Value] })
        [void][xml]$xml   # stop here if the result is not valid XML
        Set-Content -LiteralPath $pairs[$name] -Value $xml -Encoding utf8
    }
}

Step 'Installing and starting the Tn25Counter and Tn25CounterWorker services' {
    # The cashier screen first; the worker depends on it.
    foreach ($svc in @(@($ServiceId, $ServiceExe), @($WorkerId, $WorkerExe))) {
        $id, $exe = $svc
        if (-not (Get-Service -Name $id -ErrorAction SilentlyContinue)) {
            & $exe install
            if ($LASTEXITCODE -ne 0) { throw "Service install failed: $id" }
        }
        & $exe start
        if ($LASTEXITCODE -ne 0) { throw "Service start failed: $id" }
    }
}

Step 'Adding the "Tn25 Counter" desktop shortcut' {
    $browser = @(
        "${env:ProgramFiles(x86)}\Microsoft\Edge\Application\msedge.exe",
        "$env:ProgramFiles\Microsoft\Edge\Application\msedge.exe",
        "$env:ProgramFiles\Google\Chrome\Application\chrome.exe"
    ) | Where-Object { Test-Path $_ } | Select-Object -First 1
    if (-not $browser) { Write-Warning "Edge or Chrome not found; open the counter at $Url"; return }
    $shell = New-Object -ComObject WScript.Shell
    $link = $shell.CreateShortcut((Join-Path ([Environment]::GetFolderPath('CommonDesktopDirectory')) 'Tn25 Counter.lnk'))
    $link.TargetPath = $browser
    $link.Arguments = "--app=$Url --start-fullscreen"
    $link.Save()
}

function Get-CodeIntegrityBlock([datetime]$Since) {
    # Smart App Control / App Control (WDAC) blocks show up here, not in our own logs.
    # 3033/3077: a file failed the signing policy; the service process then never starts.
    try {
        Get-WinEvent -FilterHashtable @{
            LogName = 'Microsoft-Windows-CodeIntegrity/Operational'; Id = 3033, 3077; StartTime = $Since
        } -ErrorAction Stop | Where-Object { $_.Message -like "*$(Split-Path -Leaf $InstallDir)*" }
    } catch { @() }
}

Step 'Checking health' {
    # The first start can take a few minutes: Windows scans every new Python file once.
    $since = (Get-Date).AddMinutes(-10)
    $ok = $false
    $retried = $false
    $deadline = (Get-Date).AddMinutes(5)
    while ((Get-Date) -lt $deadline) {
        try {
            $health = Invoke-RestMethod -Uri "$($Url)healthz" -TimeoutSec 2
            if ($health.mode -eq 'counter') { $ok = $true; break }
        } catch { Start-Sleep -Seconds 2 }
        # A blocked first launch leaves the service Stopped; the next try is often allowed
        # once Windows has looked the file up, so start it once more.
        if (-not $retried -and (Get-Service -Name $ServiceId).Status -eq 'Stopped') {
            $retried = $true
            Write-Host '    service stopped; starting it once more'
            Start-Sleep -Seconds 10
            & $ServiceExe start | Out-Null
        }
    }
    if (-not $ok) {
        $blocks = @(Get-CodeIntegrityBlock -Since $since)
        if ($blocks) {
            throw ("Windows blocked the counter's Python ($($blocks[0].TimeCreated)): Smart App Control " +
                "or App Control policy. Run this script again in a few minutes; if it is blocked again, " +
                "see Event Viewer > Microsoft > Windows > CodeIntegrity > Operational.")
        }
        throw "The counter did not respond at $Url. Logs: $DataDir\logs"
    }
    if ((Get-Service -Name $WorkerId).Status -ne 'Running') {
        throw "The $WorkerId service is not running. Logs: $DataDir\logs"
    }
    Write-Host "Tn25 counter is running at $Url"
}

Write-Host 'Done.'
