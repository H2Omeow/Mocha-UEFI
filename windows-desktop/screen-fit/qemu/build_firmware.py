#!/usr/bin/python3 -B
"""U-Boot for QEMU only: build_fw.py's 'ctl' firmware, unchanged except the screen size. argv: OUT X Y  (firmware-1536x2048.bin 1536 2048)"""
import importlib.util, os, shutil, subprocess, sys, tempfile
from pathlib import Path
sys.dont_write_bytecode = True
LAB = Path(__file__).resolve().parents[3] / 'triad-r7/qemu-halext-timer'
spec = importlib.util.spec_from_file_location('build_fw', LAB / 'build_fw.py'); bf = importlib.util.module_from_spec(spec); spec.loader.exec_module(bf)
out, xs, ys = Path(sys.argv[1]), sys.argv[2], sys.argv[3]
with tempfile.TemporaryDirectory(prefix='fw-', dir=out.parent) as tmp:
    work = Path(tmp); old = work / 'old'; (old / 'firmware-usb').mkdir(parents=True)
    cfg = (bf.OLD / 'firmware-usb/.config').read_text()
    cfg = bf.once(bf.once(cfg, 'CONFIG_VIDEO_BOCHS_SIZE_X=1280\n', f'CONFIG_VIDEO_BOCHS_SIZE_X={xs}\n'), 'CONFIG_VIDEO_BOCHS_SIZE_Y=1024\n', f'CONFIG_VIDEO_BOCHS_SIZE_Y={ys}\n')
    cfg = bf.once(cfg, 'CONFIG_VIDEO_PCI_DEFAULT_FB_SIZE=0x800000\n', 'CONFIG_VIDEO_PCI_DEFAULT_FB_SIZE=0x1000000\n')
    (old / 'firmware-usb/.config').write_text(cfg)
    for n in ('usb_boot.c', 'firmware-src'): (old / n).symlink_to(bf.OLD / n)
    acpi = (bf.OLD / 'firmware-src/cmd/mocha_winacpi.c').read_text()
    bf.OLD, bf.HERE = old, work / 'here'; bf.HERE.mkdir()
    print(bf.build(work, 'ctl', acpi)); shutil.copyfile(work / 'here/fw-ctl/u-boot.bin', out); shutil.copyfile(work / 'here/logs/fw-ctl-build.log', str(out) + '.log')
