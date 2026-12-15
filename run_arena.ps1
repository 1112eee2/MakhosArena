<#
.SYNOPSIS
    Launch MakhosArena desktop application (or browser mode).
.DESCRIPTION
    Starts the local aiohttp backend and opens MakhosArena in a standalone
    desktop window (WebView2 via pywebview if installed, else Edge/Chrome --app
    window with an isolated profile so there is zero browser chrome).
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
