# Bananas setup for Windows. Run it by double-clicking setup.bat (or: powershell -ExecutionPolicy Bypass -File setup.ps1).
# Safe to run again: it skips anything that is already done.
#
#   -Brain <file.zip>   unpack your private brain folder (agent persona + company brief) into brain\
#   -SkipModels         don't download the speech, voice and redaction models now

param(
    [string]$Brain = "",
    [switch]$SkipModels
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Root

function Step($n, $text) { Write-Host ""; Write-Host "[$n/9] $text" -ForegroundColor Cyan }
function Ok($text) { Write-Host "      $text" -ForegroundColor Green }
function Warn($text) { Write-Host "      $text" -ForegroundColor Yellow }
function Fail($text) { Write-Host ""; Write-Host "Setup stopped: $text" -ForegroundColor Red; Read-Host "Press Enter to close"; exit 1 }
function Have($cmd) { return [bool](Get-Command $cmd -ErrorAction SilentlyContinue) }
function Refresh-Path {
    $env:Path = [Environment]::GetEnvironmentVariable("Path", "Machine") + ";" + [Environment]::GetEnvironmentVariable("Path", "User")
}
function Winget-Install($id, $name) {
    if (-not (Have "winget")) { Fail "$name is missing and winget isn't available. Install $name yourself, then run setup again." }
    Write-Host "      Installing $name with winget (a Windows prompt may ask for permission)..."
    winget install --id $id -e --silent --accept-package-agreements --accept-source-agreements | Out-Host
    Refresh-Path
}

Write-Host "Bananas setup" -ForegroundColor Yellow
Write-Host "Everything installs inside this folder, except Python, Node.js and Claude Code if they're missing."

# ---------------------------------------------------------------- 1. Python 3.12
Step 1 "Python 3.12"
$py = $null
if (Have "py") { try { & py -3.12 -c "import sys" 2>$null; if ($LASTEXITCODE -eq 0) { $py = @("py", "-3.12") } } catch {} }
if (-not $py) {
    Winget-Install "Python.Python.3.12" "Python 3.12"
    if (Have "py") { $py = @("py", "-3.12") } else { Fail "Python 3.12 was installed but isn't on PATH yet. Close this window and run setup again." }
}
Ok ("Using " + (& $py[0] $py[1] --version))

# ---------------------------------------------------------------- 2. Node.js 20+
Step 2 "Node.js (for the Discord voice connection)"
$nodeOk = $false
if (Have "node") { $major = [int]((node --version).TrimStart("v").Split(".")[0]); $nodeOk = $major -ge 20 }
if (-not $nodeOk) { Winget-Install "OpenJS.NodeJS.LTS" "Node.js LTS" }
if (-not (Have "node")) { Fail "Node.js was installed but isn't on PATH yet. Close this window and run setup again." }
Ok ("Using Node " + (node --version))

# ---------------------------------------------------------------- 3. Claude Code
Step 3 "Claude Code (uses your own Claude login, no API key)"
if (-not (Have "claude")) {
    Write-Host "      Installing Claude Code..."
    npm install -g @anthropic-ai/claude-code | Out-Host
    Refresh-Path
}
if (-not (Have "claude")) { Fail "Claude Code didn't install. See https://docs.claude.com/en/docs/claude-code/setup and run setup again." }
Ok ("Claude Code " + (claude --version))
$login = Read-Host "      Have you already logged in to Claude Code on this PC? (y/n)"
if ($login -notmatch "^[yY]") {
    Write-Host "      Claude Code will open now. Log in with your Claude account (Pro plan is fine)," -ForegroundColor Yellow
    Write-Host "      then type /exit to come back here." -ForegroundColor Yellow
    claude
}

# ---------------------------------------------------------------- 4. Python packages
Step 4 "Python packages (speech-to-text, redaction, voice, MCP server)"
if (-not (Test-Path ".venv\Scripts\python.exe")) { & $py[0] $py[1] -m venv .venv }
$vpy = Join-Path $Root ".venv\Scripts\python.exe"
& $vpy -m pip install --upgrade pip --quiet
& $vpy -m pip install -r requirements.txt
if ($LASTEXITCODE -ne 0) { Fail "Installing Python packages failed (see the error above)." }
Ok "Installed"

# ---------------------------------------------------------------- 5. GPU support
Step 5 "NVIDIA GPU support for Whisper"
if (Have "nvidia-smi") {
    $gpu = (nvidia-smi --query-gpu=name --format=csv,noheader | Select-Object -First 1)
    & $vpy -m pip install -r requirements-gpu.txt
    if ($LASTEXITCODE -ne 0) { Warn "GPU libraries failed to install. Bananas will use the CPU (slower)." }
    else { Ok "GPU: $gpu (CUDA libraries installed inside .venv, no CUDA toolkit needed)" }
} else {
    Warn "No NVIDIA GPU driver found. Bananas will transcribe on the CPU with a smaller model."
}

# ---------------------------------------------------------------- 6. Discord bridge
Step 6 "Discord voice bridge (Node packages)"
Push-Location bridge
npm ci --no-audit --no-fund | Out-Host
$code = $LASTEXITCODE
Pop-Location
if ($code -ne 0) { Fail "npm install in the bridge folder failed (see the error above)." }
Ok "Installed"

# ---------------------------------------------------------------- 7. Settings, token and private brain
Step 7 "Settings and your Discord bot token"
if (-not (Test-Path "config.toml")) { Copy-Item "config.example.toml" "config.toml"; Ok "Created config.toml (edit it any time)" }
else { Ok "config.toml already exists, kept as is" }

$hasToken = (Test-Path ".env") -and ((Get-Content ".env" -Raw) -match "DISCORD_TOKEN=\S+")
if (-not $hasToken) {
    Write-Host ""
    Write-Host "      Bananas needs a Discord bot token. If you don't have one yet:" -ForegroundColor Yellow
    Write-Host "        1. Open https://discord.com/developers/applications and click New Application."
    Write-Host "        2. Bot tab: click Reset Token and copy it. (No special intents are needed.)"
    Write-Host "        3. OAuth2 -> URL Generator: tick 'bot' and 'applications.commands', then the permissions"
    Write-Host "           View Channels, Send Messages, Connect, Speak, Use Voice Activity. Open the URL to add"
    Write-Host "           the bot to your server. (Full steps with pictures are in the README.)"
    $secure = Read-Host "      Paste the bot token here (it stays in .env on this PC)" -AsSecureString
    $token = [Runtime.InteropServices.Marshal]::PtrToStringAuto([Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure))
    if (-not $token) { Warn "No token entered. Put it in .env later: DISCORD_TOKEN=your-token" ; $token = "" }
    Set-Content -Path ".env" -Value "# Discord bot token. Private: never commit this file.`r`nDISCORD_TOKEN=$token" -Encoding ASCII
    if ($token) { Ok "Saved to .env" }
} else { Ok "Discord token already in .env" }

if ($Brain) {
    if (-not (Test-Path $Brain)) { Fail "Brain file $Brain not found." }
    Expand-Archive -Path $Brain -DestinationPath "brain-import" -Force
    $inner = Get-ChildItem "brain-import" -Recurse -Filter "CLAUDE.md" | Select-Object -First 1
    if (-not $inner) { Fail "$Brain has no CLAUDE.md inside." }
    if (Test-Path "brain") { Rename-Item "brain" ("brain-backup-" + (Get-Date -Format "yyyyMMdd-HHmmss")) }
    Move-Item $inner.Directory.FullName "brain"
    Remove-Item "brain-import" -Recurse -Force -ErrorAction SilentlyContinue
    Ok "Your private brain is in brain\ (git-ignored, stays on this PC)"
} elseif (-not (Test-Path "brain\CLAUDE.md")) {
    Copy-Item "brain-template" "brain" -Recurse
    Ok "Created brain\ from brain-template. Describe your company in brain\agent\identity.md and brain\context\company-brief.md"
} else { Ok "brain\ already exists, kept as is" }

# ---------------------------------------------------------------- 8. Models
Step 8 "Models: Whisper (speech), Piper voice, spaCy (redaction)"
Write-Host "      The local database (SQLite, data\bananas.db) is created on first start. No Docker needed."
Write-Host "      The Claude Code MCP connection is set up automatically each time Bananas starts."
if ($SkipModels) { Warn "Skipped. They download on first start instead." }
else {
    Write-Host "      Downloading about 2 GB the first time. This can take a while..."
    & $vpy -m bananas download
    if ($LASTEXITCODE -ne 0) { Warn "Some models didn't download. Run setup again, or they'll download on first start." }
}

# ---------------------------------------------------------------- 9. Check
Step 9 "Checking everything"
& $vpy -m bananas doctor

Write-Host ""
Write-Host "Setup finished. Double-click start.bat to run Bananas, then type /bananas join in Discord." -ForegroundColor Green
Read-Host "Press Enter to close"
