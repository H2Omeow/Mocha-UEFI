#!/usr/bin/env python3
"""Make two deterministic, allowlisted ZIPs; never package proprietary SDK or operating-system files."""
import argparse
import hashlib
from io import BytesIO
from pathlib import Path
import zipfile

HERE = Path(__file__).resolve().parent
USER = 'DisplayPath-15035-arm32.zip'
SOURCE = 'DisplayPath-15035-arm32-source.zip'
PAYLOAD = ('DisplayPath.exe', 'Run-DisplayPath.cmd', 'README-zh-CN.txt')
DEVELOPMENT = ('README.md', 'probe.c', 'build.py', 'verify_exports.py', 'replay.py', 'release.py',
               'build-report.json', 'exports-15035.json', 'arm-replay.json')


def archive(files):
    output=BytesIO()
    with zipfile.ZipFile(output,'w',compression=zipfile.ZIP_STORED) as z:
        for name in sorted(files):
            item=zipfile.ZipInfo(name,date_time=(1980,1,1,0,0,0))
            item.create_system=0; item.external_attr=0x20
            z.writestr(item,files[name])
    data=output.getvalue()
    with zipfile.ZipFile(BytesIO(data)) as z:
        if z.namelist()!=sorted(files) or z.testzip() or any(z.read(n)!=b for n,b in files.items()):
            raise ValueError('ZIP member differs')
    return data


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--emit',action='store_true',help='write ZIPs and hashes; default compares them if already present')
    args=ap.parse_args()
    payload={n:(HERE/n).read_bytes() for n in PAYLOAD}
    if not payload['README-zh-CN.txt'].startswith(b'\xef\xbb\xbf') or b'\n' in payload['Run-DisplayPath.cmd'].replace(b'\r\n',b''):
        raise ValueError('unexpected BOM/newline convention')
    files={**payload,**{n:(HERE/n).read_bytes() for n in DEVELOPMENT}}
    artifacts={USER:archive(payload),SOURCE:archive(files)}
    hashes={**artifacts,'DisplayPath.exe':payload['DisplayPath.exe'],'arm-replay.json':files['arm-replay.json']}
    sums=''.join(hashlib.sha256(data).hexdigest()+'  '+name+'\n' for name,data in sorted(hashes.items()))
    artifacts['SHA256SUMS']=sums.encode('ascii')
    for name,data in artifacts.items():
        if args.emit:
            (HERE/name).write_bytes(data)
        elif (HERE/name).read_bytes()!=data:
            raise ValueError('archive or SHA list differs: '+name)
    print(sums,end='')


if __name__=='__main__': main()
