<#
.SYNOPSIS
    One-click installer for hachimic-voice-mcp on Windows (Antigravity, OpenAI Codex App/IDE/CLI, DeepSeek DSH).
.DESCRIPTION
    Installs the zero-dependency hachimic-voice Stdio MCP runtime and configures one or more
    AI agent clients via -Targets (antigravity, codex, dsh, or all).
    Detects a real Python 3 interpreter (preferring HachiMic's bundled CLI Python to avoid
    the Windows Store stub) and optionally creates HachiMic background/autostart helpers.
.EXAMPLE
    .\scripts\install.ps1
    .\scripts\install.ps1 -Targets all
    .\scripts\install.ps1 -Targets all -HachiMicDir "D:\HachiMic" -VoiceHome "D:\HachiMicData" -EnableAutostart
    .\scripts\install.ps1 -Targets codex,dsh -Backend openai -OpenAiModel "gpt-4o-mini-tts" -OpenAiVoice "coral"
#>
param(
    [string]$Targets = "antigravity",
    [string]$HachiMicDir = "",
    [string]$VoiceHome = "",
    [string]$PythonExe = "",
    [int]$Port = 8794,
    [ValidateSet("", "auto", "hachimic", "openai", "system")]
    [string]$Backend = "",
    [string]$DefaultStyle = "explain",
    [string]$OpenAiBaseUrl = "",
    [string]$OpenAiModel = "",
    [string]$OpenAiVoice = "",
    [string]$PluginDir = "",
    [string]$RuntimeDir = "",
    [string]$CodexHome = "",
    [string]$DshHome = "",
    [string]$DshProfiles = "",
    [switch]$SystemFallback,
    [switch]$EnableAutostart,
    [switch]$NoAgentsMd,
    [switch]$NoDshSkill
)

$ErrorActionPreference = "Stop"

# Parse target clients
$TargetList = @()
foreach ($raw in ($Targets -split ",")) {
    $t = $raw.Trim().ToLowerInvariant()
    if (-not $t) { continue }
    if ($t -eq "all") {
        foreach ($x in @("antigravity", "codex", "dsh")) {
            if ($TargetList -notcontains $x) { $TargetList += $x }
        }
    } elseif ($t -in @("antigravity", "codex", "dsh")) {
        if ($TargetList -notcontains $t) { $TargetList += $t }
    } else {
        Write-Error "Unsupported target '$t'. Use antigravity, codex, dsh, or all."
        exit 1
    }
}
if ($TargetList.Count -eq 0) {
    $TargetList = @("antigravity")
}
$UseAntigravity = $TargetList -contains "antigravity"
$UseCodex = $TargetList -contains "codex"
$UseDsh = $TargetList -contains "dsh"

$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
if ($PluginDir) {
    $InstallDir = $PluginDir
} elseif ($RuntimeDir) {
    $InstallDir = $RuntimeDir
} elseif ($UseAntigravity) {
    $InstallDir = Join-Path $env:USERPROFILE ".gemini\config\plugins\hachimic-voice"
} else {
    $InstallDir = Join-Path $env:USERPROFILE ".hachimic-voice"
}

$HasHachiMic = [bool]($HachiMicDir -and (Test-Path -LiteralPath (Join-Path $HachiMicDir "voice.cmd")))
if (-not $Backend) {
    if ($HasHachiMic) {
        $Backend = "hachimic"
    } elseif ($OpenAiBaseUrl -or $env:TTS_OPENAI_API_KEY -or $env:OPENAI_API_KEY) {
        $Backend = "auto"
    } else {
        $Backend = "auto"
        $SystemFallback = $true
    }
}
if (-not $VoiceHome) {
    if ($env:VOICE_HOME) {
        $VoiceHome = $env:VOICE_HOME
    } elseif ($HasHachiMic) {
        $VoiceHome = Join-Path $env:LOCALAPPDATA "HachiMic"
    }
}

