# Windows PowerShell 5.x. Default is observation only. No elevation or policy changes.
[CmdletBinding()]
param(
    [ValidateSet('Check','Trust','Install','Rollback')][string]$Mode = 'Check',
    [string]$ManifestSha256, [string]$LeafSha256, [string]$Thumbprint,
    [ValidateSet('New','Previous')][string]$TrustTarget = 'New', [string]$BackupDir
)
$ErrorActionPreference = 'Stop'
$here = $PSScriptRoot
$native = Join-Path $env:SystemRoot 'System32'
$driverDir = Join-Path $native 'drivers'
$infDir = Join-Path $env:SystemRoot 'INF'
$pnputil = Join-Path $native 'pnputil.exe'
$version = Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion'
if ($env:PROCESSOR_ARCHITECTURE -ne 'ARM' -or $version.CurrentBuildNumber -ne '15035' -or $version.EditionID -ne 'Enterprise') {
    throw 'Requires the native Windows 10 Enterprise ARM32 build 15035 desktop.'
}
function Digest($file) { (Get-FileHash -Algorithm SHA256 -LiteralPath $file).Hash }
function Check-File($file, $pin) {
    if ($pin -notmatch '^[0-9a-fA-F]{64}$' -or (Digest $file) -ne $pin) { throw "SHA-256 mismatch: $file" }
}
function LeafPath($side) { if ($side -eq 'New') { Join-Path $here 'release.cer' } else { Join-Path $here 'rollback.cer' } }
function SidePath($side, $r) { Join-Path (Join-Path $here $side) $r.role }
$mfile = Join-Path $here 'UPDATE.json'
if ($Mode -ne 'Check' -or $ManifestSha256) { Check-File $mfile $ManifestSha256 }
$m = Get-Content -Raw -Encoding UTF8 -LiteralPath $mfile | ConvertFrom-Json
if ($m.format -ne 1 -or $m.target -ne 'Windows 10 Enterprise ARM32 15035' -or
    $m.baseline_sha256 -ne '20e76d64c5a0c3d895fa5c5d4ff3c3ed1aab8a3f76b95a1a046995179c9a0af3') { throw 'Wrong update format or baseline' }
