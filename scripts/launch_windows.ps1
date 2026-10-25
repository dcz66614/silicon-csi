$ErrorActionPreference = "Stop"
Set-Location -LiteralPath (Join-Path $PSScriptRoot "..")

if (-not (Test-Path -LiteralPath ".venv\Scripts\python.exe")) {
    Write-Error "Missing .venv. Run: uv sync --extra dev"
    exit 2
}

& ".venv\Scripts\python.exe" -m streamlit run app.py
exit $LASTEXITCODE
