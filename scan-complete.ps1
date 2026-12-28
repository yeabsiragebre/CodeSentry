#!/usr/bin/env pwsh
<#
.SYNOPSIS
    Search GitHub commit messages by keyword and report masked credential matches.

.DESCRIPTION
    Uses the durable V6 commit-search runner: keyword queries, a persisted page ledger,
    a shared pool of bounded search-page and commit-detail workers, shared request/rate
    control, and restart recovery. Workers claim pages from one queue; page ranges are
    not assigned to separate scanner processes.
    The runner applies a high-precision public-finding gate before storing a match.
    This wrapper prints a concise masked report, exports a masked CSV, and runs
    enabled disclosure/report stages after any persisted scan. Automatic
    disclosure notices remain pending until an operator approves them.
#>
[CmdletBinding()]
param(
    [ValidateRange(1, 720)][int]$Hours = 1,
    [ValidateRange(1, 50)][int]$StartPage = 1,
    [ValidateRange(1, 50)][int]$EndPage = 10,
    [ValidateRange(0, 10000)][int]$MaxRequests = 0,
    [ValidateRange(0, 2147483647)][int]$MaxCommits = 0,
    [ValidateRange(30, 86400)][int]$MaxSeconds = 7200,
    [ValidateRange(1, 64)][int]$Workers = 16,
    [ValidateRange(1, 100)][int]$PerPage = 100,
    [ValidateRange(0, 2147483647)][int]$ResumeRunId = 0,
    [string]$Database = 'data/CodeSentry.db',
    [switch]$NoPrompt
)

$ErrorActionPreference = 'Stop'
$projectRoot = $PSScriptRoot
$scannerPath = Join-Path $projectRoot 'scripts/scan_commits_v6.py'
$cliPath = Join-Path $projectRoot 'scripts/CodeSentry.py'
$dbPath = Join-Path $projectRoot $Database
$maximumPage = [int][math]::Floor(1000 / $PerPage)
if ($StartPage -gt $EndPage) { throw 'StartPage must be less than or equal to EndPage.' }
if ($EndPage -gt $maximumPage) { throw "With $PerPage results per page, GitHub's 1,000-result window allows pages 1 through $maximumPage." }

if (-not $NoPrompt -and $ResumeRunId -eq 0) {
    foreach ($choice in @(
        @{ Name='Hours'; Prompt="Hours to search back [$Hours]"; Min=1; Max=720 },
        @{ Name='StartPage'; Prompt="First commit-search page [$StartPage]"; Min=1; Max=$maximumPage },
        @{ Name='EndPage'; Prompt="Last commit-search page [$EndPage]"; Min=1; Max=$maximumPage }
    )) {
        $answer = Read-Host $choice.Prompt
        if ([string]::IsNullOrWhiteSpace($answer)) { continue }
        $parsed = 0
        if (-not [int]::TryParse($answer, [ref]$parsed) -or $parsed -lt $choice.Min -or $parsed -gt $choice.Max) {
            throw "$($choice.Name) must be between $($choice.Min) and $($choice.Max)."
        }
        Set-Variable -Name $choice.Name -Value $parsed
    }
    if ($StartPage -gt $EndPage) {
        throw "Last page ($EndPage) must be greater than or equal to first page ($StartPage)."
    }
}

# Prefer the project's installed environment. uv is a fallback for fresh setups.
$pythonCandidates = @()
$venvPython = Join-Path $projectRoot '.venv/Scripts/python.exe'
if (Test-Path -LiteralPath $venvPython) { $pythonCandidates += $venvPython }
$pythonCommand = Get-Command python -ErrorAction SilentlyContinue
if ($pythonCommand) { $pythonCandidates += $pythonCommand.Source }
$script:python = $null
foreach ($candidate in ($pythonCandidates | Select-Object -Unique)) {
    & $candidate -c 'import httpx, pydantic' *> $null
    if ($LASTEXITCODE -eq 0) { $script:python = $candidate; break }
}
$uvCommand = Get-Command uv -ErrorAction SilentlyContinue
$script:useUv = $false
if (-not $script:python -and $uvCommand) {
    $script:python = $uvCommand.Source
    $script:useUv = $true
}
if (-not $script:python) { throw 'Python with httpx and pydantic was not found. Install requirements.txt or install uv.' }

