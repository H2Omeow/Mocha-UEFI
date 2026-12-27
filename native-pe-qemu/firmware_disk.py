#!/usr/bin/python3
"""Build the QEMU-only, external-ESP firmware in an isolated Kbuild directory."""
from pathlib import Path
import os
import shutil
import subprocess
import tempfile

from build import CROSS, HERE, QCONFIG, UBOOT


def compile_firmware(output, log):
    with tempfile.TemporaryDirectory(prefix='qemu-pe-firmware-') as temporary:
        work = Path(temporary)
        source = work/'src'
        (source/'cmd').mkdir(parents=True)
        for directory in (Path('.'), Path('cmd')):
            for path in (UBOOT/directory).iterdir():
                relative = directory/path.name
                if relative == Path('cmd'):
                    continue
                target = HERE/'efi_disk.c' if relative == Path('cmd/mocha_winprobe.c') else path
                (source/relative).symlink_to(target)
        obj = work/'obj'
        (obj/'cmd').mkdir(parents=True)
        (obj/'cmd/mocha_winprobe_disk.gz').touch()
        shutil.copyfile(QCONFIG,obj/'.config')
        env = dict(os.environ, PATH=f'{CROSS}/bin:'+os.environ['PATH'],
                   LD_LIBRARY_PATH=f'{CROSS}/lib/x86_64-linux-gnu:{CROSS}/lib',SWIG_LIB=str(CROSS/'share/swig4.0'),
                   PYTHONPATH=str(CROSS/'lib/python3/dist-packages'),PYTHONDONTWRITEBYTECODE='1',
                   LC_ALL='C',TZ='UTC',SOURCE_DATE_EPOCH='1536971574')
        make = ['make','-C',str(source),'O='+str(obj),'CROSS_COMPILE='+str(CROSS/'bin/arm-linux-gnueabihf-')]
        with log.open('x') as stream:
            for args in (['olddefconfig'],['-j6','KCFLAGS=-DCFG_PRAM=0x38400','u-boot.bin']):
                subprocess.run(make+args,env=env,stdout=stream,stderr=subprocess.STDOUT,check=True)
        with (obj/'u-boot.bin').open('rb') as src, output.open('xb') as dest:
            shutil.copyfileobj(src,dest)
