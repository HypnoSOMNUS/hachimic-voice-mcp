<#
.SYNOPSIS
    Cleanly removes hachimic-voice-mcp integrations (Antigravity, OpenAI Codex, DeepSeek DSH) and optional autostart shortcut.
.DESCRIPTION
    Does NOT touch your local HachiMic installation, models, or saved voices.
.EXAMPLE
    .\scripts\uninstall.ps1
    .\scripts\uninstall.ps1 -Targets all
    .\scripts\uninstall.ps1 -Targets codex,dsh
#>
param(
    [string]$Targets = "antigravity",
    [string]$PluginDir = "",
    [string]$RuntimeDir = "",
    [string]$PythonExe = "",
    [string]$CodexHome = "",
    [string]$DshHome = "",
    [string]$DshProfiles = "",
    [switch]$KeepAutostart,
    [switch]$RemoveRuntime
)

$ErrorActionPreference = "Stop"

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

$DefaultPluginDir = Join-Path $env:USERPROFILE ".gemini\config\plugins\hachimic-voice"
$DefaultStandaloneDir = Join-Path $env:USERPROFILE ".hachimic-voice"
$IsCustomDir = [bool](($PluginDir -and ($PluginDir.TrimEnd('\','/') -ne $DefaultPluginDir.TrimEnd('\','/'))) -or ($RuntimeDir -and ($RuntimeDir.TrimEnd('\','/') -ne $DefaultStandaloneDir.TrimEnd('\','/'))))

if ($PluginDir) {
    $InstallDir = $PluginDir
} elseif ($RuntimeDir) {
    $InstallDir = $RuntimeDir
} elseif ($UseAntigravity) {
    $InstallDir = $DefaultPluginDir
} else {
    $InstallDir = $DefaultStandaloneDir
}

# Remove Codex / DSH client entries before deleting runtime dir
$clientTargets = @()
if ($UseCodex) { $clientTargets += "codex" }
if ($UseDsh) { $clientTargets += "dsh" }
if ($clientTargets.Count -gt 0) {
    $cfgScript = Join-Path $PSScriptRoot "configure_clients.py"
    if (-not (Test-Path -LiteralPath $cfgScript)) {
        $cfgScript = Join-Path $InstallDir "scripts\configure_clients.py"
    }
    if (-not $PythonExe) {
        $pyCmd = Get-Command python -ErrorAction SilentlyContinue
        if ($pyCmd -and $pyCmd.Source -notlike "*\WindowsApps\*") { $PythonExe = $pyCmd.Source }
    }
    if (-not $PythonExe) {
        $pyLauncher = Get-Command py -ErrorAction SilentlyContinue
        if ($pyLauncher) {
            $resolved = & $pyLauncher.Source -3 -c "import sys; print(sys.executable)" 2>$null
            if ($LASTEXITCODE -eq 0 -and $resolved) { $PythonExe = $resolved.Trim() }
        }
    }
    if ($PythonExe -and (Test-Path -LiteralPath $cfgScript)) {
        $cfgArgs = @(
            "-u", "-X", "utf8", $cfgScript, "uninstall",
            "--targets", ($clientTargets -join ","),
            "--runtime-dir", $InstallDir
        )
        if ($CodexHome) { $cfgArgs += @("--codex-home", $CodexHome) }
        if ($DshHome) { $cfgArgs += @("--dsh-home", $DshHome) }
        if ($DshProfiles) { $cfgArgs += @("--dsh-profiles", $DshProfiles) }
        & $PythonExe @cfgArgs
    } else {
        Write-Warning "Python 3 not found; skipped automated Codex/DSH config cleanup."
    }
}

if (-not $KeepAutostart -and -not $IsCustomDir -and ($UseAntigravity -or ($Targets.Trim().ToLowerInvariant() -eq "all"))) {
    $startupDir = [Environment]::GetFolderPath("Startup")
    $lnkPath = Join-Path $startupDir "HachiMicVoice.lnk"
    if (Test-Path -LiteralPath $lnkPath) {
        Remove-Item -LiteralPath $lnkPath -Force
        Write-Host "Removed Windows login autostart shortcut: $lnkPath"
    }
}

$ShouldRemoveInstallDir = $UseAntigravity -or ($UseCodex -and $UseDsh) -or $RemoveRuntime
if ($ShouldRemoveInstallDir) {
    if (Test-Path -LiteralPath $InstallDir) {
        Remove-Item -LiteralPath $InstallDir -Recurse -Force
        Write-Host "Removed runtime directory: $InstallDir"
    } else {
        Write-Host "Runtime directory not found (already removed): $InstallDir"
    }
} else {
    Write-Host "Kept shared runtime directory ($InstallDir) intact for other clients. Pass -RemoveRuntime to delete it."
}

Write-Host "Done. Your local HachiMic models and voice library were left untouched."
