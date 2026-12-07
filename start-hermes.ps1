param(
    [string] $Database,
    [switch] $NoOpen
)

$ErrorActionPreference = 'Stop'
$python = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $python)) {
    $python = (Get-Command python -ErrorAction SilentlyContinue).Source
}
if (-not $python) {
    throw 'Install Python 3.12 and the HERMES project dependencies. See docs/NEXUS.md.'
}
$arguments = @('-m', 'hermes.nexus')
if ($Database) { $arguments += @('--db', [IO.Path]::GetFullPath($Database)) }
if ($NoOpen) { $arguments += '--no-open' }

Push-Location -LiteralPath $PSScriptRoot
try {
    & $python -c "import fastapi, playwright, PIL, uvicorn, win32crypt; import sys; assert (3, 12) <= sys.version_info[:2] < (3, 15); assert int(PIL.__version__.split('.')[0]) >= 13"
    if ($LASTEXITCODE -ne 0) {
        throw 'Install the project in its Python environment before launching. See docs/NEXUS.md.'
    }
    & $python @arguments
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}
finally {
    Pop-Location
}