# Resolve a real Python 3 executable (avoiding WindowsApps Store stub)
if (-not $PythonExe -and $VoiceHome) {
    $candidates = @(
        (Join-Path $VoiceHome "tools\cli\Scripts\python.exe"),
        (Join-Path $VoiceHome "runtimes\cu128\Scripts\python.exe"),
        (Join-Path $VoiceHome "runtimes\cpu\Scripts\python.exe")
    )
    foreach ($cand in $candidates) {
        if ($cand -and (Test-Path -LiteralPath $cand)) {
            $PythonExe = (Resolve-Path $cand).Path
            break
        }
    }
}
if (-not $PythonExe) {
    $pyCmd = Get-Command python -ErrorAction SilentlyContinue
    if ($pyCmd -and $pyCmd.Source -notlike "*\WindowsApps\*") {
        $PythonExe = $pyCmd.Source
    }
}
if (-not $PythonExe) {
    $pyLauncher = Get-Command py -ErrorAction SilentlyContinue
    if ($pyLauncher) {
        $resolved = & $pyLauncher.Source -3 -c "import sys; print(sys.executable)" 2>$null
        if ($LASTEXITCODE -eq 0 -and $resolved -and (Test-Path -LiteralPath $resolved.Trim())) {
            $PythonExe = $resolved.Trim()
        }
    }
}
if (-not $PythonExe) {
    Write-Error "Could not locate a Python 3 interpreter. Pass -PythonExe <path> or -VoiceHome <HachiMicDataDir>."
    exit 1
}

Write-Host "Installing hachimic-voice-mcp (targets: $($TargetList -join ', '))"
Write-Host "Runtime dir : $InstallDir"
Write-Host "Python      : $PythonExe"
Write-Host "TTS backend : $Backend (system fallback: $(if ($SystemFallback) { 'on' } else { 'off' }))"

# Copy portable runtime files
New-Item -ItemType Directory -Force -Path $InstallDir | Out-Null
foreach ($sub in @("assets", "scripts")) {
    New-Item -ItemType Directory -Force -Path (Join-Path $InstallDir $sub) | Out-Null
}
foreach ($f in @("README.md", "LICENSE")) {
    $src = Join-Path $RepoRoot $f
    if (Test-Path -LiteralPath $src) {
        Copy-Item -LiteralPath $src -Destination (Join-Path $InstallDir $f) -Force
    }
}
Copy-Item -Path (Join-Path $RepoRoot "assets\*") -Destination (Join-Path $InstallDir "assets") -Force
foreach ($pyFile in @("audio_out.py", "hachimic_backend.py", "openai_backend.py", "system_backend.py", "tts_router.py", "stream_player.py", "hachimic_mcp.py", "import_bundled_styles.py", "configure_clients.py")) {
    Copy-Item -LiteralPath (Join-Path $RepoRoot "scripts\$pyFile") -Destination (Join-Path $InstallDir "scripts\$pyFile") -Force
}

$mcpScript = Join-Path $InstallDir "scripts\hachimic_mcp.py"
$envMap = [ordered]@{
    TTS_BACKEND            = $Backend
    TTS_SYSTEM_FALLBACK    = $(if ($SystemFallback) { "1" } else { "0" })
    VOICE_PORT             = "$Port"
    HACHIMIC_DEFAULT_STYLE = $DefaultStyle
    HACHIMIC_DEFAULT_VOICE = "kimi"
    NO_PROXY               = "127.0.0.1,localhost"
}
if ($VoiceHome) { $envMap["VOICE_HOME"] = $VoiceHome }
if ($OpenAiBaseUrl) { $envMap["TTS_OPENAI_BASE_URL"] = $OpenAiBaseUrl }
if ($OpenAiModel) { $envMap["TTS_OPENAI_MODEL"] = $OpenAiModel }
if ($OpenAiVoice) { $envMap["TTS_OPENAI_VOICE"] = $OpenAiVoice }

$utf8NoBom = New-Object System.Text.UTF8Encoding($false)

