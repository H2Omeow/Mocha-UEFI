#!/usr/bin/python3
"""Run the built ARM32 client in a disposable, networkless 15035 Windows PE."""
import json
import os
from pathlib import Path
import sys
import tempfile

HERE=Path(__file__).resolve().parent
ROOT=HERE.parent
OUT=ROOT/'build/windows-avwifi-15035/wifi'
sys.dont_write_bytecode=True
sys.path.insert(0,str(ROOT/'windows-desktop/sdmmc3-driver'))
import run_native_trust_15035 as witness
import pefile


def system32(wim,index):
    raw=witness.run('wimlib-imagex','dir',wim,index,'--path=/Windows/System32').stdout
    return {line.rsplit('/',1)[-1].lower():line for line in raw.decode().splitlines() if line.startswith('/Windows/System32/') and line.count('/')==3}


def imports(raw):
    pe=pefile.PE(data=raw,fast_load=True)
    if pe.FILE_HEADER.Machine!=0x1c4: raise ValueError('Expected ARMNT')
    pe.parse_data_directories(directories=[pefile.DIRECTORY_ENTRY['IMAGE_DIRECTORY_ENTRY_IMPORT']])
    return [record.dll.decode().lower() for record in getattr(pe,'DIRECTORY_ENTRY_IMPORT',[])]


def run():
    source=witness.MEDIA/'sources'; enterprise=source/'install.wim'; pe=source/'boot.wim'
    build=json.loads((OUT/'evidence/desktop-build.json').read_text())
    exe=OUT/'desktop/MochaWiFi.exe'; data=exe.read_bytes(); assert witness.sha(data)==build['sha256']
    core,full=system32(pe,'2'),system32(enterprise,'1'); files={'MWIFI.EXE':data}; pending=imports(data); supplement={}
    while pending:
        name=pending.pop()
        if name in core or name in supplement or name.startswith(('api-ms-','ext-ms-')): continue
        raw=witness.run('wimlib-imagex','extract',enterprise,'1',full[name],'--to-stdout').stdout
        supplement[name]=witness.sha(raw); files[name]=raw; pending.extend(imports(raw))
    startup=witness.GUEST.split('PROBE.EXE ',1)[0]+r'''echo START>NATIVE.TXT
MWIFI.EXE probe >>NATIVE.TXT 2>&1
>>NATIVE.TXT echo probe_rc=%ERRORLEVEL%
MWIFI.EXE interfaces >>NATIVE.TXT 2>&1
>>NATIVE.TXT echo interfaces_rc=%ERRORLEVEL%
MWIFI.EXE scan >>NATIVE.TXT 2>&1
>>NATIVE.TXT echo scan_rc=%ERRORLEVEL%
>PROBERC.TXT echo 0
>DONE.TXT echo PROBE-FINISHED
:off
wpeutil shutdown
'''
    with tempfile.TemporaryDirectory(prefix='vm-',dir=OUT) as scratch:
        work=Path(scratch); wrapper=witness.build_exe(work)
        image,identity=witness.prepare(work,wrapper,files,guest_script=startup)
        prev=Path.cwd(); os.chdir(OUT)
        try: observation=witness.guest(Path(work.name),image,witness.CLOCK,420,None)
        finally: os.chdir(prev)
    lines=observation['probe_output']; values={}
    for line in lines:
        parts=line.split('=',1)
        if len(parts)==2 and parts[0].endswith('_rc'): values[parts[0]]=int(parts[1])
    assert values.get('probe_rc')==1168 and 'No Mocha SD function interface present 0x00000490' in lines, lines
    assert values.get('interfaces_rc') in (0,50,1062,1168,1722) and values.get('scan_rc') in (50,1062,1168,1722), lines
    assert 'network' in observation and observation['network']=='none'
    return {'platform':observation['environment'],'source_winpe_sha256':identity['source_wim_sha256'],'source_index':2,
            'desktop_exe_sha256':witness.sha(data),'enterprise_15035_dlls_used':supplement,'qemu_network':observation['network'],
            'qemu_disks':observation['block_devices'],'guest_output':lines,'command_exit_codes':values,'physical_wlan':False}


if __name__=='__main__':
    result=run(); (OUT/'evidence/desktop-guest.json').write_text(json.dumps(result,indent=2)+'\n'); print(json.dumps(result,indent=2))
