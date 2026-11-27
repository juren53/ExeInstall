# ExeInstall - GitHub release script
#
# Publishes the version in src/exeinstall/constants.py (APP_VERSION) as a GitHub
# release "vX.Y.Z" with dist\ExeInstall.exe and dist\ExeInstallGui.exe (+ a .sha256
# file for each) attached.
#
# Usage:
#   .\release.ps1 -DryRun        # run every check and build, write the notes, publish nothing
#   .\release.ps1                # build, check, show summary, ask before publishing
#   .\release.ps1 -Yes           # same, without the confirmation prompt
#   .\release.ps1 -SkipBuild     # reuse the existing dist\ EXEs (their version must match)
#   .\release.ps1 -Draft         # create the release as a draft (publish later on GitHub)
#   .\release.ps1 -NotesFile x.md
#   .\release.ps1 -SkipCI        # EMERGENCY ONLY: publish even if CI is not green
#
# If .github/workflows/ci.yml exists, the commit being released must have a green
# GitHub Actions run (it waits for a run still in progress). Without a workflow the
# CI check is skipped with a warning.
# Release notes = notes/release/vX.Y.Z.md if present (hand-written highlights),
# otherwise the CHANGELOG.md section for X.Y.Z; a Download section (sizes, SHA-256)
# is always appended.

