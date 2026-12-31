<#
.SYNOPSIS
    Launch MakhosArena native Qt6 desktop workstation (or optional browser/headless server mode).
.DESCRIPTION
    By default launches the native Qt6 (PySide6) Arena 3.5.1-style desktop GUI
    in-process (no browser engine or external Edge/Chrome window). Pass -Browser
    to start the local aiohttp web UI in the default browser, or -Headless to
    run the HTTP/WebSocket server without opening a window.
#>
param(
    [Parameter(Mandatory=$false)]
    [string]$HostAddress = '127.0.0.1',

    [Parameter(Mandatory=$false)]
    [int]$Port = 0,

    [Parameter(Mandatory=$false)]
    [switch]$Browser,

    [Parameter(Mandatory=$false)]
    [switch]$Headless,

    [Parameter(Mandatory=$false)]
    [string]$DataDir
)

$ErrorActionPreference = 'Stop'
$RepoRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$env:PYTHONPATH = $RepoRoot

$ArgsList = @('-B', '-m', 'makhos_arena.cli', '--host', $HostAddress, '--port', "$Port")
if ($Browser) { $ArgsList += '--browser' }
if ($Headless) { $ArgsList += '--headless' }
if ($DataDir) { $ArgsList += @('--data-dir', $DataDir) }

& python @ArgsList
exit $LASTEXITCODE
