#!/usr/bin/env pwsh
<#
.SYNOPSIS
    Build and publish WarpKMWin (.NET 8 WPF single-file) into windows/WarpKMWin/publish.
    Supports live hot-redeploy via publish_stage when -RestartTray is passed.
#>
param(
    [switch]$RestartTray
)

$ErrorActionPreference = 'Stop'
$projectDir = Join-Path $PSScriptRoot 'WarpKMWin'
$publishDir = Join-Path $projectDir 'publish'
$stageDir   = Join-Path $projectDir 'publish_stage'

$isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
    [Security.Principal.WindowsBuiltInRole]::Administrator
)

function Get-WarpTaskExeDir {
    try {
        $task = Get-ScheduledTask -TaskName 'WarpKM-Peer' -ErrorAction SilentlyContinue
        if ($null -eq $task) { return $null }
        $exe = $task.Actions | ForEach-Object { $_.Execute } | Where-Object { $_ } | Select-Object -First 1
        if (-not $exe) { return $null }
        $exe = $exe.Trim('"')
        if ([System.IO.Path]::GetFileName($exe) -ieq 'WarpKMWin.exe') {
            return [System.IO.Path]::GetDirectoryName($exe)
        }
    } catch { }
    return $null
}

$taskExeDir = Get-WarpTaskExeDir
$hasExternalInstallDir = $taskExeDir -and (Test-Path $taskExeDir) -and (
    ([System.IO.Path]::GetFullPath($taskExeDir).TrimEnd('\')) -ine ([System.IO.Path]::GetFullPath($publishDir).TrimEnd('\'))
)

Write-Host "==> Publishing WarpKMWin to $stageDir ..."
& dotnet publish (Join-Path $projectDir 'WarpKMWin.csproj') `
    -c Release -r win-x64 --self-contained false `
    -p:PublishSingleFile=true -p:IncludeNativeLibrariesForSelfExtract=true `
    -o $stageDir
if ($LASTEXITCODE -ne 0) { throw "dotnet publish failed with exit code $LASTEXITCODE" }

$stoppedExisting = $false
if ($RestartTray) {
    $running = @(Get-Process WarpKMWin -ErrorAction SilentlyContinue)
    if ($running.Count -gt 0) {
        if ($isAdmin) {
            Write-Host "==> Stopping \WarpKM-Peer ..."
            schtasks /End /TN "\WarpKM-Peer" 2>$null | Out-Null
            Get-Process WarpKMWin -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
            for ($i = 0; $i -lt 25; $i++) {
                if (-not (Get-Process WarpKMWin -ErrorAction SilentlyContinue)) { break }
                Start-Sleep -Milliseconds 200
            }
            $stoppedExisting = $true
        } elseif ($hasExternalInstallDir) {
            Write-Warning "WarpKMWin is running from $taskExeDir and build.ps1 is not elevated; skipping stop/restart."
        } else {
            Get-Process WarpKMWin -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
            for ($i = 0; $i -lt 15; $i++) {
                if (-not (Get-Process WarpKMWin -ErrorAction SilentlyContinue)) { break }
                Start-Sleep -Milliseconds 200
            }
            if (-not (Get-Process WarpKMWin -ErrorAction SilentlyContinue)) {
                $stoppedExisting = $true
            } else {
                Write-Warning "WarpKMWin is running elevated and build.ps1 is not elevated; skipping task restart so the live instance is not disrupted."
            }
        }
    }
}

New-Item -ItemType Directory -Force -Path $publishDir | Out-Null
Copy-Item -Path (Join-Path $stageDir '*') -Destination $publishDir -Recurse -Force
Remove-Item -Recurse -Force $stageDir -ErrorAction SilentlyContinue

Write-Host "==> Published: $(Join-Path $publishDir 'WarpKMWin.exe')"

if ($RestartTray) {
    if ($hasExternalInstallDir) {
        if ($isAdmin) {
            Write-Host "==> Syncing deployed binary to $taskExeDir ..."
            Copy-Item -Path (Join-Path $publishDir '*') -Destination $taskExeDir -Recurse -Force
        } else {
            Write-Warning "Scheduled task \WarpKM-Peer runs from $taskExeDir (requires elevation to sync)."
        }
    }

    $stillRunning = @(Get-Process WarpKMWin -ErrorAction SilentlyContinue)
    if ($stillRunning.Count -eq 0 -or $stoppedExisting) {
        Write-Host "==> Restarting \WarpKM-Peer ..."
        schtasks /Run /TN "\WarpKM-Peer" | Out-Null
        $started = $null
        for ($i = 0; $i -lt 20; $i++) {
            Start-Sleep -Milliseconds 250
            $started = Get-Process WarpKMWin -ErrorAction SilentlyContinue
            if ($started) { break }
        }
        if (-not $started) {
            throw "Failed to confirm WarpKMWin started via \WarpKM-Peer."
        }
        $started | Select-Object Name, Id, Path
    } else {
        Write-Host "==> Existing WarpKMWin instance preserved (PID: $($stillRunning.Id -join ', '))."
    }
}
