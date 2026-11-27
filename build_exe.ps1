# ExeInstall - PyInstaller build script
#
# Usage:
#   .\build_exe.ps1               # tests, version resources, build, self-test
#   .\build_exe.ps1 -SkipTests    # skip the pytest gate
#
# Output: dist\ExeInstall.exe (CLI) and dist\ExeInstallGui.exe (GUI, drives the CLI).
# Ship them together: the GUI looks for ExeInstall.exe in its own folder.

param(
    [switch]$SkipTests
)

$ErrorActionPreference = "Stop"
$ScriptDir  = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $ScriptDir

$VenvDir    = Join-Path $ScriptDir "venv"
$VenvPython = Join-Path $VenvDir "Scripts\python.exe"
$SpecFile   = Join-Path $ScriptDir "ExeInstall.spec"
$CliExe     = Join-Path $ScriptDir "dist\ExeInstall.exe"
$GuiExe     = Join-Path $ScriptDir "dist\ExeInstallGui.exe"

function Step($msg) { Write-Host "`n== $msg" -ForegroundColor Cyan }
function Fail($msg) { Write-Host "BUILD FAILED: $msg" -ForegroundColor Red; exit 1 }

# ── Virtual environment ──────────────────────────────────────────
if (-not (Test-Path $VenvPython)) {
    Step "Creating virtual environment"
    $py = Get-Command py -ErrorAction SilentlyContinue
    if (-not $py) { $py = Get-Command python -ErrorAction SilentlyContinue }
    if (-not $py) { Fail "No Python found. Install Python 3.10+ from https://python.org" }
    & $py.Source -m venv $VenvDir
    if ($LASTEXITCODE -ne 0) { Fail "Could not create venv." }
}

Step "Installing dependencies + PyInstaller"
& $VenvPython -m pip install --upgrade pip --quiet
& $VenvPython -m pip install -r requirements.txt pyinstaller pytest --quiet
if ($LASTEXITCODE -ne 0) { Fail "pip install failed." }

# ── Test gate ────────────────────────────────────────────────────
if (-not $SkipTests) {
    Step "Running tests"
    & $VenvPython -m pytest tests -q -p no:cacheprovider
    if ($LASTEXITCODE -ne 0) { Fail "Tests failed (use -SkipTests to override)." }
}

# ── Version resources ────────────────────────────────────────────
Step "Generating version resources"
& $VenvPython generate_version_info.py
if ($LASTEXITCODE -ne 0) { Fail "generate_version_info.py failed." }
$constants = Get-Content "src\exeinstall\constants.py" -Raw -Encoding UTF8
if ($constants -notmatch '(?m)^APP_VERSION\s*=\s*"([^"]+)"') { Fail "APP_VERSION not found in constants.py" }
$Version = $Matches[1]

# ── Clean ────────────────────────────────────────────────────────
foreach ($dir in @("build", "dist")) {
    $full = Join-Path $ScriptDir $dir
    if (Test-Path $full) { Write-Host "Removing $dir\ ..."; Remove-Item -Recurse -Force $full }
}

# ── Build ────────────────────────────────────────────────────────
Step "Running PyInstaller"
& $VenvPython -m PyInstaller $SpecFile --noconfirm
if ($LASTEXITCODE -ne 0) { Fail "PyInstaller exited with code $LASTEXITCODE." }
foreach ($exe in @($CliExe, $GuiExe)) {
    if (-not (Test-Path $exe)) { Fail "PyInstaller reported success but $exe is missing." }
    $pv = (Get-Item $exe).VersionInfo.ProductVersion
    if ($pv -ne $Version) { Fail "$exe ProductVersion is '$pv', expected '$Version'." }
}

# ── Self-test the CLI ────────────────────────────────────────────
Step "Self-testing ExeInstall.exe"
$out = & $CliExe --version 2>&1
if ($LASTEXITCODE -ne 0 -or "$out" -notmatch [regex]::Escape($Version)) { Fail "ExeInstall.exe --version: $out" }
Write-Host "  [ OK ] --version -> $out" -ForegroundColor Green
$json = & $CliExe --cli --list --json | Out-String
try { $list = $json | ConvertFrom-Json } catch { Fail "ExeInstall.exe --list --json gave invalid JSON:`n$json" }
Write-Host "  [ OK ] --list --json -> $($list.candidates.Count) candidate dirs" -ForegroundColor Green

# ── Self-test the GUI (offscreen; checks it can drive the CLI) ───
Step "Self-testing ExeInstallGui.exe"
New-Item -ItemType Directory -Force -Path (Join-Path $ScriptDir "build") | Out-Null
$Report = Join-Path $ScriptDir "build\selftest.json"
Remove-Item $Report -ErrorAction SilentlyContinue
$proc = Start-Process -FilePath $GuiExe -ArgumentList @("--self-test", "`"$Report`"") `
                      -PassThru -WindowStyle Hidden
$proc | Wait-Process -Timeout 120 -ErrorAction SilentlyContinue
if (-not $proc.HasExited) {
    Get-CimInstance Win32_Process -Filter "ParentProcessId=$($proc.Id)" |
        ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
    Stop-Process -Id $proc.Id -Force -ErrorAction SilentlyContinue
    Fail "GUI self-test did not finish in 120 s; the EXE probably crashed at startup. Run dist\ExeInstallGui.exe to see the error."
}
if (-not (Test-Path $Report)) { Fail "GUI self-test produced no report (exit $($proc.ExitCode))." }
$result = Get-Content $Report -Raw -Encoding UTF8 | ConvertFrom-Json
foreach ($check in $result.checks.PSObject.Properties) {
    $mark  = if ($check.Value) { "[ OK ]" } else { "[FAIL]" }
    $color = if ($check.Value) { "Green" } else { "Red" }
    Write-Host ("  {0} {1}" -f $mark, $check.Name) -ForegroundColor $color
}
foreach ($item in $result.info.PSObject.Properties) {
    Write-Host ("         {0}: {1}" -f $item.Name, $item.Value) -ForegroundColor DarkGray
}
if (-not $result.passed) { Fail "GUI self-test checks failed - see $Report" }

# ── Done ─────────────────────────────────────────────────────────
foreach ($exe in @($CliExe, $GuiExe)) {
    $size = [math]::Round((Get-Item $exe).Length / 1MB, 1)
    Write-Host "Built: $exe  ($size MB, v$Version)" -ForegroundColor Green
}