function Invoke-ProjectPython([string[]]$PythonArgs) {
    if ($script:useUv) {
        & $script:python run --isolated --python 3.13 --with httpx --with pydantic python @PythonArgs
    } else {
        & $script:python @PythonArgs
    }
}

function Get-ProjectSetting([string]$Name, [string]$Default = '') {
    $processValue = [Environment]::GetEnvironmentVariable($Name)
    if (-not [string]::IsNullOrWhiteSpace($processValue)) { return $processValue.Trim() }
    $settingsFile = Join-Path $projectRoot '.env'
    if (Test-Path -LiteralPath $settingsFile) {
        foreach ($settingsLine in Get-Content -LiteralPath $settingsFile) {
            if ($settingsLine -match ('^\s*' + [regex]::Escape($Name) + '\s*=\s*(.*?)\s*$')) {
                return $Matches[1].Trim().Trim('"').Trim("'")
            }
        }
    }
    return $Default
}

# Read GitHub account configuration from the local ignored .env; never print or pass tokens in args.
# Prefer the canonical CodeSentry variable names and retain the original names as aliases.
$originalCodeSentryToken = $env:CODESENTRY_GITHUB_TOKEN
$originalCodeSentryTokens = $env:CODESENTRY_GITHUB_TOKENS
$originalToken = $env:GITHUB_TOKEN
$originalTokens = $env:GITHUB_TOKENS
$loadedToken = $false
$envFile = Join-Path $projectRoot '.env'
if ([string]::IsNullOrWhiteSpace($env:CODESENTRY_GITHUB_TOKENS) -and (Test-Path -LiteralPath $envFile)) {
    foreach ($line in Get-Content -LiteralPath $envFile) {
        if ($line -match '^\s*CODESENTRY_GITHUB_TOKENS\s*=\s*(.*?)\s*$') {
            $candidate = $Matches[1].Trim().Trim('"').Trim("'")
            if (-not [string]::IsNullOrWhiteSpace($candidate)) {
                $env:CODESENTRY_GITHUB_TOKENS = $candidate
                $loadedToken = $true
                break
            }
        }
    }
}
if ([string]::IsNullOrWhiteSpace($env:CODESENTRY_GITHUB_TOKEN) -and (Test-Path -LiteralPath $envFile)) {
    foreach ($line in Get-Content -LiteralPath $envFile) {
        if ($line -match '^\s*CODESENTRY_GITHUB_TOKEN\s*=\s*(.*?)\s*$') {
            $candidate = $Matches[1].Trim().Trim('"').Trim("'")
            if (-not [string]::IsNullOrWhiteSpace($candidate)) {
                $env:CODESENTRY_GITHUB_TOKEN = $candidate
                $loadedToken = $true
                break
            }
        }
    }
}
if ([string]::IsNullOrWhiteSpace($env:CODESENTRY_GITHUB_TOKENS) -and
    [string]::IsNullOrWhiteSpace($env:CODESENTRY_GITHUB_TOKEN) -and
    [string]::IsNullOrWhiteSpace($env:GITHUB_TOKENS) -and
    [string]::IsNullOrWhiteSpace($env:GITHUB_TOKEN) -and (Test-Path -LiteralPath $envFile)) {
    foreach ($line in Get-Content -LiteralPath $envFile) {
        if ($line -match '^\s*GITHUB_TOKENS\s*=\s*(.*?)\s*$') {
            $candidate = $Matches[1].Trim().Trim('"').Trim("'")
            if (-not [string]::IsNullOrWhiteSpace($candidate)) {
                $env:GITHUB_TOKENS = $candidate
                $loadedToken = $true
                break
            }
        }
    }
}
if ([string]::IsNullOrWhiteSpace($env:CODESENTRY_GITHUB_TOKENS) -and
    [string]::IsNullOrWhiteSpace($env:CODESENTRY_GITHUB_TOKEN) -and
    [string]::IsNullOrWhiteSpace($env:GITHUB_TOKENS) -and
    [string]::IsNullOrWhiteSpace($env:GITHUB_TOKEN) -and (Test-Path -LiteralPath $envFile)) {
    foreach ($line in Get-Content -LiteralPath $envFile) {
        if ($line -match '^\s*GITHUB_TOKEN\s*=\s*(.*?)\s*$') {
            $candidate = $Matches[1].Trim().Trim('"').Trim("'")
            if (-not [string]::IsNullOrWhiteSpace($candidate)) {
                $env:GITHUB_TOKEN = $candidate
                $loadedToken = $true
                break
            }
        }
    }
}
if ([string]::IsNullOrWhiteSpace($env:CODESENTRY_GITHUB_TOKENS) -and
    [string]::IsNullOrWhiteSpace($env:CODESENTRY_GITHUB_TOKEN) -and
    [string]::IsNullOrWhiteSpace($env:GITHUB_TOKENS) -and
    [string]::IsNullOrWhiteSpace($env:GITHUB_TOKEN)) {
    throw 'No GitHub tokens configured. Set CODESENTRY_GITHUB_TOKENS or CODESENTRY_GITHUB_TOKEN in .env or the current PowerShell session.'
}

