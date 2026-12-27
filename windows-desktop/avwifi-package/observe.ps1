# Inspect the installed 15035 ARM32 Enterprise guest. The default mode only reads.
[CmdletBinding()]
param([switch]$PlayChime, [Guid]$ScanInterface = [Guid]::Empty)
$ErrorActionPreference = 'Stop'
$version = Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion'
if ($env:PROCESSOR_ARCHITECTURE -ne 'ARM' -or $version.CurrentBuildNumber -ne '15035' -or $version.EditionID -ne 'Enterprise') {
    throw 'Use Windows 10 Enterprise ARM32 build 15035.'
}
$manifest = Get-Content -Raw -Encoding UTF8 -LiteralPath (Join-Path $PSScriptRoot 'RELEASE.json') | ConvertFrom-Json
$services = @('Audiosrv','AudioEndpointBuilder','RpcSs','WlanSvc','Wcmsvc','NativeWifiP','Ndisuio','NSI','WdiWiFi','NDIS','SDBus','SDPort')
foreach ($pkg in $manifest.packages) {
    foreach ($inf in $pkg.inf_details.PSObject.Properties) {
        Write-Output ('INF {0} / {1} / {2}' -f $inf.Name,$inf.Value.class,$inf.Value.driver_ver)
        foreach ($model in $inf.Value.models) { Write-Output ('  {0}  {1}' -f $model.device,($model.ids -join ', ')) }
        $services += @($inf.Value.services.PSObject.Properties | ForEach-Object { $_.Name })
    }
}
foreach ($name in ($services | Where-Object { $_ } | Sort-Object -Unique)) {
    $path = 'HKLM:\SYSTEM\CurrentControlSet\Services\' + $name
    if (-not (Test-Path -LiteralPath $path)) { Write-Output "$name registration absent"; continue }
    $svc = Get-ItemProperty -LiteralPath $path
    $params = Get-ItemProperty -LiteralPath ($path + '\Parameters') -ErrorAction SilentlyContinue
    $status = Get-Service -Name $name -ErrorAction SilentlyContinue
    Write-Output ('{0} SCM={1} Start={2} Deps={3} Image={4} DLL={5} Main={6}' -f $name,$status.Status,$svc.Start,($svc.DependOnService -join ','),$svc.ImagePath,$params.ServiceDll,$params.ServiceMain)
}
Get-WmiObject Win32_PnPEntity | Where-Object { $_.Present -ne $false -and ($_.PNPClass -in 'SDHost','Net','Media','AudioEndpoint' -or $_.PNPDeviceID -like 'SD\*' -or $_.Service -in $services) } |
    Select-Object Name,PNPClass,PNPDeviceID,HardwareID,Service,ConfigManagerErrorCode | Format-List
$clsid = 'HKLM:\SOFTWARE\Classes\CLSID\{BCDE0395-E52F-467C-8E3D-C4579291692E}\InprocServer32'
Write-Output ('MMDeviceEnumerator=' + (Get-Item -LiteralPath $clsid).GetValue(''))
$render = 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\MMDevices\Audio\Render'
Get-ChildItem -LiteralPath $render -ErrorAction SilentlyContinue | ForEach-Object {
    Write-Output ('Render {0} DeviceState={1}' -f $_.PSChildName,$_.GetValue('DeviceState'))
}
if (-not ('MochaAvWifiObservation' -as [type])) { Add-Type -Path (Join-Path $PSScriptRoot 'NativeObservation.cs') }
Write-Output ('WaveOut device count=' + [MochaAvWifiObservation]::waveOutGetNumDevs())
try { Write-Output ('MMDevice default eRender/eMultimedia=' + [MochaAvWifiObservation]::DefaultRenderId()) }
catch { Write-Warning ('MMDevice query: ' + $_.Exception.Message) }
if ($PlayChime) {
    $player = New-Object System.Media.SoundPlayer (Join-Path $env:windir 'Media\chimes.wav')
    try { $player.Load(); $player.PlaySync() } finally { $player.Dispose() }
    Write-Output 'Playback call returned. Record the physical speaker observation separately.'
}
if ($ScanInterface -ne [Guid]::Empty) { [MochaAvWifiObservation]::Scan($ScanInterface) }
