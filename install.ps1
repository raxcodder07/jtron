# JTRON Installer for Windows (PowerShell)
$ErrorActionPreference = "Stop"
Write-Host "=== JTRON Installer (Windows) ===" -ForegroundColor Cyan

# Find Python 3.11-3.13
$PY = $null
foreach ($cand in @("py -3.13", "py -3.12", "py -3.11", "python")) {
    try {
        $ver = Invoke-Expression "$cand -c `"import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}')`"" 2>$null
        if ($ver -match "^3\.(11|12|13)$") {
            $PY = $cand
            break
        }
    } catch {}
}

if (-not $PY) {
    Write-Error "Python 3.11-3.13 is required. Install from https://www.python.org/downloads/ and re-run."
    exit 1
}

Write-Host "Using Python: $PY" -ForegroundColor Green
Invoke-Expression "$PY -m venv .venv"
.\.venv\Scripts\python.exe -m pip install --upgrade pip -q
.\.venv\Scripts\pip.exe install -e . -q

$opt = Read-Host "Install optional voice (edge-tts, numpy) and browser (playwright)? [Y/n]"
if ($opt -eq "" -or $opt -match "^[Yy]") {
    .\.venv\Scripts\pip.exe install -e ".[voice,browser]" -q
    .\.venv\Scripts\playwright.exe install chromium
}

# Prompt securely for NVIDIA_API_KEY (masked input; never logged or committed!)
$sec = Read-Host "Enter your NVIDIA_API_KEY (hidden; Enter to skip for offline Ollama)" -AsSecureString
$bstr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($sec)
try {
    $plainKey = [Runtime.InteropServices.Marshal]::PtrToStringAuto($bstr)
    if (-not [string]::IsNullOrWhiteSpace($plainKey)) {
        $cfgDir = Join-Path $env:USERPROFILE ".jtron"
        New-Item -ItemType Directory -Force -Path $cfgDir | Out-Null
        $envFile = Join-Path $cfgDir ".env"
        Set-Content -Path $envFile -Value "NVIDIA_API_KEY=$plainKey" -Encoding UTF8
        Write-Host "Saved NVIDIA_API_KEY securely to $envFile" -ForegroundColor Green
    } else {
        Write-Host "Skipped API key. Run 'jtron setup' anytime later." -ForegroundColor Yellow
    }
} finally {
    if ($bstr -ne [IntPtr]::Zero) { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr) }
}

Write-Host ""
.\.venv\Scripts\jtron.exe doctor
Write-Host ""
Write-Host "Done! Launch with: .\.venv\Scripts\jtron.exe  (or add .venv\Scripts to PATH)" -ForegroundColor Cyan