param(
    [switch]$DryRun,
    [switch]$SkipBuild,
    [switch]$Draft,
    [switch]$Yes,
    [switch]$SkipCI,
    [string]$NotesFile = ""
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Root

$Repo     = "juren53/ExeInstall"
$ExeNames = @("ExeInstall.exe", "ExeInstallGui.exe")
$ExePaths = $ExeNames | ForEach-Object { Join-Path $Root "dist\$_" }

function Step($msg) { Write-Host "`n== $msg" -ForegroundColor Cyan }
function Ok($msg)   { Write-Host "  [ OK ] $msg" -ForegroundColor Green }
function Warn($msg) { Write-Host "  [WARN] $msg" -ForegroundColor Yellow }
function Fail($msg) { Write-Host "RELEASE STOPPED: $msg" -ForegroundColor Red; exit 1 }

function Invoke-Git {
    # Local "Continue": under Windows PowerShell 5.1 + Stop, git's stderr would abort the script
    $ErrorActionPreference = "Continue"
    $out = & git.exe @args 2>&1 | ForEach-Object { "$_" }
    if ($LASTEXITCODE -ne 0) { Fail "git $args failed:`n$($out -join "`n")" }
    return $out
}

# ── Version ──────────────────────────────────────────────────────
$constants = Get-Content "src\exeinstall\constants.py" -Raw -Encoding UTF8
if ($constants -notmatch '(?m)^APP_VERSION\s*=\s*"([^"]+)"') { Fail "APP_VERSION not found in constants.py" }
$Version = $Matches[1]
$Tag = "v$Version"
Write-Host "Releasing ExeInstall $Tag" -ForegroundColor White

# ── Pre-flight checks ────────────────────────────────────────────
Step "Pre-flight checks"

if (-not (Get-Command gh -ErrorAction SilentlyContinue)) { Fail "GitHub CLI (gh) not found. Install from https://cli.github.com" }
& gh auth status *> $null
if ($LASTEXITCODE -ne 0) { Fail "gh is not logged in. Run: gh auth login" }
Ok "gh installed and authenticated"

$dirty = Invoke-Git status --porcelain
if ($dirty) { Fail "Working tree has uncommitted changes:`n$($dirty -join "`n")`nCommit or stash them first." }
Ok "working tree clean"

$branch = (Invoke-Git rev-parse --abbrev-ref HEAD).Trim()
Invoke-Git fetch --quiet origin | Out-Null
$local  = (Invoke-Git rev-parse HEAD).Trim()
$remote = (& git rev-parse "origin/$branch" 2>$null)
if ($LASTEXITCODE -ne 0 -or -not $remote) { Fail "Branch '$branch' has no origin/$branch. Push it first." }
if ($local -ne $remote.Trim()) { Fail "HEAD ($($local.Substring(0,7))) differs from origin/$branch. Push or pull first." }
Ok "branch '$branch' in sync with origin ($($local.Substring(0,7)))"
if ($branch -ne "master") { Warn "releasing from '$branch', not master" }

if (& git tag --list $Tag) { Fail "Tag $Tag already exists locally. Bump APP_VERSION for a new release." }
& gh release view $Tag --repo $Repo *> $null
if ($LASTEXITCODE -eq 0) { Fail "Release $Tag already exists on GitHub." }
Ok "tag/release $Tag not used yet"

$changelog = Get-Content "CHANGELOG.md" -Raw -Encoding UTF8
$hdr = "(?m)^## ExeInstall \[" + [regex]::Escape($Version) + "\] - .+$"
if ($changelog -notmatch $hdr) { Fail "CHANGELOG.md has no '## ExeInstall [$Version] - YYYY-MM-DD HHMM CST' header." }
Ok "CHANGELOG.md has a $Version entry"

$readme = Get-Content "README.md" -Raw -Encoding UTF8
if ($readme -notmatch ("\*\*Current version:\*\* " + [regex]::Escape($Version) + "\b")) {
    Warn "README.md 'Current version' is not $Version"
}
$claude = Get-Content "CLAUDE.md" -Raw -Encoding UTF8 -ErrorAction SilentlyContinue
if ($claude -and $claude -notmatch ("Current version: v" + [regex]::Escape($Version) + "\b")) {
    Warn "CLAUDE.md 'Current version' is not v$Version"
}

# ── CI must be green for this exact commit ───────────────────────
$short = $local.Substring(0, 7)
if ($SkipCI) {
    Warn "CI check skipped (-SkipCI) for $short"
} elseif (-not (Test-Path ".github\workflows\ci.yml")) {
    Warn "no .github/workflows/ci.yml - CI check skipped (local build_exe.ps1 tests still gate the release)"
} else {
    $run = $null
    for ($i = 0; $i -lt 7 -and -not $run; $i++) {
        # A just-pushed commit can take a few seconds to get its CI run registered
        if ($i -gt 0) { Start-Sleep -Seconds 10 }
        $json = & gh run list --repo $Repo --workflow ci.yml --commit $local --limit 1 `
                    --json databaseId,status,conclusion,url --jq '.[0]' 2>$null
        if ($LASTEXITCODE -eq 0 -and $json -and $json -ne 'null') { $run = $json | ConvertFrom-Json }
    }
    if (-not $run) { Fail "No CI run found for $short on GitHub. Was it pushed? See https://github.com/$Repo/actions" }

    if ($run.status -ne "completed") {
        Write-Host "  [WAIT] CI for $short is '$($run.status)' - waiting for it to finish ($($run.url))" -ForegroundColor Yellow
        & gh run watch $run.databaseId --repo $Repo --interval 20 *> $null
        $run = & gh run view $run.databaseId --repo $Repo --json status,conclusion,url | ConvertFrom-Json
    }
    if ($run.conclusion -ne "success") {
        Fail "CI for $short finished as '$($run.conclusion)': $($run.url)`nFix the failure and push again (or use -SkipCI in an emergency)."
    }
    Ok "CI passed for $short"
}

# ── Build (tests + EXEs + self-tests) ────────────────────────────
if ($SkipBuild) {
    Step "Using existing EXEs (-SkipBuild)"
    foreach ($p in $ExePaths) { if (-not (Test-Path $p)) { Fail "$p not found. Run without -SkipBuild." } }
} else {
    Step "Building (build_exe.ps1: tests, PyInstaller, self-tests)"
    & (Join-Path $Root "build_exe.ps1")
    if ($LASTEXITCODE -ne 0) { Fail "build_exe.ps1 failed." }
}

$commitTime = [DateTime]::Parse((Invoke-Git log -1 --format=%cI).Trim())
foreach ($p in $ExePaths) {
    $item = Get-Item $p
    $exeVersion = $item.VersionInfo.ProductVersion
    if ($exeVersion -ne $Version) { Fail "$($item.Name) ProductVersion is '$exeVersion', expected '$Version'. Rebuild." }
    if ($item.LastWriteTime -lt $commitTime) { Fail "$($item.Name) is older than the last commit. Rebuild (omit -SkipBuild)." }
    Ok "$($item.Name) version $exeVersion"
}

# ── Release notes + checksums ────────────────────────────────────
Step "Preparing release notes"
New-Item -ItemType Directory -Force -Path (Join-Path $Root "build") | Out-Null
$utf8 = New-Object Text.UTF8Encoding $false
$assets = @()
$downloads = @()
foreach ($p in $ExePaths) {
    $name   = Split-Path $p -Leaf
    $hash   = (Get-FileHash $p -Algorithm SHA256).Hash.ToLower()
    $sizeMB = [math]::Round((Get-Item $p).Length / 1MB, 1)
    $shaOut = Join-Path $Root "build\$name.sha256"
    [IO.File]::WriteAllText($shaOut, "$hash  $name`n", $utf8)
    $assets += @($p, $shaOut)
    $downloads += "- ``$name`` ($sizeMB MB) - SHA-256: ``$hash``"
}

$highlights = Join-Path $Root "notes\release\$Tag.md"
if ($NotesFile) {
    if (-not (Test-Path $NotesFile)) { Fail "Notes file not found: $NotesFile" }
    $body = Get-Content $NotesFile -Raw -Encoding UTF8
    $source = $NotesFile
} elseif (Test-Path $highlights) {
    $body = Get-Content $highlights -Raw -Encoding UTF8
    $source = "notes\release\$Tag.md"
} else {
    # CHANGELOG section: from this version's header up to the next '## ' header
    $m = [regex]::Match($changelog, "$hdr\r?\n(?<s>[\s\S]*?)(?=\r?\n## |\z)")
    $body = $m.Groups['s'].Value.Trim()
    $source = "CHANGELOG.md"
}

$notes = @"
$($body.Trim())

### Download
Download **both** EXEs into the same folder. ``ExeInstallGui.exe`` runs ``ExeInstall.exe`` from its own folder to do the work. Both are single-file executables; nothing needs installing.
$($downloads -join "`n")

Full details: [CHANGELOG.md](https://github.com/$Repo/blob/$Tag/CHANGELOG.md)
"@

$notesOut = Join-Path $Root "build\release_notes_$Tag.md"
[IO.File]::WriteAllText($notesOut, $notes, $utf8)
Ok "notes from $source  ->  build\release_notes_$Tag.md"

# ── Summary / confirm ────────────────────────────────────────────
Step "Summary"
Write-Host "  Release : $Tag  ($(if ($Draft) {'draft'} else {'public'}))"
Write-Host "  Commit  : $local  ($branch)"
foreach ($d in $downloads) { Write-Host "  Asset   $d" }
Write-Host "  Notes   : $notesOut"

if ($DryRun) {
    Write-Host "`nDry run complete. Nothing was published." -ForegroundColor Yellow
    exit 0
}
if (-not $Yes) {
    $answer = Read-Host "`nPublish $Tag to https://github.com/$Repo ? (y/N)"
    if ($answer -notmatch '^(y|yes)$') { Write-Host "Cancelled. Nothing was published."; exit 0 }
}

# ── Publish ──────────────────────────────────────────────────────
Step "Publishing"
# Annotated tag on the checked commit, pushed before the release so --verify-tag holds
Invoke-Git tag -a $Tag -m "ExeInstall $Version" $local | Out-Null
Invoke-Git push --quiet origin $Tag | Out-Null
Ok "tag $Tag pushed"

$ghArgs = @("release", "create", $Tag) + $assets + @(
          "--repo", $Repo, "--verify-tag",
          "--title", "ExeInstall $Tag", "--notes-file", $notesOut)
if ($Draft) { $ghArgs += "--draft" }
& gh @ghArgs
if ($LASTEXITCODE -ne 0) { Fail "gh release create failed (tag $Tag was pushed; delete it or retry)." }

$url = (& gh release view $Tag --repo $Repo --json url --jq .url)
Write-Host "`nReleased: $url" -ForegroundColor Green