# Pass supported local-review settings to the scanner process without putting
# secret values in command arguments or console output.
$localReviewSettingNames = @(
    'CODESENTRY_LOCAL_REVIEW_ENABLED', 'CODESENTRY_FINGERPRINT_KEY'
)
$originalLocalReviewSettings = @{}
foreach ($settingName in $localReviewSettingNames) {
    if (-not [string]::IsNullOrWhiteSpace([Environment]::GetEnvironmentVariable($settingName))) { continue }
    $originalLocalReviewSettings[$settingName] = $null
    $settingValue = Get-ProjectSetting $settingName
    if (-not [string]::IsNullOrWhiteSpace($settingValue)) {
        [Environment]::SetEnvironmentVariable($settingName, $settingValue, 'Process')
    }
}

# The primary worker and post-scan CLI use the same Neon database when its
# URLs are configured locally. Keep connection strings in process environment
# only; never print them or add them to Python command arguments.
$databaseSettingNames = @(
    'DATABASE_URL',
    'DATABASE_URL_UNPOOLED',
    'CODESENTRY_DATABASE_URL',
    'CODESENTRY_DATABASE_URL_UNPOOLED'
)
$originalDatabaseSettings = @{}
foreach ($settingName in $databaseSettingNames) {
    if (-not [string]::IsNullOrWhiteSpace([Environment]::GetEnvironmentVariable($settingName))) { continue }
    $originalDatabaseSettings[$settingName] = $null
    $settingValue = Get-ProjectSetting $settingName
    if (-not [string]::IsNullOrWhiteSpace($settingValue)) {
        [Environment]::SetEnvironmentVariable($settingName, $settingValue, 'Process')
    }
}
$databaseArgs = @()
if ([string]::IsNullOrWhiteSpace($env:DATABASE_URL) -and [string]::IsNullOrWhiteSpace($env:CODESENTRY_DATABASE_URL)) {
    $databaseArgs = @('--db', $dbPath)
}

