"""Load only the candidate SYS pair, approved map/layout receipt, and ABI witnesses."""
from io import BytesIO
import json
from pathlib import Path
import re
import runpy
import subprocess
import sys
from zipfile import ZipFile
import pefile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
PREVIOUS = HERE.parent / 'f2-signed-replay'
sys.path.insert(0, str(PREVIOUS))
import layout
from image import need, digest, ZIP, ZIP_SHA
from caller import eq

COMPANION = ZIP.parents[1] / 'r6-avwifi-8e2ed51f-r1-evidence/HOST-INPUTS.zip'
PIN = {'f1': ('drivers/f1/MochaWlan.sys', 'e4efb5abe16d4a541c57fd9212351f1e39dc884b4895e47ba57e49c35dd641c3'),
       'f2': ('drivers/f2/MochaSdio.sys', 'd9b4b170ddf1778ae52db381bf1279eb6967327abd88be5a095f08ddd87a852e')}


def load(work):
    archive = ZIP.read_bytes()
    eq(digest(archive), ZIP_SHA, 'original update ZIP')
    images = {}; members = {}
    with ZipFile(BytesIO(archive)) as z:
        eq(len(z.namelist()), len(set(n.casefold() for n in z.namelist())), 'unique archive member paths')
        manifest = json.loads(z.read('UPDATE.json')); approval_raw = z.read('APPROVAL.json')
        eq(digest(approval_raw), manifest['approval_sha256'], 'approval bound by manifest')
        approved = json.loads(approval_raw)['evidence']
        for role,(name,pin) in PIN.items():
            row, = [x['new'] for x in manifest['packages'] if x['new']['role']==role]
            buf = z.read(name); eq(digest(buf), pin, role+' signed SYS'); eq(row['files'][Path(name).name], pin, 'candidate manifest')
            eq(row['driver_ver'], '03/01/2017,0.2.0.2', 'candidate version')
            eq(row['hardware_id'],r'SD\VID_02D0&PID_4354&FN_'+role[1:],'candidate function number')
            pe = pefile.PE(data=buf)
            eq((pe.FILE_HEADER.Machine,pe.OPTIONAL_HEADER.Magic,pe.OPTIONAL_HEADER.Subsystem,pe.OPTIONAL_HEADER.AddressOfEntryPoint&1), (0x1c4,0x10b,1,1), 'ARMNT Native Thumb PE32')
            members[role] = {'member':name,'sha256':pin,'size':len(buf),'driver_version':row['driver_ver'],'hardware_id':row['hardware_id']}
            images[role]=pe
            if role=='f1': (work/'MochaWlan.sys').write_bytes(buf)  # prior Model takes an image path
    with ZipFile(COMPANION) as z:
        def evidence(name):
            raw=z.read(name); eq(digest(raw), approved[name], name); return raw
        (work/'MochaWlan.map').write_bytes(evidence('link/MochaWlan.map'))
        receipt=json.loads(evidence('receipts/f1-build.json'))
    eq(receipt['map_sha256'],approved['link/MochaWlan.map'],'F1 link map receipt')
    eq({n:v for n,v in receipt['imports'].items()}, {d.dll.decode().lower():sorted(i.name.decode() for i in d.imports) for d in images['f1'].DIRECTORY_ENTRY_IMPORT}, 'F1 import table vs link receipt')
    src = ['wifi-ndis/'+s for s in ('model.py','sta.h','frames.h','station.c','frames.c','adapter.c')] + ['wifi/'+s for s in ('sdbus_io.h','sdbus_io.c','sdbus_ops.h','sdbus_ops.c','wire.c','wire.h','chip.h','chip.c','fullmac.h','fullmac.c','driver.c','probe_abi.h')]
    for name in src: eq(digest((ROOT/name).read_bytes()), approved['source/'+name], 'approved '+name)
    # Do not call the original image verification/signature path. Only redirect the
    # previous ABI compiler's scratch directory and add fields used at the WDM handoff.
    layout.HERE=HERE
    added={'IRP':'Tail.Overlay.Thread','IO_STACK_LOCATION':'FileObject DeviceObject'}
    fields=layout.FIELDS.copy()
    try:
        for typ,names in added.items(): layout.FIELDS[typ]+=' '+names
        k,proof=layout.load()
    finally: layout.FIELDS=fields
    original=runpy.run_path(str(ROOT/'wifi-ndis/model.py'))
    d=dict(receipt['model_layout']); extra=station_layout(work)
    for name,v in extra.items():
        if name in d: eq(d[name],v,'F1 receipt layout: '+name)
    d.update(extra)
    proof.update(f1_layout=d, approved_map_sha256=approved['link/MochaWlan.map'], f1_build_receipt_sha256=approved['receipts/f1-build.json'])
    return images,k,d,original['Model'],{'target':manifest['target'],'zip':str(ZIP.relative_to(ROOT)),'zip_sha256':ZIP_SHA,
        'execution_inputs':members,'companion':str(COMPANION.relative_to(ROOT)),'source_sha256':{s:approved['source/'+s] for s in src},'abi':proof}