# 1. Antigravity plugin files
if ($UseAntigravity) {
    New-Item -ItemType Directory -Force -Path (Join-Path $InstallDir "rules") | Out-Null
    Copy-Item -LiteralPath (Join-Path $RepoRoot "plugin.json") -Destination (Join-Path $InstallDir "plugin.json") -Force
    Copy-Item -Path (Join-Path $RepoRoot "rules\*") -Destination (Join-Path $InstallDir "rules") -Force

    $mcpObj = [ordered]@{
        mcpServers = [ordered]@{
            "hachimic-voice" = [ordered]@{
                command = $PythonExe
                args    = @("-u", "-X", "utf8", $mcpScript)
                env     = $envMap
            }
        }
    }
    $mcpJson = $mcpObj | ConvertTo-Json -Depth 6
    [System.IO.File]::WriteAllText((Join-Path $InstallDir "mcp_config.json"), $mcpJson + "`n", $utf8NoBom)
}

# 2. OpenAI Codex (App/IDE/CLI) & DeepSeek DSH configuration
$clientTargets = @()
if ($UseCodex) { $clientTargets += "codex" }
if ($UseDsh) { $clientTargets += "dsh" }
if ($clientTargets.Count -gt 0) {
    $envJson = $envMap | ConvertTo-Json -Compress
    $envB64 = [Convert]::ToBase64String([System.Text.Encoding]::UTF8.GetBytes($envJson))
    $cfgScript = Join-Path $InstallDir "scripts\configure_clients.py"
    $cfgArgs = @(
        "-u", "-X", "utf8", $cfgScript, "install",
        "--targets", ($clientTargets -join ","),
        "--python", $PythonExe,
        "--mcp-script", $mcpScript,
        "--runtime-dir", $InstallDir,
        "--repo-root", $RepoRoot,
        "--env-b64", $envB64
    )
    if ($CodexHome) { $cfgArgs += @("--codex-home", $CodexHome) }
    if ($DshHome) { $cfgArgs += @("--dsh-home", $DshHome) }
    if ($DshProfiles) { $cfgArgs += @("--dsh-profiles", $DshProfiles) }
    if ($NoAgentsMd) { $cfgArgs += "--no-agents-md" }
    if ($NoDshSkill) { $cfgArgs += "--no-dsh-skill" }
    & $PythonExe @cfgArgs
    if ($LASTEXITCODE -ne 0) {
        Write-Error "Failed to configure clients ($($clientTargets -join ', '))."
        exit $LASTEXITCODE
    }
}

# Generate localized fallback speak.ps1
$speakPs1 = @"
param(
    [Parameter(Mandatory = `$true)]
    [string]`$TextFile,
    [string]`$Voice = "$DefaultStyle",
    [string]`$PythonExe = "$PythonExe",
    [string]`$VoiceHome = "$VoiceHome",
    [int]`$Port = $Port
)

`$ErrorActionPreference = "Stop"
if (-not (Test-Path -LiteralPath `$TextFile)) {
    Write-Output '{"skipped":"missing_text_file"}'
    exit 0
}

`$env:VOICE_HOME = `$VoiceHome
`$env:NO_PROXY = "127.0.0.1,localhost"

`$player = Join-Path `$PSScriptRoot "stream_player.py"
& `$PythonExe -u -X utf8 `$player --text-file `$TextFile --voice `$Voice --port `$Port
exit `$LASTEXITCODE
"@
[System.IO.File]::WriteAllText((Join-Path $InstallDir "scripts\speak.ps1"), $speakPs1 + "`n", $utf8NoBom)

