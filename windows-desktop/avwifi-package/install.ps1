# Run in an elevated Windows 10 Enterprise ARM32 15035 test instance.
[CmdletBinding()]
param([switch]$CheckOnly)
$ErrorActionPreference = 'Stop'
$version = Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion'
if ($env:PROCESSOR_ARCHITECTURE -ne 'ARM' -or $version.CurrentBuildNumber -ne '15035' -or $version.EditionID -ne 'Enterprise') {
    throw 'This install path requires Windows 10 Enterprise ARM32 build 15035.'
}
$root = $PSScriptRoot
$manifest = Get-Content -Raw -Encoding UTF8 -LiteralPath (Join-Path $root 'RELEASE.json') | ConvertFrom-Json
function Check-File($path, $expected) {
    $actual = (Get-FileHash -Algorithm SHA256 -LiteralPath $path).Hash
    if ($actual -ne $expected) { throw "SHA-256 mismatch for $path" }
}
foreach ($control in $manifest.controls_sha256.PSObject.Properties) {
    Check-File (Join-Path $root $control.Name) $control.Value
}
foreach ($pkg in $manifest.packages) {
    foreach ($file in $pkg.final_sha256.PSObject.Properties) {
        Check-File (Join-Path (Join-Path $root $pkg.path) $file.Name) $file.Value
    }
}
if ($manifest.certificate) {
    $cer = Join-Path $root $manifest.certificate.file
    Check-File $cer $manifest.certificate.der_sha256
}
# Query live Code Integrity flags. This also detects an edited BCD before reboot.
if (-not ('MochaAvWifiCi' -as [type])) {
Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
public static class MochaAvWifiCi {
    [DllImport("ntdll.dll")]
    static extern int NtQuerySystemInformation(int id, ref Info data, int bytes, out int returned);
    [StructLayout(LayoutKind.Sequential)] struct Info { public int Length; public int Flags; }
    public static int Flags() {
        Info info = new Info(); info.Length = 8; int returned;
        int status = NtQuerySystemInformation(103, ref info, 8, out returned);
        if (status != 0 || returned != 8) throw new Exception("SystemCodeIntegrityInformation status=" + status);
        return info.Flags;
    }
}
'@
}
$flags = [MochaAvWifiCi]::Flags()
Write-Output ('CodeIntegrityOptions=0x{0:X8}' -f $flags)
if ($manifest.certificate -and ($flags -band 3) -ne 3) {
    throw 'Enable TESTSIGNING on this test loader and reboot before installing the local package.'
}
if ($CheckOnly) { Write-Output 'Input hashes and live target policy checked.'; exit 0 }
$principal = New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltinRole]::Administrator)) {
    throw 'Open an elevated prompt inside the test guest.'
}
if ($manifest.certificate) {
    foreach ($store in 'Root','TrustedPublisher') {
        & certutil.exe -f -addstore $store $cer
        if ($LASTEXITCODE -ne 0) { throw "certutil failed for $store ($LASTEXITCODE)" }
        & certutil.exe -store $store $manifest.certificate.thumbprint
        if ($LASTEXITCODE -ne 0) { throw "Certificate lookup failed for $store" }
    }
}
$restart = $false
foreach ($pkg in $manifest.packages) {
    foreach ($inf in $pkg.install_infs) {
        $path = Join-Path (Join-Path $root $pkg.path) $inf
        Write-Output "Installing $path"
        & pnputil.exe /add-driver $path /install
        $rc = $LASTEXITCODE
        if ($rc -eq 3010) { $restart = $true }
        elseif ($rc -ne 0) { throw "pnputil exited $rc for $path" }
    }
}
if ($restart) { Write-Output 'Windows requested a restart.'; exit 3010 }
