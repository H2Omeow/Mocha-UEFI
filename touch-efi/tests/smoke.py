#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0+
"""Build and check an isolated ARM32 Mocha or QEMU overlay from prepared sources."""
import argparse
import gzip
import hashlib
import os
import selectors
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
OVERLAY = HERE.parent
PROJECT = OVERLAY.parent
DEPS = PROJECT / '.deps'
PREFIX = os.environ.get('CROSS_COMPILE', 'arm-linux-gnueabihf-')
JOBS = str(min(8, os.cpu_count() or 1))
# ARM virt /flash@0 reg describes two 64 MiB banks. -bios loads bank 0.
QEMU_BIOS_CAPACITY = 0x04000000
# Raw link-only images must also fit within the board's recorded download limit.
# The RAM-boot packager checks the actual Android header, DTB, media and padding.
MOCHA_DOWNLOAD_CAPACITY = 645_922_816


def env_for_build():
    system = DEPS / 'sysroot/usr'
    acpi = DEPS / 'acpica/usr'
    env = os.environ.copy()
    if (system / 'share/swig4.0/swig.swg').is_file():
        env['SWIG_LIB'] = str(system / 'share/swig4.0')
    for key, paths in [('PATH', [system / 'bin', acpi / 'bin']),
                       ('LD_LIBRARY_PATH', [system / 'lib/x86_64-linux-gnu']),
                       ('PYTHONPATH', [system / 'lib/python3/dist-packages'])]:
        env[key] = os.pathsep.join([str(p) for p in paths if p.is_dir()]
                                   + ([env[key]] if env.get(key) else []))
    return env


def check_size(image, capacity):
    size = image.stat().st_size
    if not 0 < size <= capacity:
        raise RuntimeError(f'{image.name} has {size} bytes, expected 1..{capacity}')
    print(f'PASS {image.name} {size}/{capacity} bytes', flush=True)


def qemu_test(out, expected):
    check_size(out / 'u-boot.bin', QEMU_BIOS_CAPACITY)
    qroot = DEPS / 'qemu/sysroot/usr'
    bundled = qroot / 'bin/qemu-system-arm'
    cmd = [str(bundled) if bundled.is_file() else 'qemu-system-arm']
    env = os.environ.copy()
    if bundled.is_file():
        env['LD_LIBRARY_PATH'] = str(qroot / 'lib/x86_64-linux-gnu')
        cmd += ['-L', qroot / 'share/qemu']
    cmd += ['-machine', 'virt,gic-version=2', '-cpu', 'cortex-a15', '-smp', '1', '-m', '512M',
            '-nodefaults', '-nographic', '-monitor', 'none', '-serial', 'stdio', '-nic', 'none',
            '-no-reboot', '-bios', out / 'u-boot.bin']
    output = bytearray()
    with subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          stdin=subprocess.DEVNULL, env=env, cwd=out) as process:
        try:
            with selectors.DefaultSelector() as selector:
                selector.register(process.stdout, selectors.EVENT_READ)
                deadline = time.monotonic() + 30
                while time.monotonic() < deadline and selector.select(deadline - time.monotonic()):
                    data = os.read(process.stdout.fileno(), 8192)
                    if not data:
                        break
                    output.extend(data)
                    if expected in output or b'RT-APP FAIL' in output:
                        break
        finally:
            process.terminate()
            try:
                process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
    print(output.decode(errors='replace'), flush=True)
    if expected not in output or b'RT-APP FAIL' in output:
        raise RuntimeError('ARM32 QEMU did not report the expected EFI test pass')


def default_board(source):
    """Compare the actual default image before and after staging the disabled overlay."""
    env = env_for_build()
    env['SOURCE_DATE_EPOCH'] = '1700000000'
    with tempfile.TemporaryDirectory(prefix='touch-default-') as folder:
        work = Path(folder)
        src, out = work / 'src', work / 'out'
        shutil.copytree(source, src, symlinks=True)
        out.mkdir()
        mk = ['make', '-s', '-j' + JOBS, '-C', src, 'O=' + str(out), 'CROSS_COMPILE=' + PREFIX]
        run = lambda args: subprocess.run(args, env=env, cwd=work, check=True)
        run(mk + ['mocha_defconfig'])
        # This default test needs no capsule generation host binary.
        run([src / 'scripts/kconfig/merge_config.sh', '-m', '-O', out, out / '.config',
             PROJECT / 'uefi.config', PROJECT / 'mocha-chainload.config'])
        run(mk + ['olddefconfig'])
        run(mk + ['u-boot-dtb.bin'])
        image = out / 'u-boot-dtb.bin'
        before = hashlib.sha256(image.read_bytes()).hexdigest()
        run([sys.executable, OVERLAY / 'apply.py', '--tree', src, '--profile', 'board'])
        run(mk + ['olddefconfig'])
        if 'CONFIG_MOCHA_TOUCH=y' in (out / '.config').read_text().splitlines():
            raise RuntimeError('default board config unexpectedly selected the digitizer')
        run(mk + ['u-boot-dtb.bin'])
        check_size(image, MOCHA_DOWNLOAD_CAPACITY)
        after = hashlib.sha256(image.read_bytes()).hexdigest()
        if before != after:
            raise RuntimeError(f'disabled overlay changed default image {before} -> {after}')
        print(f'PASS default Mocha firmware byte-identical sha256={after}', flush=True)


