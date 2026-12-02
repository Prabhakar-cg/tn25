<#
.SYNOPSIS
  Updates the Tn25 counter on this PC to the latest code of a branch, after a database backup.

.DESCRIPTION
  Stops the counter services, copies the local database to $DataDir\backups, fetches and
  fast-forwards this clone of the repository, then runs install.ps1, which installs the new
  code, starts the services and checks health. Data and settings are kept.

.EXAMPLE
  # In PowerShell opened "Run as administrator", from the clone:
  Set-ExecutionPolicy -Scope Process Bypass
  .\counter\update.ps1                    # the branch already checked out
  .\counter\update.ps1 -Branch develop    # switch to (and update) another branch

.EXAMPLE
  .\counter\update.ps1 -DryRun   # print every step without changing anything
#>
[CmdletBinding()]
param(
    [string]$Branch = '',
    [switch]$DryRun,
    [string]$InstallDir = "$env:ProgramFiles\Tn25",
    [string]$DataDir = "$env:ProgramData\Tn25",
    [ValidateRange(1024, 65535)][int]$Port = 8765,
    [ValidateRange(1, 1000)][int]$KeepBackups = 20
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$RepoDir = Split-Path -Parent $PSScriptRoot
$Database = Join-Path $DataDir 'counter.sqlite3'
$BackupDir = Join-Path $DataDir 'backups'
$BackupsToKeep = $KeepBackups   # read inside a Step block, where the analyzer cannot see it

function Step([string]$Description, [scriptblock]$Action) {
    Write-Host "==> $Description"
    if ($DryRun) { Write-Host '    (dry run: skipped)'; return }
    & $Action
}

function Invoke-Git {
    & git -C $RepoDir @args
    if ($LASTEXITCODE -ne 0) { throw "git $($args -join ' ') failed (exit $LASTEXITCODE)" }
}

if (-not (Test-Path (Join-Path $RepoDir '.git'))) {
    throw "Run this script from a git clone of the tn25 repository ($RepoDir is not one)."
}
if (-not (Get-Command git -ErrorAction SilentlyContinue)) {
    throw 'git is not installed. Install Git for Windows, then run this again.'
}
if (-not $DryRun) {
    $principal = New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())
    if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
        throw 'Please run PowerShell as administrator.'
    }
}

$current = (& git -C $RepoDir rev-parse --abbrev-ref HEAD).Trim()
if (-not $Branch) { $Branch = $current }
if ($Branch -eq 'HEAD') { throw 'The clone is not on a branch; name one: .\counter\update.ps1 -Branch develop' }
& git check-ref-format --branch $Branch | Out-Null
if ($LASTEXITCODE -ne 0) { throw "Not a valid branch name: $Branch" }
if (& git -C $RepoDir status --porcelain --untracked-files=no) {
    throw 'The clone has local changes; commit or undo them first (git status).'
}

Write-Host "Tn25 counter update: branch $Branch (data: $DataDir)"

# Fetch before anything stops, so a network problem leaves the running counter untouched.
Step "Fetching $Branch" {
    Invoke-Git fetch --prune origin $Branch
    & git -C $RepoDir rev-parse --verify --quiet "origin/$Branch" | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "Branch $Branch is not on GitHub." }
}

$running = @(Get-Service -Name 'Tn25Counter', 'Tn25CounterWorker' -ErrorAction SilentlyContinue |
        Where-Object { $_.Status -eq 'Running' } | ForEach-Object { $_.Name })

function Restore-CounterService {
    # Put back whatever was running before, so a failed update never leaves the counter down.
    foreach ($id in 'Tn25Counter', 'Tn25CounterWorker') {
        if ($id -in $running) { Start-Service -Name $id -ErrorAction SilentlyContinue }
    }
}

try {
Step 'Stopping the counter services' {
    # The worker depends on the cashier-screen service, so it stops first.
    foreach ($id in 'Tn25CounterWorker', 'Tn25Counter') {
        if (Get-Service -Name $id -ErrorAction SilentlyContinue) { Stop-Service -Name $id -Force }
    }
}

Step 'Backing up the counter database' {
    if (-not (Test-Path $Database)) { Write-Host '    no database yet; nothing to back up'; return }
    New-Item -ItemType Directory -Force -Path $BackupDir | Out-Null
    $stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
    # With the services stopped the database is closed; copy any write-ahead log with it.
    foreach ($suffix in '', '-wal', '-shm') {
        $file = "$Database$suffix"
        if (Test-Path $file) {
            Copy-Item -LiteralPath $file -Destination (Join-Path $BackupDir "counter-$stamp.sqlite3$suffix")
        }
    }
    Write-Host "    saved $BackupDir\counter-$stamp.sqlite3"
    Get-ChildItem -LiteralPath $BackupDir -Filter 'counter-*.sqlite3' |
        Sort-Object Name -Descending | Select-Object -Skip $BackupsToKeep |
        ForEach-Object {
            Remove-Item -LiteralPath $_.FullName -Force
            foreach ($suffix in '-wal', '-shm') {
                if (Test-Path "$($_.FullName)$suffix") { Remove-Item -LiteralPath "$($_.FullName)$suffix" -Force }
            }
        }
}

Step "Switching the code to $Branch" {
    $before = (& git -C $RepoDir rev-parse --short HEAD).Trim()
    if ($Branch -ne $current) {
        # git writes progress to stderr; on Windows PowerShell 5.1 that would stop the script
        # under 'Stop', so let the exit code decide here.
        $ErrorActionPreference = 'Continue'
        & git -C $RepoDir checkout $Branch 2>&1 | Out-Null
        $checkedOut = $LASTEXITCODE -eq 0
        $ErrorActionPreference = 'Stop'
        if (-not $checkedOut) { Invoke-Git checkout -b $Branch --track "origin/$Branch" }
    }
    & git -C $RepoDir merge --ff-only "origin/$Branch"
    if ($LASTEXITCODE -ne 0) { throw "Local $Branch has commits that are not on GitHub; not updating." }
    $after = (& git -C $RepoDir rev-parse --short HEAD).Trim()
    Write-Host "    code: $before -> $after ($Branch)"
}
} catch {
    if (-not $DryRun) {
        Write-Warning 'Update stopped before installing; starting the counter again as it was.'
        Restore-CounterService
    }
    throw
}

$install = Join-Path $PSScriptRoot 'install.ps1'
$installArgs = @{ InstallDir = $InstallDir; DataDir = $DataDir; Port = $Port }
Write-Host '==> Installing the new version'
& $install @installArgs -DryRun:$DryRun
