"""Scratch only: the project's QEMU once more, with one repair: a saved machine keeps the secure bank of the 32-bit system registers.
Stock 8.2 adds the non-secure mark to every AArch32 register id on the way back (right for KVM, wrong for TCG with secure=on)."""
import importlib.util, subprocess, sys, tempfile
from pathlib import Path
sys.dont_write_bytecode = True
P = Path('<workspace>/mocha-uefi'); O = Path(__file__).resolve().parent
def load(name, path):
    s = importlib.util.spec_from_file_location(name, path); m = importlib.util.module_from_spec(s); s.loader.exec_module(m); return m
b = load('build_qemu', P / 'triad-r7/qemu-halext-timer/build_qemu.py'); rt8 = load('rt8_build', b.RT8 / 'build.py'); rt8.check_source_archives()
config = rt8.DEVICE_CONFIG + ('USB_STORAGE_CLASSIC', 'SCSI')
with tempfile.TemporaryDirectory(prefix='mocha-wifi-qemu-', dir='/var/tmp') as tmp:
    work = Path(tmp); src, obj = work / 'source', work / 'obj'; obj.mkdir(); patch = O / 'virt.patch'
    with (O / 'build.log').open('w', buffering=1) as log:
        def run(argv, cwd): print('+', *argv, file=log, flush=True); subprocess.run(argv, cwd=cwd, stdout=log, stderr=subprocess.STDOUT, check=True)
        run(['dpkg-source', '--no-check', '-x', rt8.DSC, src], work); run(['patch', '-p1', '--fuzz=0', '-i', rt8.PMU_PATCH], src)
        rt8.write_patch(src, patch); run(['patch', '-p1', '--fuzz=0', '-i', patch], src)
        h = src / 'target/arm/helper.c'; t = h.read_text(); assert t.count(b.KNOB_OLD) == 1; h.write_text(t.replace(b.KNOB_OLD, b.KNOB_NEW))
        h = src / 'target/arm/cpregs.h'; t = h.read_text(); a = 'cpregid |= 1 << CP_REG_NS_SHIFT;'; assert t.count(a) == 1, t.count(a); h.write_text(t.replace(a, '/* TCG: the id says itself which bank it is */'))
        (src / 'configs/devices/arm-softmmu/full-system.mak').write_text(''.join(f'CONFIG_{n}=y\n' for n in config))
        run([src / 'configure', '--target-list=arm-softmmu', '--python=/usr/bin/python3', '--without-default-features', '--without-default-devices', '--with-devices-arm=full-system', '--enable-tcg',
             '--enable-fdt=system', '--enable-pixman', '--enable-vnc', '--disable-debug-info', '--disable-docs', '--disable-werror', '--disable-tools', '--disable-guest-agent', '--disable-install-blobs', '--disable-download'], obj)
        run(['ninja', '-j', sys.argv[1] if len(sys.argv) > 1 else '8', 'qemu-system-arm'], obj)
        run(['install', '-s', '-m', '0755', obj / 'qemu-system-arm', O / 'qemu-system-arm'], work)
print('built', (O / 'qemu-system-arm').stat().st_size)
