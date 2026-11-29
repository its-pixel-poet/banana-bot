# Bananas setup for Windows. Run it by double-clicking setup.bat (or: powershell -ExecutionPolicy Bypass -File setup.ps1).
# Safe to run again: it skips anything that is already done.
#
#   -Brain <file.zip>   unpack your private brain folder (agent persona + company brief) into brain\
#   -SkipModels         don't download the speech, voice, redaction and embedding models now

param(
    [string]$Brain = "",
    [switch]$SkipModels
)

$ErrorActionPreference = "Stop"
# Windows PowerShell 5.1 may default to old TLS versions that Discord refuses.
[Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Root

function Step($n, $text) { Write-Host ""; Write-Host "[$n/10] $text" -ForegroundColor Cyan }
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
Write-Host "Everything installs inside this folder. Python, Node.js and Claude Code are only installed if missing."
Write-Host "Safe to run again: anything already set up is skipped."

# ---------------------------------------------------------------- helpers for re-runs
# Each install step writes a small stamp with the hash of the files it installed from,
# so running setup again skips steps whose inputs haven't changed.
function Inputs-Hash($files) {
    $text = ($files | ForEach-Object { (Get-FileHash $_ -Algorithm SHA256).Hash }) -join ""
    return $text
}
function Is-Current($stamp, $files) {
    return (Test-Path $stamp) -and ((Get-Content $stamp -Raw).Trim() -eq (Inputs-Hash $files))
}
function Mark-Current($stamp, $files) { Set-Content -Path $stamp -Value (Inputs-Hash $files) -Encoding ASCII }
function Python-Version($exe, $arg) {
    try {
        $v = if ($arg) { & $exe $arg -c "import sys; print('%d.%d' % sys.version_info[:2])" 2>$null }
             else { & $exe -c "import sys; print('%d.%d' % sys.version_info[:2])" 2>$null }
        if ($LASTEXITCODE -eq 0) { return "$v".Trim() }
    } catch {}
    return ""
}

# ---------------------------------------------------------------- 1. Python 3.12 or 3.13
Step 1 "Python"
$py = $null
$supported = @("3.12", "3.13")
if (Test-Path ".venv\Scripts\python.exe") {
    Ok ("Already set up: .venv uses Python " + (Python-Version ".venv\Scripts\python.exe" $null))
} else {
    foreach ($ver in $supported) {
        if (-not $py -and (Have "py") -and (Python-Version "py" "-$ver") -eq $ver) { $py = @("py", "-$ver") }
    }
    if (-not $py -and (Have "python") -and ($supported -contains (Python-Version "python" $null))) { $py = @("python") }
    if (-not $py) {
        Winget-Install "Python.Python.3.12" "Python 3.12"
        if ((Have "py") -and (Python-Version "py" "-3.12") -eq "3.12") { $py = @("py", "-3.12") }
        else { Fail "Python 3.12 was installed but isn't on PATH yet. Close this window and run setup again." }
    } else {
        Ok "Found Python $(if ($py.Count -gt 1) { Python-Version $py[0] $py[1] } else { Python-Version $py[0] $null }), not installing it again"
    }
}

# ---------------------------------------------------------------- 2. Node.js 20+
Step 2 "Node.js (for the Discord voice connection)"
$nodeOk = $false
if (Have "node") { $major = [int]((node --version).TrimStart("v").Split(".")[0]); $nodeOk = $major -ge 20 }
if ($nodeOk) { Ok ("Found Node " + (node --version) + ", not installing it again") }
else {
    Winget-Install "OpenJS.NodeJS.LTS" "Node.js LTS"
    if (-not (Have "node")) { Fail "Node.js was installed but isn't on PATH yet. Close this window and run setup again." }
    Ok ("Installed Node " + (node --version))
}

# ---------------------------------------------------------------- 3. Claude Code and its login
Step 3 "Claude Code (uses your own Claude login, no API key)"
# The native installer (and the Claude desktop app) put claude.exe in ~\.local\bin, which is often not on PATH.
$localBin = Join-Path $env:USERPROFILE ".local\bin"
if (-not (Have "claude") -and (Test-Path (Join-Path $localBin "claude.exe"))) { $env:Path = "$localBin;$env:Path" }
if (Have "claude") { Ok ("Found Claude Code " + (claude --version) + ", not installing it again") }
else {
    Write-Host "      Installing Claude Code..."
    npm install -g @anthropic-ai/claude-code | Out-Host
    Refresh-Path
    if (-not (Have "claude")) { Fail "Claude Code didn't install. See https://docs.claude.com/en/docs/claude-code/setup and run setup again." }
    Ok ("Installed Claude Code " + (claude --version))
}
$loggedIn = $null
try {
    $status = (claude auth status --json 2>$null | Out-String | ConvertFrom-Json)
    $loggedIn = [bool]$status.loggedIn
} catch { $loggedIn = $null }   # older Claude Code without "auth status"
if ($loggedIn -eq $true) { Ok "Already logged in to Claude Code" }
else {
    if ($loggedIn -eq $null) {
        $answer = Read-Host "      Have you already logged in to Claude Code on this PC? (y/n)"
        $needLogin = $answer -notmatch "^[yY]"
    } else { $needLogin = $true }
    if ($needLogin) {
        Write-Host "      Log in with your Claude account (Pro plan is fine). A browser window will open." -ForegroundColor Yellow
        claude auth login
        if ($LASTEXITCODE -ne 0) {
            Write-Host "      If that didn't work: Claude Code will open. Log in, then type /exit to come back." -ForegroundColor Yellow
            claude
        }
    }
}

# ---------------------------------------------------------------- 4. Python packages
Step 4 "Python packages (speech-to-text, redaction, voice, MCP server)"
if (-not (Test-Path ".venv\Scripts\python.exe")) { & $py[0] $py[1..9] -m venv .venv }
$vpy = Join-Path $Root ".venv\Scripts\python.exe"
if (Is-Current ".venv\.bananas-requirements" @("requirements.txt")) { Ok "Already installed, nothing changed" }
else {
    & $vpy -m pip install --upgrade pip --quiet
    & $vpy -m pip install -r requirements.txt
    if ($LASTEXITCODE -ne 0) { Fail "Installing Python packages failed (see the error above)." }
    Mark-Current ".venv\.bananas-requirements" @("requirements.txt")
    Ok "Installed"
}

# ---------------------------------------------------------------- 5. GPU support
Step 5 "NVIDIA GPU support for Whisper"
if (Have "nvidia-smi") {
    $gpu = (nvidia-smi --query-gpu=name --format=csv,noheader | Select-Object -First 1)
    if (Is-Current ".venv\.bananas-gpu" @("requirements-gpu.txt")) { Ok "GPU: $gpu (CUDA libraries already installed)" }
    else {
        & $vpy -m pip install -r requirements-gpu.txt
        if ($LASTEXITCODE -ne 0) { Warn "GPU libraries failed to install. Bananas will use the CPU (slower)." }
        else { Mark-Current ".venv\.bananas-gpu" @("requirements-gpu.txt"); Ok "GPU: $gpu (CUDA libraries installed inside .venv, no CUDA toolkit needed)" }
    }
} else {
    Warn "No NVIDIA GPU driver found. Bananas will transcribe on the CPU with a smaller model."
}

# ---------------------------------------------------------------- 6. Discord bridge
Step 6 "Discord voice bridge (Node packages)"
if ((Test-Path "bridge\node_modules") -and (Is-Current "bridge\node_modules\.bananas-lock" @("bridge\package-lock.json"))) {
    Ok "Already installed, nothing changed"
} else {
    Push-Location bridge
    npm ci --no-audit --no-fund | Out-Host
    $code = $LASTEXITCODE
    Pop-Location
    if ($code -ne 0) { Fail "npm install in the bridge folder failed (see the error above)." }
    Mark-Current "bridge\node_modules\.bananas-lock" @("bridge\package-lock.json")
    Ok "Installed"
}

# ---------------------------------------------------------------- 7. Settings, token and private brain
Step 7 "Settings and your Discord bot token"
if (-not (Test-Path "config.toml")) { Copy-Item "config.example.toml" "config.toml"; Ok "Created config.toml (edit it any time)" }
else { Ok "config.toml already exists, kept as is" }

# Discord has no API for creating a bot, so setup opens the right page, checks the token you paste
# against Discord, and then builds the invite link for you.
# Permissions: View Channels, Send Messages, Read Message History, Connect, Speak, Use Voice Activity.
$BotPermissions = 1024 + 2048 + 65536 + 1048576 + 2097152 + 33554432
function Check-Token($t) {
    try {
        # Discord refuses some endpoints (403) for PowerShell's default User-Agent, so send the one it asks bots to use.
        $ua = "DiscordBot (https://github.com/its-pixel-poet/banana-bot, 1.0)"
        $app = Invoke-RestMethod -Uri "https://discord.com/api/v10/oauth2/applications/@me" -Headers @{ Authorization = "Bot $t" } -UserAgent $ua -TimeoutSec 20
        $guilds = Invoke-RestMethod -Uri "https://discord.com/api/v10/users/@me/guilds" -Headers @{ Authorization = "Bot $t" } -UserAgent $ua -TimeoutSec 20
        $ids = @($guilds | ForEach-Object { $_.id } | Where-Object { $_ })
        return @{ ok = $true; id = $app.id; name = $app.name; guilds = $ids.Count; ids = $ids }
    } catch {
        $code = $null
        try { $code = [int]$_.Exception.Response.StatusCode } catch {}
        if ($code -eq 401) { return @{ ok = $false; reason = "Discord says this token is not valid." } }
        return @{ ok = $null; reason = "Couldn't reach Discord to check the token ($($_.Exception.Message))." }
    }
}
function Invite-Bot($appId) {
    $url = "https://discord.com/oauth2/authorize?client_id=$appId&scope=bot%20applications.commands&permissions=$BotPermissions"
    Write-Host "      Opening the invite page. Pick your server and click Authorize." -ForegroundColor Yellow
    Write-Host "      (If it doesn't open: $url)"
    Start-Process $url
    Read-Host "      Press Enter once the bot is in your server" | Out-Null
}

function Write-Env($t, $servers) {
    # .env holds secrets and stays on this PC (git-ignored). Only the current user can read it.
    $text = "# Private: never commit or share this file.`r`nDISCORD_TOKEN=$t`r`n"
    $text += "# Discord server IDs allowed to use Bananas (comma-separated). Filled in by setup.`r`nBANANAS_SERVERS=$servers`r`n"
    Set-Content -Path ".env" -Value $text -Encoding ASCII -NoNewline
    try {
        $acl = Get-Acl ".env"
        $acl.SetAccessRuleProtection($true, $false)
        $me = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
        $acl.AddAccessRule((New-Object System.Security.AccessControl.FileSystemAccessRule($me, "FullControl", "Allow")))
        Set-Acl ".env" $acl
    } catch { Warn "Couldn't restrict .env to your user ($($_.Exception.Message)). It still works." }
}

$token = ""
if ((Test-Path ".env") -and ((Get-Content ".env" -Raw) -match "DISCORD_TOKEN=(\S+)")) { $token = $Matches[1] }
$check = $null
if ($token) {
    $check = Check-Token $token
    if ($check.ok -eq $false) { Warn "The token in .env doesn't work any more. Let's get a new one."; $token = "" }
    elseif ($check.ok) { Ok "Discord token in .env works (bot: $($check.name))" }
    else { Ok "Discord token already in .env. $($check.reason)" }
}
if (-not $token) {
    Write-Host ""
    Write-Host "      Bananas needs its own Discord bot. Discord doesn't let apps create bots automatically," -ForegroundColor Yellow
    Write-Host "      so this takes about 2 minutes by hand. Opening the Discord Developer Portal now..." -ForegroundColor Yellow
    Start-Process "https://discord.com/developers/applications"
    Write-Host "        1. Click 'New Application', name it Bananas, accept the terms and click Create."
    Write-Host "        2. Open the 'Bot' tab on the left and click 'Reset Token', then 'Copy'."
    Write-Host "           (No special intents need to be turned on.)"
    Write-Host "        3. Come back here and paste it. Setup will check it and add the bot to your server."
    while (-not $token) {
        $secure = Read-Host "      Paste the bot token (it stays in .env on this PC; press Enter to skip)" -AsSecureString
        $entered = [Runtime.InteropServices.Marshal]::PtrToStringAuto([Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure)).Trim()
        if (-not $entered) { Warn "Skipped. Run setup again, or put DISCORD_TOKEN=your-token in .env later."; break }
        $check = Check-Token $entered
        if ($check.ok -eq $false) { Warn "$($check.reason) Copy it again from the Bot tab (Reset Token) and paste it."; continue }
        if ($check.ok -eq $null) { Warn "$($check.reason) Saving it anyway." }
        $token = $entered
    }
    if ($token) {
        Write-Env $token ""
        if ($check.ok) { Ok "Token works (bot: $($check.name)). Saved to .env" } else { Ok "Saved to .env" }
    }
}
if ($token -and $check -and $check.ok) {
    $invited = $false
    if ($check.guilds -eq 0) { Invite-Bot $check.id; $invited = $true }
    else {
        Ok "The bot is already in $($check.guilds) server(s)"
        $more = Read-Host "      Add it to another server too? (y/N)"
        if ($more -match "^[yY]") { Invite-Bot $check.id; $invited = $true }
    }
    if ($invited) { $check = Check-Token $token }
    # Lock Bananas to the servers it is in now, so nobody can use it from a server you didn't choose.
    $current = ""
    if ((Get-Content ".env" -Raw) -match "BANANAS_SERVERS=([0-9,]+)") { $current = $Matches[1] }
    $ids = @($current.Split(",") | Where-Object { $_ }) + @($check.ids) | Select-Object -Unique
    $servers = ($ids | Where-Object { $_ }) -join ","
    if ($servers -ne $current -or -not ((Get-Content ".env" -Raw) -match "BANANAS_SERVERS=")) { Write-Env $token $servers }
    if ($servers) { Ok "Bananas will only answer in these server IDs: $servers (BANANAS_SERVERS in .env)" }
    Write-Host "      Tip: in the Developer Portal's Bot tab, switch 'Public Bot' off so only you can add it to servers."
} elseif ($token -and -not ((Get-Content ".env" -Raw) -match "BANANAS_SERVERS=")) { Write-Env $token "" }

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
    Write-Host "      Models already downloaded are skipped. The first time this is about 2 GB."
    & $vpy -m bananas download
    if ($LASTEXITCODE -ne 0) { Warn "Some models didn't download. Run setup again, or they'll download on first start." }
}