def station_layout(work):
    dirs=[layout.WDK/'Include'/layout.VERSION/s for s in ('km','shared','km/crt')]+[layout.WDK/'VC/14.15.26726/include']
    # Same case-insensitive VFS and ISO preprocessor shim as the original F1 build.
    ndis=dirs[0]/'ndis.h'; text=ndis.read_text(encoding='utf-8-sig'); old='#define NDIS_API_VERSION_AVAILABLE(major,minor) '
    eq(text.count(old),1,'WDK NDIS macro'); private=work/'ndis-iso-pp.h'
    private.write_text(text.replace(old,old+'NDIS_API_VERSION_AVAILABLE_EXPANDED(major,minor)\n#define NDIS_API_VERSION_AVAILABLE_EXPANDED(major,minor) '))
    overlay=work/'f1-vfs.json'; overlay.write_text(json.dumps({'version':0,'case-sensitive':False,'roots':[dict(type='directory',name=str(d),contents=[{'type':'file','name':p.name,'external-contents':str(private if p==ndis else p)} for p in sorted(d.iterdir()) if p.is_file()]) for d in dirs]}))
    fullmac=(ROOT/'wifi/fullmac.c').read_text(); body=re.search(r'^struct mw_fullmac {.*?^};',fullmac,re.M|re.S).group(0)
    macros='\n'.join(re.findall(r'^#define (?:MAX_CONTROL|MAX_FRAME) .+$',fullmac,re.M))
    fields={'STA':'ready hw linked authorized handle rxPool mac fm io bus filter fault linkPending peer.mac peer.channel peer.rssi txOk txFail txBytes rxOk rxDrop rxBytes',
            'MW_WIN_BUS':'cancelled f2_file f2_device lastStatus','struct mw_transport':'io.context io.direct io.extended enable',
            'struct mw_fullmac':'bus cb phase port limit tx chip.sdio.base bssid rx', 'struct mw_callbacks':'ethernet',
            'NET_BUFFER_LIST':'FirstNetBuffer NetBufferListInfo[MediaSpecificInformation] SourceHandle','NET_BUFFER':'DataLength',
            'DOT11_EXTSTA_RECV_CONTEXT':'uChCenterFrequency'}
    vals={n:n for n in 'MW_PHASE_ASSOCIATED MW_PHASE_FAILED NDIS_STATUS_FAILURE NDIS_STATUS_ADAPTER_NOT_READY NDIS_PACKET_TYPE_DIRECTED NDIS_RECEIVE_FLAGS_RESOURCES STATUS_TIMEOUT STATUS_IO_TIMEOUT FILE_READ_DATA'.split()}
    for typ,fs in fields.items():
        vals[typ]=f'sizeof({typ})'
        for f in fs.split(): vals[typ+'.'+f]=f'__builtin_offsetof({typ},{f})'
    source='#include "sta.h"\n#include "chip.h"\n'+macros+'\n'+body+'\nconst unsigned values[]={'+',\n'.join(vals.values())+'};\n'
    flags=['--target=thumbv7-pc-windows-msvc','-fms-extensions','-fms-compatibility-version=19.15','-D_ARM_=1','-D_KERNEL_MODE=1','-D_WIN32_WINNT=0x0A00','-DNTDDI_VERSION=0x0A000003','-DNDIS_MINIPORT_DRIVER=1','-DNDIS630_MINIPORT=1','-I'+str(ROOT/'wifi'),'-I'+str(ROOT/'wifi-ndis'),'-ivfsoverlay',str(overlay)]
    cmd=[layout.CC,*flags,*[x for d in dirs for x in ('-isystem',d)],'-S','-emit-llvm','-x','c','-','-o','-']
    p=subprocess.run(cmd,input=source,text=True,capture_output=True)
    if p.returncode: raise RuntimeError('F1 layout probe failed: '+p.stderr)
    row=next(s for s in p.stdout.splitlines() if s.startswith('@values =')); nums=re.findall(r'i32 (-?[0-9]+)',row)
    return dict(zip(vals,(int(x)&0xffffffff for x in nums),strict=True))