try {
    Push-Location $projectRoot
    Write-Host ''
    Write-Host 'GITHUB COMMIT-MESSAGE KEYWORD SCAN' -ForegroundColor Cyan
    Write-Host "Search mode: commit-message phrases | Hours: $Hours | Pages: $StartPage-$EndPage at $PerPage results/page"
    $requestLimitText = if ($MaxRequests -eq 0) { 'no per-run request cap (GitHub limits apply)' } else { "$MaxRequests requests" }
    $commitLimitText = if ($MaxCommits -eq 0) { 'no unique-commit cap' } else { "$MaxCommits unique commits" }
    Write-Host "Limits: $requestLimitText, $commitLimitText, $MaxSeconds seconds | workers: $Workers (shared page/detail pool)"
    Write-Host 'Workers claim distinct keyword/page tasks from one shared queue; each requested task is queued once.' -ForegroundColor Gray
    Write-Host 'Findings use provider formats and strict generic assignment checks. Values remain masked.' -ForegroundColor Gray
    Write-Host 'No repository discovery or provider verification is run. Local review and report stages run for persisted results.' -ForegroundColor Gray

    $scanArgs = @(
        $scannerPath,
        '--hours', $Hours,
        '--slice-minutes', ($Hours * 60),
        '--min-slice-minutes', 15,
        '--start-page', $StartPage,
        '--max-pages-per-query', $EndPage,
        '--per-page', $PerPage,
        '--max-commits', $MaxCommits,
        '--workers', $Workers,
        '--max-seconds', $MaxSeconds
    )
    $scanArgs += $databaseArgs
    if ($MaxRequests -gt 0) { $scanArgs += @('--max-requests', $MaxRequests) }
    if ($ResumeRunId -gt 0) {
        $scanArgs += @('--resume-run', $ResumeRunId)
        Write-Host "Resuming existing commit-search run $ResumeRunId; retain its original page-size and bounds."
    }
    # Stream progress as it happens while retaining the final run summary for
    # report/export handling below. Capturing with @() hides progress until the
    # entire scan ends, which makes a slow search look stalled. Python's stderr
    # is diagnostic output, not a PowerShell terminating error. Keep the strict
    # preference for wrapper logic, but temporarily make native stderr records
    # non-terminating so one recoverable API error cannot kill the scan pipeline.
    $scanOutput = @()
    $scanErrorActionPreference = $ErrorActionPreference
    try {
        $ErrorActionPreference = 'Continue'
        if ($script:useUv) {
            & $script:python run --isolated --python 3.13 --with httpx --with pydantic --with 'psycopg[binary,pool]' python @scanArgs 2>&1 |
                Tee-Object -Variable scanOutput
        } else {
            & $script:python @scanArgs 2>&1 | Tee-Object -Variable scanOutput
        }
        $scanExitCode = $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $scanErrorActionPreference
    }
    # Support the current summary ("Run ID: 123") and older runner summaries ("Run 123:").
    # Python may emit ANSI color sequences even when output is piped; strip them
    # before matching so visible summary text remains parseable in PowerShell.
    $scanLines = @($scanOutput | ForEach-Object { [string]$_ })
    $scanText = $scanLines -join [Environment]::NewLine
    $ansiEscape = [char]27
    $scanText = [regex]::Replace($scanText, "$ansiEscape\[[0-?]*[ -/]*[@-~]", '')
    $runMatch = [regex]::Match($scanText, '(?i)\bRun\s+ID\s*:\s*(\d+)\b')
    if (-not $runMatch.Success) {
        $runMatch = [regex]::Match($scanText, '(?im)^\s*Run\s+(\d+)\s*:')
    }
    if (-not $runMatch.Success) {
        if ($scanExitCode -eq 0) { $scanExitCode = 1 }
        throw "Scanner did not report a run ID (exit $scanExitCode)."
    }

    $runId = [int]$runMatch.Groups[1].Value
    Write-Host "`nMasked commit-search findings for run $runId" -ForegroundColor Cyan
    $reportArgs = @($cliPath) + $databaseArgs + @('findings', '--run', $runId, '--commit-report', '--limit', 15)
    Invoke-ProjectPython $reportArgs
    if ($LASTEXITCODE -ne 0) { Write-Warning 'Could not read the masked findings report.' }

    $timestamp = Get-Date -Format 'yyyyMMdd-HHmmss'
    $reportPath = Join-Path (Join-Path $projectRoot 'data') "findings-${Hours}h-commit-search-$timestamp.csv"
    $reportDirectory = Split-Path -Parent $reportPath
    if (-not (Test-Path -LiteralPath $reportDirectory)) { New-Item -ItemType Directory -Path $reportDirectory -Force | Out-Null }
    $exportArgs = @($cliPath) + $databaseArgs + @('findings', '--run', $runId, '--commit-report', '--csv', $reportPath)
    Invoke-ProjectPython $exportArgs
    if ($LASTEXITCODE -ne 0) { Write-Warning 'Masked CSV export failed.' }

    # Try enabled mail workers for any persisted run, including partial runs
    # stopped by time, commit, request, rate, or other scan limits. The scan's
    # exit code is preserved below after reporting and mail attempts.
    $mailEnabled = (Get-ProjectSetting 'CODESENTRY_DISCLOSURE_EMAIL_ENABLED' 'true').ToLowerInvariant() -eq 'true'
    $autoEnabled = (Get-ProjectSetting 'CODESENTRY_DISCLOSURE_AUTO_SEND_ENABLED' 'true').ToLowerInvariant() -eq 'true'
    $approvalRequired = (Get-ProjectSetting 'CODESENTRY_DISCLOSURE_HUMAN_APPROVAL_REQUIRED' 'false').ToLowerInvariant() -eq 'true'
    $operatorReportEnabled = (Get-ProjectSetting 'CODESENTRY_OPERATOR_REPORT_EMAIL_ENABLED' 'false').ToLowerInvariant() -eq 'true'

    if ($mailEnabled -and $autoEnabled) {
        $approvalText = if ($approvalRequired) { 'required' } else { 'not required' }
        Write-Host "Processing eligible disclosure candidates for run $runId (scan exit $scanExitCode); human approval $approvalText." -ForegroundColor Cyan
        $autoArgs = @($cliPath) + $databaseArgs + @('disclosure', 'auto-worker', '--limit', '0', '--run-id', $runId)
        $autoOutput = @(Invoke-ProjectPython $autoArgs 2>&1)
        $autoOutput | ForEach-Object { Write-Host $_ }
        if ($LASTEXITCODE -ne 0) { Write-Warning 'Automatic disclosure worker failed; scan results remain saved.' }
    } elseif (-not $mailEnabled) {
        Write-Host 'Disclosure email: disabled by CODESENTRY_DISCLOSURE_EMAIL_ENABLED.' -ForegroundColor Gray
    } else {
        Write-Host 'Disclosure email: not sent (automatic delivery is disabled).' -ForegroundColor Gray
    }
    if ($operatorReportEnabled) {
        Write-Host 'Sending aggregate-only operator report...' -ForegroundColor Cyan
        $operatorReportArgs = @($cliPath) + $databaseArgs + @('disclosure', 'report-email')
        $reportOutput = @(Invoke-ProjectPython $operatorReportArgs 2>&1)
        $reportOutput | ForEach-Object { Write-Host $_ }
        if ($LASTEXITCODE -ne 0) { Write-Warning 'Operator report email failed; scan results remain saved.' }
    } else {
        Write-Host 'Operator report email: disabled.' -ForegroundColor Gray
    }

    Write-Host 'Keyword search is bounded by indexed commit messages, selected pages, request/time limits, and returned patches.' -ForegroundColor Gray
    exit $scanExitCode
} finally {
    Pop-Location -ErrorAction SilentlyContinue
    if ($loadedToken) {
        if ($null -ne $originalCodeSentryTokens) { $env:CODESENTRY_GITHUB_TOKENS = $originalCodeSentryTokens }
        else { Remove-Item Env:CODESENTRY_GITHUB_TOKENS -ErrorAction SilentlyContinue }
        if ($null -ne $originalCodeSentryToken) { $env:CODESENTRY_GITHUB_TOKEN = $originalCodeSentryToken }
        else { Remove-Item Env:CODESENTRY_GITHUB_TOKEN -ErrorAction SilentlyContinue }
        if ($null -ne $originalTokens) { $env:GITHUB_TOKENS = $originalTokens }
        else { Remove-Item Env:GITHUB_TOKENS -ErrorAction SilentlyContinue }
        if ($null -ne $originalToken) { $env:GITHUB_TOKEN = $originalToken }
        else { Remove-Item Env:GITHUB_TOKEN -ErrorAction SilentlyContinue }
    }
    elseif ($null -ne $originalToken) { $env:GITHUB_TOKEN = $originalToken }
    foreach ($settingName in $originalLocalReviewSettings.Keys) {
        [Environment]::SetEnvironmentVariable($settingName, $null, 'Process')
    }
    foreach ($settingName in $originalDatabaseSettings.Keys) {
        [Environment]::SetEnvironmentVariable($settingName, $null, 'Process')
    }
}