Check-File (Join-Path $here 'APPROVAL.json') $m.approval_sha256
foreach ($n in @('Update.ps1','Check.cmd','DESKTOP.md')) { Check-File (Join-Path $here $n) $m.controls_sha256.$n }
$stems = @{ audio='MochaAud'; f2='MochaSdio'; f1='MochaWlan' }
$ids = @{ audio='ACPI\MOCH0002'; f2='SD\VID_02D0&PID_4354&FN_2'; f1='SD\VID_02D0&PID_4354&FN_1' }
$roles = (@($m.packages | ForEach-Object { $_.new.role }) -join ',')
if ($roles -notin @('audio','f2,f1','audio,f2,f1')) { throw 'Wrong role or order' }
foreach ($row in $m.packages) {
    if ($row.new.role -ne $row.old.role) { throw 'Wrong rollback pairing' }
    foreach ($record in @($row.new,$row.old)) {
        if ($record.stem -ne $stems[$record.role] -or $record.hardware_id -ne $ids[$record.role]) { throw 'Unexpected driver target' }
        if ($record -eq $row.new) { $tree = 'drivers' } else { $tree = 'rollback' }
        $dir = SidePath $tree $record
        $expected = @('.inf','.sys','.cat' | ForEach-Object { $record.stem + $_ })
        $actual = @(Get-ChildItem -Force -LiteralPath $dir)
        if ($actual.Count -ne 3 -or @($actual | Where-Object { $_.PSIsContainer -or $_.Name -notin $expected -or ($_.Attributes -band [IO.FileAttributes]::ReparsePoint) }).Count) { throw "Unexpected file set: $dir" }
        foreach ($n in $expected) { Check-File (Join-Path $dir $n) $record.files.$n }
    }
}
function Read-Leaf($side) {
    if ($side -eq 'New') { $info = $m.new_leaf } else { $info = $m.old_leaf }
    $path = LeafPath $side
    Check-File $path $info.der_sha256
    $c = New-Object System.Security.Cryptography.X509Certificates.X509Certificate2 -ArgumentList $path
    if ($c.Thumbprint -ne $info.thumbprint -or $c.HasPrivateKey) { throw "Incorrect public leaf: $side" }
    return $c
}
$newCert = Read-Leaf 'New'
$oldCert = Read-Leaf 'Previous'
function Trusted($c) {
    foreach ($store in @('Root','TrustedPublisher')) {
        $target = 'Cert:\LocalMachine\' + $store + '\' + $c.Thumbprint
        if (-not (Test-Path -LiteralPath $target)) { return $false }
        $known = Get-Item -LiteralPath $target
        if ([Convert]::ToBase64String($known.RawData) -cne [Convert]::ToBase64String($c.RawData)) { throw "Different DER in $store" }
    }
    return $true
}
function In-Date($c) {
    $now = [DateTime]::UtcNow
    return ($now -ge $c.NotBefore.ToUniversalTime() -and $now -le $c.NotAfter.ToUniversalTime())
}
function NativePnP([string[]]$Words) {
    Write-Host ('pnputil ' + ($Words -join ' '))
    & $pnputil @Words | Out-Host
    $rc = $LASTEXITCODE
    if ($rc -eq 3010) { Write-Warning 'Restart requested by Windows. No restart was performed. After a normal restart, run Check, then resume the same action.'; exit 3010 }
    if ($rc -ne 0) { throw "PnPUtil exited $rc; stop and inspect setupapi.dev.log before retrying." }
}
if (-not ('MochaDeltaCi' -as [type])) {
    Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
public static class MochaDeltaCi {
 [StructLayout(LayoutKind.Sequential)] struct Info { public int Length; public int Flags; }
 [DllImport("ntdll.dll")] static extern int NtQuerySystemInformation(int id, ref Info data, int cb, out int used);
 public static int Query() { Info x = new Info(); x.Length=8; int used; int s=NtQuerySystemInformation(103,ref x,8,out used);
  if (s!=0 || used!=8) throw new Exception("SystemCodeIntegrityInformation="+s); return x.Flags; }
}
'@
}
$ci = [MochaDeltaCi]::Query()
$policyOK = (($ci -band 3) -eq 3)
Write-Host ('Release {0}; live CodeIntegrityOptions=0x{1:X8}; new trusted={2}; previous trusted={3}; new clock valid={4}; previous clock valid={5}' -f $m.release,$ci,(Trusted $newCert),(Trusted $oldCert),(In-Date $newCert),(In-Date $oldCert))
function Refresh-Live {
    $script:liveNodes = @(Get-WmiObject -Class Win32_PnPEntity | Where-Object { $_.Present -ne $false -and $_.ConfigManagerErrorCode -ne 24 })
    $script:liveDrivers = @(Get-WmiObject -Class Win32_PnPSignedDriver)
    $script:oemByHash = @{}
    foreach ($file in (Get-ChildItem -LiteralPath $infDir -Filter 'oem*.inf' -File)) {
        if ($file.Name -notmatch '^oem[0-9]+\.inf$') { continue }
        $h = Digest $file.FullName
        $script:oemByHash[$h] = @($script:oemByHash[$h] | Where-Object { $_ }) + $file.Name
    }
}
function Nodes($id) { @($script:liveNodes | Where-Object { $id -in @($_.HardwareID) -or $id -in @($_.CompatibleID) -or $_.PNPDeviceID -like ($id+'\*') }) }
function OemFor($r) {
    $key = $r.stem + '.inf'
    $hits = @($script:oemByHash[$r.files.$key] | Where-Object { $_ })
    if ($hits.Count -gt 1) { throw "Ambiguous OEM INF for $($r.role)" }
    if ($hits.Count -eq 1) { return $hits[0] }
}
function Guard($id,$service,$pin,$touch) {
    Check-File (Join-Path $driverDir ($service+'.sys')) $pin
    $nodes = @(Nodes $id)
    if ($nodes.Count -ne 1 -or $nodes[0].Service -ne $service -or $nodes[0].ConfigManagerErrorCode -ne 0) { throw "Protected device is not running as expected: $id / $service" }
    $systemDriver = @(Get-WmiObject -Class Win32_SystemDriver -Filter ("Name='"+$service+"'"))
    if ($systemDriver.Count -ne 1 -or $systemDriver[0].State -ne 'Running') { throw "Protected service not running: $service" }
    $bound = @($script:liveDrivers | Where-Object { $_.DeviceID -eq $nodes[0].PNPDeviceID })
    if ($touch -and ($bound.Count -ne 1 -or $bound[0].DriverVersion -ne '0.2.1.0')) { throw 'Touch is not bound at 0.2.1.0' }
    Write-Host "Protected $id : matching signed 0.2.1.0 SYS, service running; PnP version $($bound.DriverVersion)."
}
function Guard-Board {
    Guard 'ACPI\MCHA0001' 'MochaTouchVhf' '74dfbebddd3f755566cdb5a33f62a3092c443dc0ff31f1e55a2d8b70ef3db768' $true
    Guard 'ACPI\MOCH0003' 'mochasd3' '444cae0c9959272999ef6ba8e8fdac1081118cf1fb7f265643d8c6a7ec65f1fe' $false
    if ($roles -match 'f2') {
        $hp = '8cfb1cc9e718c0437adea93ce14218be690ff032d3ad63069b99639160f83c7f'
        if (@($script:oemByHash[$hp] | Where-Object { $_ }).Count -ne 1) { throw 'R2b SDMMC1 host package not uniquely staged; this updater does not install it' }
        $hostStore = Join-Path $native 'DriverStore\FileRepository'
        $matching = @(Get-ChildItem -LiteralPath $hostStore -Directory -Filter 'mochawifi.inf_arm_*' | Where-Object { $inf = Join-Path $_.FullName 'mochawifi.inf'; (Test-Path -LiteralPath $inf) -and (Digest $inf) -eq $hp })
        if ($matching.Count -ne 1) { throw 'R2b host DriverStore folder missing/ambiguous; no host package will be changed' }
        Check-File (Join-Path $matching[0].FullName 'mochawifi.sys') '6dd3d3092444a617fd2a2a7e33ca961cf032c2af26e272557b22eb352871c1b0'
        Check-File (Join-Path $matching[0].FullName 'mochawifi.cat') '377b58a5d446f25da3ce31f5dbe7b7ac6a827686e074cbfd829f29e89e5c5745'
        $hostFile = Join-Path $driverDir 'mochawifi.sys'
        $hostNodes = @(Nodes 'ACPI\MOCH0001')
        if ($hostNodes.Count -gt 1) { throw 'Ambiguous SDMMC1 host' }
        if ((Test-Path -LiteralPath $hostFile) -or ($hostNodes.Count -and $hostNodes[0].ConfigManagerErrorCode -eq 0)) { Check-File $hostFile '6dd3d3092444a617fd2a2a7e33ca961cf032c2af26e272557b22eb352871c1b0' }
        if ($hostNodes.Count -and $hostNodes[0].Service -and $hostNodes[0].Service -ne 'mochawifi') { throw 'Unexpected SDMMC1 provider; stop' }
        if (-not $hostNodes.Count -or $hostNodes[0].ConfigManagerErrorCode -ne 0) { Write-Warning 'No started SDMMC1 host. WLAN packages may stage but cannot prove a bound radio.' }
    }
}
function State($row, $Capture = $false) {
    $r = $row.new; $nodes = @(Nodes $r.hardware_id)
    if ($nodes.Count -gt 1) { throw "Multiple devices match $($r.hardware_id)" }
    $oldOem = OemFor $row.old; $newOem = OemFor $r
    $state = 'absent'; $code = $null
    if ($nodes.Count) {
        $node = $nodes[0]; $code = $node.ConfigManagerErrorCode
        $dev = @($script:liveDrivers | Where-Object { $_.DeviceID -eq $node.PNPDeviceID })
        if ($dev.Count -gt 1) { throw "Ambiguous active driver: $($r.role)" }
        if ($dev.Count -eq 0 -or -not $dev[0].InfName) {
            if ($node.Service -or $code -eq 0) { throw "Cannot identify active provider: $($r.role)" }; $state = 'unbound'
        } else {
            $active = $dev[0].InfName
            if ($active -notmatch '^oem[0-9]+\.inf$' -or ($node.Service -and $node.Service -ne $r.stem)) { throw "Unexpected provider: $($r.role) / $active" }
            if ($newOem -and $active -eq $newOem) { $bound = $r; $state = 'candidate' }
            elseif ($oldOem -and $active -eq $oldOem) { $bound = $row.old; $state = 'R2b' }
            else { throw "Neither R2b nor this candidate is bound: $($r.role) / $active" }
            if ($dev[0].DriverVersion -ne ($bound.driver_ver -split ',')[1].Trim()) { throw "Binding version mismatch: $($r.role)" }
            if ($code -eq 0) { $name = $r.stem+'.sys'; Check-File (Join-Path $driverDir $name) $bound.files.$name }
        }
    }
    Write-Host "Role=$($r.role) ID=$($r.hardware_id) previousStore=$oldOem candidateStore=$newOem binding=$state problem=$code"
    if ($Capture) { [pscustomobject]@{role=$r.role; hardwareId=$r.hardware_id; previousOem=$oldOem; candidateOem=$newOem; binding=$state; problem=$code} }
}
Refresh-Live
Guard-Board
foreach ($row in $m.packages) { State $row }
if ($Mode -eq 'Check') {
    if (-not $policyOK) { Write-Warning 'Current live policy does not permit this local development update; leave the desktop unchanged.' }
    Write-Host 'Observation only. A staged INF or problem 0 does not prove working Wi-Fi or sound.'
    exit 0
}
if (-not $policyOK) { throw 'Existing live CI and test-signing flags required. No policy will be changed.' }
$principal = New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltinRole]::Administrator)) { throw 'Action needs an already elevated native PowerShell; no automatic elevation.' }
if ($Mode -eq 'Trust') {
    if ($TrustTarget -eq 'New') { $cert=$newCert } else { $cert=$oldCert }
    if ($Thumbprint -notmatch '^[0-9a-fA-F]{40}$' -or $cert.Thumbprint -ne $Thumbprint -or -not (In-Date $cert)) { throw 'Independent thumbprint mismatch or leaf not valid at desktop clock' }
    Check-File (LeafPath $TrustTarget) $LeafSha256
    foreach ($name in @('Root','TrustedPublisher')) {
        $store = New-Object System.Security.Cryptography.X509Certificates.X509Store -ArgumentList $name,'LocalMachine'
        try { $store.Open('ReadWrite'); $store.Add($cert) } finally { $store.Close() }
    }
    if (-not (Trusted $cert)) { throw 'Trust not confirmed in both machine stores' }
    Write-Host 'Only the explicitly pinned public leaf was added. No driver was installed.'; exit 0
}
function Check-Signatures($side,$r,$cert) {
    if (-not ((Trusted $cert) -and (In-Date $cert))) { throw "Required leaf is not trusted in both stores or is outside its validity; stopping before PnP ($side)." }
    foreach ($ext in @('.sys','.cat')) {
        $file = Join-Path (SidePath $side $r) ($r.stem+$ext)
        $sig = Get-AuthenticodeSignature -LiteralPath $file
        if ($sig.Status -ne 'Valid' -or $null -eq $sig.SignerCertificate -or
            [Convert]::ToBase64String($sig.SignerCertificate.RawData) -cne [Convert]::ToBase64String($cert.RawData)) { throw "Windows cannot verify the pinned signature: $file ($($sig.Status))" }
    }
}
foreach ($row in $m.packages) {
    Check-Signatures 'rollback' $row.old $oldCert
    if ($Mode -eq 'Install') { Check-Signatures 'drivers' $row.new $newCert }
}
if (-not $BackupDir) {
    if ($Mode -eq 'Install') { throw 'Specify a new local -BackupDir for the pre-update exports.' }
    $BackupDir = Join-Path $env:ProgramData ('Mocha-R6-rollback-'+[Guid]::NewGuid().ToString('N'))
}
if ($BackupDir -notmatch '^[a-zA-Z]:\\' -or (Test-Path -LiteralPath $BackupDir)) { throw 'BackupDir must be a new absolute local directory (not a share)' }
[void](New-Item -ItemType Directory -Path $BackupDir)
Write-Host "OEM export and state record: $BackupDir"
@{release=$m.release; mode=$Mode; ci=$ci; timeUtc=[DateTime]::UtcNow.ToString('o'); packages=@($m.packages | ForEach-Object { State $_ $true })} | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath (Join-Path $BackupDir 'before.json') -Encoding UTF8
function Export-Exact($oem,$record,$label) {
    if ($oem -notmatch '^oem[0-9]+\.inf$') { throw 'Not an exact OEM identifier' }
    $dir = Join-Path $BackupDir ($label+'-'+$record.role+'-'+$oem)
    [void](New-Item -ItemType Directory -Path $dir)
    NativePnP @('/export-driver',$oem,$dir)
    $all = @(Get-ChildItem -LiteralPath $dir -Recurse -File -Force)
    if ($all.Count -ne 3) { throw "Unexpected OEM export layout at $dir; nothing will be deleted" }
    foreach ($e in @('.inf','.sys','.cat')) {
        $n=$record.stem+$e; $one=@($all | Where-Object { $_.Name -eq $n })
        if ($one.Count -ne 1) { throw "Missing or duplicated export: $n" }
        Check-File $one[0].FullName $record.files.$n
    }
}
# Complete all exports and detect lookalike same-INF/different-SYS packages before the first PnP change.
foreach ($row in $m.packages) {
    $old = OemFor $row.old; $new = OemFor $row.new
    if ($Mode -eq 'Install' -and -not $old) { throw "Missing original R2b OEM package for $($row.old.role). This update is for the known TF baseline; no PnP change made." }
    if ($old) { Export-Exact $old $row.old 'previous' }
    if ($new) { Export-Exact $new $row.new 'candidate' }
}
if ($Mode -eq 'Install') {
    foreach ($row in $m.packages) {
        $file = Join-Path (SidePath 'drivers' $row.new) ($row.new.stem+'.inf')
        NativePnP @('/add-driver',$file,'/install')
    }
} else {
    foreach ($row in $m.packages) {
        $file = Join-Path (SidePath 'rollback' $row.old) ($row.old.stem+'.inf')
        NativePnP @('/add-driver',$file)
    }
    Refresh-Live; Guard-Board
    $reverse = @($m.packages); [array]::Reverse($reverse)
    foreach ($row in $reverse) {
        State $row
        $new = OemFor $row.new
        if ($new) {
            # Re-export immediately before the destructive step: never delete by INF name, version or number alone.
            Export-Exact $new $row.new 'remove-confirm'
            NativePnP @('/delete-driver',$new,'/uninstall')
            Refresh-Live
        }
    }
    foreach ($row in $m.packages) {
        $file = Join-Path (SidePath 'rollback' $row.old) ($row.old.stem+'.inf')
        NativePnP @('/add-driver',$file,'/install')
    }
}
Refresh-Live; Guard-Board
foreach ($row in $m.packages) {
    State $row
    if ($Mode -eq 'Rollback' -and (OemFor $row.new)) { throw "Candidate still staged: $($row.new.role)" }
    if ($Mode -eq 'Install' -and -not (OemFor $row.new)) { throw "Candidate not staged: $($row.new.role)" }
    if ($Mode -eq 'Rollback' -and -not (OemFor $row.old)) { throw "Previous package not staged: $($row.old.role)" }
}
Write-Host 'PnP operations completed. Check the per-role binding fields; validate on the physical board separately.'
