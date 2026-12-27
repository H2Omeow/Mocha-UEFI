# Tests the Windows version on a virtual disk (a file of this computer). Run as administrator:  windows.ps1 PACKAGE PICTURES
# PACKAGE is a small one of tests/mini.py. Nothing but the virtual disk is written.
param([Parameter(Mandatory)][string]$Package, [Parameter(Mandatory)][string]$Pictures)
$ErrorActionPreference = 'Stop'
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$test = Join-Path $here '..\windows\test.exe'
$file = Join-Path $env:TEMP 'mocha-flash-test.vhdx'
if (Test-Path $file) { throw "$file is there already" }
function Part($lines) { $lines | diskpart | Out-Host; if ($LASTEXITCODE) { throw 'diskpart' } }
$before = @(Get-Disk | ForEach-Object Number)
Part @("create vdisk file=`"$file`" maximum=20480 type=expandable", "select vdisk file=`"$file`"", 'attach vdisk')
try {
    Start-Sleep 3
    $disk = @(Get-Disk | Where-Object { $_.Number -notin $before -and "$($_.BusType)" -eq 'File Backed Virtual' })
    if ($disk.Count -ne 1) { throw 'the virtual disk is not there' }
    & $test card (Resolve-Path $Package).Path $disk[0].Number
    $card = $LASTEXITCODE
} finally {
    Part @("select vdisk file=`"$file`"", 'detach vdisk')
    Remove-Item $file
}
& $test pictures $Pictures
if ($card -or $LASTEXITCODE) { exit 1 }
