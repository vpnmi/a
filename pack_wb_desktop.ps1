# Pack WB desktop (PyInstaller). Run from repo root.
# Usage:
#   .\pack_wb_desktop.ps1
#   .\pack_wb_desktop.ps1 -Python "C:\path\to\python.exe"

param(
    [string] $Python = ""
)

$ErrorActionPreference = "Stop"
$Root = $PSScriptRoot
Set-Location $Root

function Resolve-Python {
    if ($Python -and (Test-Path -LiteralPath $Python)) {
        return $Python
    }
    $candidates = @(
        (Join-Path $Root "venv\Scripts\python.exe"),
        (Join-Path $Root ".venv\Scripts\python.exe"),
        (Join-Path $Root "wb\venv\Scripts\python.exe")
    )
    foreach ($c in $candidates) {
        if (Test-Path -LiteralPath $c) {
            return $c
        }
    }
    return "python"
}

$py = Resolve-Python
$specObj = Get-ChildItem -Path $Root -Filter "*.spec" -File |
    Where-Object { $_.Name -like "WB*" } |
    Select-Object -First 1
if (-not $specObj) {
    throw "Missing WB*.spec in repo root."
}
$spec = $specObj.FullName

Write-Host ("Python: " + $py)
Write-Host ("Spec: " + $spec)
& $py -m PyInstaller --clean --noconfirm $spec
exit $LASTEXITCODE
