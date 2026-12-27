#!/usr/bin/python3
"""Rebuild the archived CPU control locally and replay the stock-media probe."""
import hashlib
import json
import os
from pathlib import Path
import signal
import subprocess
import tempfile
import time

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
SRC = ROOT / 'build/qemu-a15-pmu.YGTpUhRr'
DSC = SRC / 'qemu_8.2.2+ds-0ubuntu1.18.dsc'
PMU = ROOT / 'patches/qemu-8.2-arm-pmuv2-event-id.patch'
PAR = ROOT / 'build/par-audit.lscsbJzn/short-par.patch'
PINS = {
    DSC: '0c7baad16818c5cd29d5031dc8c88cc632f4f8bdb864e80c5c7df9db53a365f2',
    SRC / 'qemu_8.2.2+ds.orig.tar.xz': '5e692dd20950a819ff6550cd3974e00319a93f47c0a15f808c58df1a9e4d2478',
    SRC / 'qemu_8.2.2+ds-0ubuntu1.18.debian.tar.xz': '7f1993808bbe15fee04c13aeb8ab5bc4f011b0b3b3a15d511c19d8956b34dc48',
    PMU: '4495dbc74efd39265928a655ed8518aa92911351c93689fbe6528ac579a0ccf8',
    PAR: 'd2af4b059bc28445017a451b47ac8b5c005d86f8eaf9bf63cccfb553f5020f20',
}

def sha(p):
    with p.open('rb') as f:
        return hashlib.file_digest(f,'sha256').hexdigest()

def main():
    if not all(sha(p) == digest for p, digest in PINS.items()):
        raise ValueError('Build input hash mismatch')
    out = Path(tempfile.mkdtemp(prefix='cpu-control-', dir=HERE))
    print('Build evidence:', out, flush=True)
    started = time.monotonic()
    with tempfile.TemporaryDirectory(prefix='.build-',dir=HERE) as wd, (out/'build.log').open('w',buffering=1) as log:
        work = Path(wd)
        src, obj = work/'source', work/'obj'
        obj.mkdir()
        env = {**os.environ, 'TMPDIR':wd, 'HOME':wd, 'XDG_CACHE_HOME':wd, 'LC_ALL':'C', 'PYTHONDONTWRITEBYTECODE':'1'}
        def run(args, cwd=work, timeout=300):
            args=list(map(str,args)); print('+',*args,file=log,flush=True)
            with subprocess.Popen(args,cwd=cwd,env=env,stdout=log,stderr=subprocess.STDOUT,start_new_session=True) as proc:
                try:
                    rc=proc.wait(timeout=timeout)
                except subprocess.TimeoutExpired:
                    os.killpg(proc.pid,signal.SIGKILL); proc.wait(); raise
                if rc:
                    raise subprocess.CalledProcessError(rc,args)
        run(['dpkg-source','--no-check','-x',DSC,src])
        for patch in (PMU,PAR):
            run(['patch','-p1','--fuzz=0','-i',patch],src)
        cfg=src/'configs/devices/arm-softmmu/fresh-control.mak'
        cfg.write_text(chr(10).join(['CONFIG_ARM_VIRT=y','CONFIG_GENERIC_LOADER=y','CONFIG_BOCHS_DISPLAY=y','CONFIG_VIRTIO_PCI=y','CONFIG_VIRTIO_BLK=y','CONFIG_USB_EHCI_PCI=y','']))
        run([src/'configure','--target-list=arm-softmmu','--python=/usr/bin/python3','--without-default-features','--without-default-devices','--with-devices-arm=fresh-control','--enable-tcg','--enable-fdt=system','--enable-pixman','--disable-debug-info','--disable-docs','--disable-werror','--disable-tools','--disable-guest-agent','--disable-install-blobs','--disable-download'],obj)
        run(['ninja','-j6','qemu-system-arm'],obj,timeout=900)
        qemu=obj/'qemu-system-arm'
        record={'cpu_patches':{str(p.relative_to(ROOT)):v for p,v in PINS.items()},'config':cfg.read_text().splitlines(),'sha256_emulator':sha(qemu),'build_s':round(time.monotonic()-started,1)}
        (out/'model.json').write_text(json.dumps(record,indent=2)+chr(10))
        # The model stays private; no previously created guest image is accepted.
        import probe
        probe.probe(2048, qemu=qemu, cpu='cortex-a15', deadline=240)
    print('Build tree and temporary executable removed.',flush=True)

if __name__ == '__main__':
    main()
