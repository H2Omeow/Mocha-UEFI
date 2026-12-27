#!/usr/bin/python3
"""Read WinPE/WinRE source WIMs and their offline SYSTEM service registrations, never mount or update them."""
import hashlib
import json
from pathlib import Path
import runpy
from subprocess import PIPE
import tempfile
import xml.etree.ElementTree as ET
import pefile

HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[1]
base=runpy.run_path(str(ROOT/'cpu-gpu-check/build.py'))
hives=runpy.run_path(str(ROOT/'windows-desktop/deploy_media.py'))
files='wlanapi.dll wlansvc.dll wlanext.exe drivers/nwifi.sys drivers/ndisuio.sys drivers/ndis.sys drivers/sdbus.sys drivers/sdport.sys drivers/tcpip.sys'.split()
services='WlanSvc NativeWifiP Ndisuio ndis sdbus sdport Tcpip'.split()

def inspect(path,index):
    wim=base['wim']
    xml=ET.fromstring(wim('info',path,'--xml',stdout=PIPE).stdout).find(f"./IMAGE[@INDEX='{index}']/WINDOWS")
    assert xml.findtext('ARCH')=='5' and xml.findtext('VERSION/BUILD')=='15035'
    paths={l.lower() for l in wim('dir',path,index,'--path=/Windows/System32',stdout=PIPE).stdout.decode().splitlines()}
    def extract(name):return wim('extract',path,index,'/Windows/System32/'+name,'--to-stdout',stdout=PIPE).stdout
    inventory={f:'/windows/system32/'+f in paths for f in files}; svc={}; dynamic={}
    if inventory['wlanapi.dll']:
        raw=extract('wlanapi.dll');
        with pefile.PE(data=raw) as pe:
            assert pe.FILE_HEADER.Machine==0x1c4
            exports={s.name.decode() for s in pe.DIRECTORY_ENTRY_EXPORT.symbols if s.name}
        required=json.loads((HERE/'build.json').read_text())['optional_wlan_api']
        dynamic={'sha256':hashlib.sha256(raw).hexdigest(),'exports':{n:n in exports for n in required}}
    with tempfile.TemporaryDirectory(prefix='hive-',dir=HERE) as work:
        hivefile=Path(work)/'SYSTEM';hivefile.write_bytes(extract('config/SYSTEM'))
        hive=hives['hivex_module']().Hivex(str(hivefile));value=hives['hive_value'];node=hives['hive_node']
        cs='ControlSet%03d' % value(hive,'Select','Default',1)
        for name in services:
            key=cs+'\\Services\\'+name
            svc[name]={'present':bool(node(hive,key)),'start':value(hive,key,'Start'),'image_path':value(hive,key,'ImagePath'),
                       'service_dll':value(hive,key+'\\Parameters','ServiceDll')}
    return {'image':str(path.relative_to(ROOT)), 'index':int(index),'sha256':base['sha'](path),'windows_build':15035,
            'files':inventory,'services':svc,'optional_wlanapi':dynamic}

def main():
    media=ROOT/'.deps/windows-media/15035-arm32'; views={}
    for source,idx in [('sources/boot.wim','1'),('sources/boot.wim','2'),('recovery/winre.wim','1')]:
        key=source+':'+idx; views[key]=inspect(media/source,idx)
    result={'scope':'Offline source file inventory and registry; never a runtime service, association or physical test.', 'images':views}
    (HERE/'pe-inventory.json').write_text(json.dumps(result,sort_keys=True,indent=2)+'\n')
    for key,v in views.items():print(key,'WlanSvc',v['services']['WlanSvc'],'NativeWifiP',v['services']['NativeWifiP'],'wlanapi',v['files']['wlanapi.dll'])
if __name__=='__main__':main()
