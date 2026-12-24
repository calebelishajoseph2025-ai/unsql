$ErrorActionPreference = 'Stop'
$project = Split-Path -Parent $PSScriptRoot
$python = Join-Path $project '.venv\Scripts\python.exe'
$cli = Join-Path $project '.venv\Scripts\unsql.exe'
$client = Join-Path $project '.venv\Scripts\unsql-tui.exe'

$goVersion = go env GOVERSION
if ($LASTEXITCODE -ne 0 -or $goVersion -notmatch '^go(\d+\.\d+\.\d+)$') {
    throw 'Install Go 1.27.5 or newer to build the terminal client.'
}
if ([version]$Matches[1] -lt [version]'1.27.5') {
    throw 'Go 1.27.5 or newer is required to build the terminal client (GO-2026-7038).'
}

uv sync --project $project --locked --inexact --extra keyring
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
go -C (Join-Path $project 'clients\tui') build -trimpath -o $client .
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
if (-not (Test-Path -LiteralPath $python) -or -not (Test-Path -LiteralPath $cli)) {
    throw 'The checkout must use its local .venv.'
}

$bin = uv tool dir --bin
if ($LASTEXITCODE -ne 0 -or -not $bin) { throw 'Could not locate the uv tool directory.' }
$null = New-Item -ItemType Directory -Path $bin -Force
$shim = Join-Path $bin 'unsql.cmd'
$legacy = Get-Command unsql -ErrorAction SilentlyContinue
if ($legacy -and $legacy.Source -ne $shim) {
    throw "The command unsql already resolves to $($legacy.Source)."
}
$marker = '@rem UNSQL checkout launcher'
if ((Test-Path -LiteralPath $shim) -and (Get-Content -LiteralPath $shim -TotalCount 1) -ne $marker) {
    throw "The existing launcher at $shim is managed by another install."
}
$quotedCli = $cli.Replace('%', '%%')
$launcher = @($marker, '@echo off', ('"{0}" %*' -f $quotedCli))
[System.IO.File]::WriteAllLines($shim, $launcher, [System.Text.Encoding]::Default)

if (-not (($env:Path -split ';').TrimEnd('\') -contains $bin.TrimEnd('\'))) {
    Write-Output "Add $bin to your user PATH to launch UNSQL as 'unsql'."
} else {
    Write-Output "Installed $shim. Run 'unsql' from PowerShell."
}
