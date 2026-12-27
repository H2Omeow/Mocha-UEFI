"""Release identity gate. Only the pinned NEW F2 bytes can enter the emulator."""
from hashlib import sha256
from io import BytesIO
from datetime import datetime, timezone
import json
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
from zipfile import ZipFile
import pefile
from layout import HERE, ROOT

ZIP = ROOT / 'build/windows-avwifi-15035-r6-delta/r6-avwifi-8e2ed51f-r1/Mocha-R6-AVWiFi-Update.zip'
ZIP_SHA = 'c301e89bcdd83d74a3930d90c8d9315dd1cd55b9ce45a1a7757cd5e79b8e4886'
MEMBER = 'drivers/f2/MochaSdio.sys'
SYS_SHA = 'd9b4b170ddf1778ae52db381bf1279eb6967327abd88be5a095f08ddd87a852e'
VERSION = '03/01/2017,0.2.0.2'
HARDWARE = r'SD\VID_02D0&PID_4354&FN_2'

def need(value, message):
    if not value: raise ValueError(message)

def digest(data): return sha256(data).hexdigest()

def verify_f2(data, embedded, row):
    from cryptography import x509
    from cryptography.hazmat.primitives.serialization import Encoding, pkcs7
    # Reuse only the generic read-only CTL parser; no package issuance/build code runs.
    sys.path.insert(0,str(HERE.parent))
    try:
        from catalogs import catalog_members
    finally:
        sys.path.remove(str(HERE.parent))
    cer=data['release.cer']; leaf=digest(cer); names=('MochaSdio.inf','MochaSdio.sys')
    certs=pkcs7.load_der_pkcs7_certificates(embedded)
    need([c.public_bytes(Encoding.DER) for c in certs]==[cer], 'embedded signer certificate differs from release.cer')
    members={n:data['drivers/f2/'+n] for n in names}; cat=data['drivers/f2/MochaSdio.cat']
    proof=catalog_members(cat,members,local_names=True)
    need([s['certificate_sha256'] for s in proof['signers']]==[leaf], 'wrong F2 catalog signer')
    need(proof['members'][names[1]]['digest']==row['source_sip_sha256'],'source/packaged SYS Authenticode digest differs')
    tool=ROOT/'.deps/windows-tools/sysroot/usr/bin/osslsigncode'; when=datetime(2017,3,1,20,tzinfo=timezone.utc)
    checks=[]
    with tempfile.TemporaryDirectory(prefix='verify-',dir=HERE) as td:
        work=Path(td); pem=work/'release.pem'; image=work/'MochaSdio.sys'; catalog=work/'MochaSdio.cat'
        pem.write_bytes(x509.load_der_x509_certificate(cer).public_bytes(Encoding.PEM)); image.write_bytes(members[names[1]]); catalog.write_bytes(cat)
        base=[tool,'verify','-ignore-cdp','-CAfile',pem,'-time',str(int(when.timestamp())),'-require-leaf-hash','SHA256:'+leaf]
        for label,args in [('embedded SYS',['-in',image]),('signed CAT',['-in',catalog]),('cataloged SYS',['-catalog',catalog,'-in',image])]:
            r=subprocess.run(base+args,cwd=work,text=True,capture_output=True)
            if r.returncode: raise RuntimeError(f'{label}: osslsigncode exited {r.returncode}: '+(r.stdout+r.stderr)[-1800:])
            checks.append(label)
    return {'verified_at':when.isoformat(),'trust':'packaged local-development leaf only; no system trust or revocation check',
            'verifier':subprocess.check_output([tool,'--version'],text=True).splitlines()[0], 'verifier_sha256':digest(tool.read_bytes()),
            'leaf_sha256':leaf,'checks':checks,'catalog':proof}


def load():
    raw = ZIP.read_bytes()
    need(digest(raw)==ZIP_SHA,'original ZIP SHA-256 mismatch')
    with ZipFile(BytesIO(raw)) as z:
        names = z.namelist()
        need(len(names)==len({n.casefold() for n in names}) and z.testzip() is None,'duplicate ZIP member or CRC failure')
        data = {n:z.read(n) for n in names}
    manifest = json.loads(data['UPDATE.json']); approval = json.loads(data['APPROVAL.json'])
    need(digest(data['APPROVAL.json'])==manifest['approval_sha256'],'approval digest')
    for pair in manifest['packages']:
        for key,folder in [('new','drivers'),('old','rollback')]:
            package = pair[key]
            for n,h in package['files'].items():
                name = f"{folder}/{package['role']}/{n}"
                need(digest(data[name])==h,'package manifest SHA-256: '+name)
    f2, = [e['new'] for e in manifest['packages'] if e['new']['role']=='f2']
    need(f2['hardware_id']==HARDWARE and f2['driver_ver']==VERSION and f2['files']['MochaSdio.sys']==SYS_SHA,'F2 manifest identity')
    inf = data['drivers/f2/MochaSdio.inf'].decode('utf-16').splitlines()
    need('DriverVer='+VERSION in inf and '%F2%=Probe,'+HARDWARE in inf and 'KmdfLibraryVersion=1.21' in inf,'candidate INF')
    sources = {}
    for n in ('driver.c','wire.c','wire.h','sdbus_ops.c','sdbus_ops.h','probe_abi.h','fullmac.h','chip.h'):
        key = 'source/wifi/'+n
        sources[key] = digest((ROOT/'wifi'/n).read_bytes())
        need(approval['evidence'][key]==sources[key], 'workspace source differs from approved '+key)
    image = data[MEMBER]
    need(digest(image)==SYS_SHA, 'signed F2 SYS SHA-256 mismatch')
    pe = pefile.PE(data=image)
    opt = pe.OPTIONAL_HEADER
    need((pe.FILE_HEADER.Machine,opt.Magic,opt.Subsystem,opt.AddressOfEntryPoint&1)==(0x1c4,0x10b,1,1),'not native ARMNT Thumb PE32')
    sig = opt.DATA_DIRECTORY[4]; off,size=sig.VirtualAddress,sig.Size
    need(off and size>=8 and off+size<=len(image),'PE certificate bounds')
    length,revision,kind = struct.unpack_from('<IHH',image,off)
    need(8<length<=size and revision==0x200 and kind==2,'missing embedded PKCS#7')
    return pe, {'zip':ZIP.relative_to(ROOT).as_posix(),'zip_bytes':len(raw),'zip_sha256':digest(raw),
                'zip_member_count':len(names),'zip_crc_checked':True,'archive_members_sha256':{n:digest(data[n]) for n in names},
                'executed_member':MEMBER,'executed_sys_bytes':len(image),'executed_sys_sha256':digest(image),
                'driver_version':VERSION,'hardware_id':HARDWARE,'embedded_certificate_directory_bytes':size,
                'f2_signature_verification':verify_f2(data,image[off+8:off+length],next(e for e in manifest['packages'] if e['new']['role']=='f2')),'approved_sources_sha256':sources,
                'image_base':hex(opt.ImageBase),'entrypoint_rva':hex(opt.AddressOfEntryPoint),'machine':'ARMNT/PE32/Thumb'}