# Generate optional Windows HachiMic service launcher scripts if -HachiMicDir is provided
if ($HasHachiMic) {
    $HachiMicDir = (Resolve-Path $HachiMicDir).Path
    $scriptsOut = Join-Path $InstallDir "scripts"

    $startCmd = @"
@echo off
set "VOICE_HOME=$VoiceHome"
set "VOICE_PORT=$Port"
set "NO_PROXY=127.0.0.1,localhost"
cd /d "$HachiMicDir"
call voice.cmd serve
"@
    $stopCmd = @"
@echo off
set "VOICE_HOME=$VoiceHome"
set "VOICE_PORT=$Port"
set "NO_PROXY=127.0.0.1,localhost"
cd /d "$HachiMicDir"
call voice.cmd stop
"@
    $autostartPs1 = @"
`$ErrorActionPreference = "SilentlyContinue"
`$hachiDir = "$HachiMicDir"
`$voiceHome = "$VoiceHome"
`$port = $Port

if (-not (Test-Path (Join-Path `$hachiDir "voice.cmd"))) { exit 0 }

`$tcp = New-Object System.Net.Sockets.TcpClient
try {
    `$iar = `$tcp.BeginConnect("127.0.0.1", `$port, `$null, `$null)
    if (`$iar.AsyncWaitHandle.WaitOne(300, `$false) -and `$tcp.Connected) {
        `$tcp.EndConnect(`$iar)
        exit 0
    }
} catch {} finally {
    `$tcp.Close()
}

`$existing = Get-CimInstance Win32_Process | Where-Object {
    `$_.ExecutablePath -like "`$voiceHome\*" -and `$_.CommandLine -like "*launcher.py*serve*"
}
if (@(`$existing).Count -gt 0) { exit 0 }

`$marker = Join-Path `$voiceHome "control"
if (Test-Path `$marker) {
    `$bak = "control.bak_" + (Get-Date -Format "yyyyMMdd_HHmmss")
    Rename-Item -Path `$marker -NewName `$bak
}

`$env:VOICE_HOME = `$voiceHome
`$env:VOICE_PORT = "`$port"
`$env:NO_PROXY = "127.0.0.1,localhost"
Set-Location `$hachiDir
& (Join-Path `$hachiDir "voice.cmd") serve
"@
    $vbsPath = Join-Path $scriptsOut "start-hachimic-hidden.vbs"
    $autostartPath = Join-Path $scriptsOut "autostart-hachimic.ps1"
    $vbsContent = "Set WshShell = CreateObject(`"WScript.Shell`")`r`nWshShell.Run `"powershell.exe -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"`"$autostartPath`"`"`", 0, False`r`n"

    $disableCmd = @"
@echo off
set "LNK=%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\HachiMicVoice.lnk"
if exist "%LNK%" (
    del /f /q "%LNK%"
    echo Removed Windows login autostart shortcut: %LNK%
) else (
    echo Autostart shortcut was not installed.
)
pause
"@

    [System.IO.File]::WriteAllText((Join-Path $scriptsOut "start-hachimic.cmd"), $startCmd, $utf8NoBom)
    [System.IO.File]::WriteAllText((Join-Path $scriptsOut "stop-hachimic.cmd"), $stopCmd, $utf8NoBom)
    [System.IO.File]::WriteAllText($autostartPath, $autostartPs1 + "`n", $utf8NoBom)
    [System.IO.File]::WriteAllText($vbsPath, $vbsContent, $utf8NoBom)
    [System.IO.File]::WriteAllText((Join-Path $scriptsOut "disable-autostart.cmd"), $disableCmd, $utf8NoBom)

    if ($EnableAutostart) {
        $startupDir = [Environment]::GetFolderPath("Startup")
        $lnkPath = Join-Path $startupDir "HachiMicVoice.lnk"
        $wsh = New-Object -ComObject WScript.Shell
        $sc = $wsh.CreateShortcut($lnkPath)
        $sc.TargetPath = "$env:SystemRoot\System32\wscript.exe"
        $sc.Arguments = "`"$vbsPath`""
        $sc.WorkingDirectory = $HachiMicDir
        $sc.Description = "Start HachiMic local voice service silently on login"
        $sc.Save()
        Write-Host "Configured silent Windows login autostart: $lnkPath"
    }
}

Write-Host ""
Write-Host "Done!"
if ($UseAntigravity) {
    Write-Host "  - Antigravity : Open Plugins -> HachiMic 本地语音播报 to toggle it anytime."
}
if ($UseCodex) {
    Write-Host "  - OpenAI Codex: Registered [mcp_servers.hachimic-voice] in config.toml and rules in AGENTS.md (shared by Desktop App, IDE & CLI)."
}
if ($UseDsh) {
    $dshBundle = Join-Path $InstallDir "dsh-bundle"
    Write-Host "  - DeepSeek DSH: Generated official bundle at $dshBundle"
    Write-Host "                  * Desktop/Web UI : Plugins -> Add plugin -> select $dshBundle"
    Write-Host "                  * CLI profile    : dsh plugin --profile web add `"$dshBundle`""
    Write-Host "                  * One-shot patch : dsh headless --patch `"$dshBundle\cordis.patch.yml`" `"...`""
}