def smoke(source, profile):
    env = env_for_build()
    with tempfile.TemporaryDirectory(prefix='touch-efi-') as work:
        work = Path(work)
        src, out = work / 'src', work / 'out'
        shutil.copytree(source, src, symlinks=True)
        out.mkdir()
        subprocess.run([sys.executable, OVERLAY / 'apply.py', '--tree', src, '--profile', profile], check=True)
        mk = ['make', '-s', '-j' + JOBS, '-C', src, 'O=' + str(out), 'CROSS_COMPILE=' + PREFIX]
        calls = lambda args: subprocess.run(args, env=env, cwd=work, check=True)
        fragments = [PROJECT / 'uefi.config']
        if profile == 'qemu':
            shutil.copyfile(HERE / 'alias.c', src / 'lib/efi_loader/helloworld.c')
            fragment = work / 'alias.config'
            fragment.write_text('# CONFIG_ARMV7_LPAE is not set\n# CONFIG_EFI_GRUB_ARM32_WORKAROUND is not set\n'
                                'CONFIG_BOOTDELAY=-2\nCONFIG_BOOTCOMMAND="bootefi hello ${fdtcontroladdr}"\n')
            fragments += [PROJECT / 'qemu-arm.config', fragment, OVERLAY / 'configs/qemu-fixture.config',
                          OVERLAY / 'configs/qemu-mmio-smoke.config']
            mk += ['KCFLAGS=-DCFG_PRAM=0x38400']
            calls(mk + ['qemu_arm_defconfig'])
            product = 'u-boot.bin'
        else:
            fragments += [PROJECT / 'mocha-chainload.config', PROJECT / 'winprobe.config',
                          PROJECT / 'winprobe-acpi-fb32-runtime-fb.config', OVERLAY / 'configs/board.config']
            for name in ('mocha_winprobe.c', 'mocha_winacpi.c', 'mocha_winacpi.h'):
                shutil.copyfile(PROJECT / name, src / 'cmd' / name)
            (out / 'cmd').mkdir()
            # Link-only test payload. Never boot or publish this board image.
            (out / 'cmd/mocha_winprobe_disk.gz').write_bytes(gzip.compress(bytes(512), mtime=0))
            calls(mk + ['mocha_defconfig'])
            product = 'u-boot-dtb.bin'
        calls([src / 'scripts/kconfig/merge_config.sh', '-m', '-O', out, out / '.config', *fragments])
        calls(mk + ['olddefconfig'])
        symbol = f'CONFIG_MOCHA_TOUCH_{profile.upper()}=y'
        if symbol not in (out / '.config').read_text().splitlines():
            raise RuntimeError(f'olddefconfig omitted {symbol}')
        calls(mk + [product])
        calls([sys.executable, HERE / 'audit.py', out])
        if profile == 'board':
            check_size(out / product, MOCHA_DOWNLOAD_CAPACITY)
            if subprocess.check_output(['fdtget', out / 'dts/dt.dtb', '/mocha-touch-firmware', 'compatible'], env=env).strip() != b'xiaomi,mocha-touch-firmware':
                raise RuntimeError('missing gated Mocha control tree node')
            print('PASS board firmware control tree', flush=True)
        else:
            qemu_test(out, b'RT-APP PASS aliased PL031 MTDG=3 and 40 MTCH reads with press/release')
            app = src / 'lib/efi_loader/helloworld.c'
            for mode, expected in (
                ('OMIT_TOUCH_MMIO', b'RT-APP PASS omitted PL031 MTDG=4, state unavailable, ordinary variables intact'),
                ('ZERO_TOUCH_VA', b'RT-APP PASS null PL031 VA MTSN reg=8 verified=0, ordinary variables intact'),
            ):
                app.write_text(f'#define {mode}\n' + (HERE / 'alias.c').read_text())
                calls(mk + [product])
                qemu_test(out, expected)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('profile', choices=['board', 'qemu', 'default'])
    parser.add_argument('--source', type=Path, default=PROJECT / 'build/u-boot-src')
    args = parser.parse_args()
    if args.profile == 'default':
        default_board(args.source.resolve())
    else:
        smoke(args.source.resolve(), args.profile)
