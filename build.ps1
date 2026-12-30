# Builds dist\PDFToolkit\PDFToolkit.exe (one-folder, no console window).
# Usage:  powershell -ExecutionPolicy Bypass -File build.ps1
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

if (-not (Test-Path .venv)) { python -m venv .venv }
$py = ".venv\Scripts\python.exe"
& $py -m pip install -q -r requirements-dev.txt
& $py -m pytest -q
if ($LASTEXITCODE -ne 0) { throw "Tests failed - not building." }

# Newer PyMuPDF releases pull in AI/layout extras (onnxruntime, numpy, ...)
# that this app never uses; exclude them to keep the build small.
$exclude = "onnxruntime", "numpy", "networkx", "pymupdf4llm", "pymupdf_layout",
           "PIL", "pytest", "yaml", "tabulate", "psutil"

& $py -m PyInstaller main.py `
    --name PDFToolkit `
    --windowed `
    --noconfirm `
    --clean `
    --icon pdf_toolkit\assets\icon.ico `
    --add-data "pdf_toolkit\assets;pdf_toolkit\assets" `
    --collect-data tkinterdnd2 `
    ($exclude | ForEach-Object { "--exclude-module"; $_ })
if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed." }

$size = (Get-ChildItem dist\PDFToolkit -Recurse | Measure-Object Length -Sum).Sum / 1MB
Write-Host ("Built dist\PDFToolkit\PDFToolkit.exe  ({0:N0} MB folder)" -f $size)