# ---------------------------------------------------------------- 9. Ollama
Step 9 "Ollama: local embedding model for knowledge search (stays on this PC)"
if (-not (Have "ollama") -and (Have "winget")) { Winget-Install "Ollama.Ollama" "Ollama" }
if (Have "ollama") {
    $embedModel = "qwen3-embedding:0.6b"
    if (Test-Path "config.toml") {
        $m = Select-String -Path "config.toml" -Pattern '^\s*embed_model\s*=\s*"([^"]+)"' | Select-Object -First 1
        if ($m) { $embedModel = $m.Matches[0].Groups[1].Value }
    }
    if ($SkipModels) { Warn "Skipped. Later, run: ollama pull $embedModel" }
    else {
        Write-Host "      Downloading $embedModel (about 600 MB, skipped if you already have it)."
        & ollama pull $embedModel
        if ($LASTEXITCODE -ne 0) {
            # Just installed: the Ollama server may not be running yet.
            Start-Process "ollama" -ArgumentList "serve" -WindowStyle Hidden -ErrorAction SilentlyContinue
            Start-Sleep -Seconds 5
            & ollama pull $embedModel
        }
        if ($LASTEXITCODE -ne 0) { Warn "Couldn't download it. Start the Ollama app, then run: ollama pull $embedModel" }
        else { Ok "$embedModel ready" }
    }
} else {
    Warn "Ollama isn't installed. Bananas still works, with keyword search only. Get it from ollama.com"
}

# ---------------------------------------------------------------- 10. Check
Step 10 "Checking everything"
& $vpy -m bananas doctor

Write-Host ""
Write-Host "Setup finished. Double-click start.bat to run Bananas, then type /bananas join in Discord." -ForegroundColor Green
Read-Host "Press Enter to close"
