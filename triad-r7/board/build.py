#!/usr/bin/env python3
"""Build only the R7 Mocha RAM firmware exterior. No disk or Windows payload."""
import argparse
import os
from pathlib import Path
import sys
import tempfile

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / 'windows-desktop/touch-board'))
import build_r7_pe as r7
import build_firmware as fw
from board_namespace import body, IASL, join
from build_sd_diagnostic import require, run, sha, compile_object

GUARD = ROOT / 'av-pe-r6/board/board_guard.h'
AUD0 = ROOT / 'audio-speaker/AUD0.asl'
R6_TABLE = ROOT / 'build/windows-touch-15035-0.2.1.0-r6/desktop/dsdt-no-wifi.aml'
PUBLISHER = ROOT / 'mocha_winacpi.c'
PINS = {
    PUBLISHER: '1f5df59c5365b2374365b14504edb3386fc9860efcf4763b6f04757fc2709985',
    AUD0: 'b57791b68e8f5148c2f7a108f17d15ecccfd275f9be4e17174a531974acd406b',
    GUARD: 'a9d1df42f2ed49b3d6e15c0f90aaebfcf19fd98bfb615d78c66d463e62e2fcce',
    r7.AP_ENTRY: 'd88d0361df5f324da1489e530f390bfd2941562987883d63a2530295dad19699',
    r7.PARKING_V1: '14542e4abb3ad8e393b2231edb001e6dd3d01940dbf327ff49028abc91eeac8a',
    R6_TABLE: '1b46b15b22976faec878dc1e363ac159f10befc387f52024ec853663486ecca2',
    fw.OBJECTS / 'sd-windows.o': fw.CARD_SHA, fw.BASE / 'mocha-sdmmc3.dtb': fw.DTB_SHA,
    r7.R6_PE: r7.R6_PE_SHA,
}
CTRL_SOURCE = '0e0a28361988ff6bf5909d5bf05aaa152b3cbd7b613dcfea644a674be64f6791'
CTRL_DTB = '319a56983e1e3a3f7d1847f199becb19c38a8e78bbfda9d8d620032c69949063'
CTRL_PREFIX = '787ccfec8c520c02e067e87c88c7f4012fcd78e7fc653350d4a05144db7a83f3'
CTRL_SUFFIX = 'f6b849b5dbcafea5423fc3e9e52d1373b2dc359bae92401e644779aed599d9de'
CTRL_LINK = '64883d06a8b6c3efb72c6429d72243f27bcd62ea16999ae498af48897fd961c1'
CTRL_NM = '26090960526000e1b42b1be0b370d351f6b0c2d0ac3609914d3aa2fb1daa56fd'


def once(s, old, new):
    require(s.count(old) == 1, 'Expected one source anchor: ' + old[:64])
    return s.replace(old, new)


def overlay(original, base, audio):
    def decl(aml):
        return 'static const u8 cpu_aml[] = {\n' + ','.join(map(hex, aml)) + '\n};'
    s = once(original, decl(base), decl(base + audio))
    s = once(s, '#include "mocha_winacpi.h"', '#include "mocha_winacpi.h"\n#include "board_guard.h"')
    return once(s, 'if (!ofnode_device_is_compatible(root, "xiaomi,mocha") &&\n'
                '\t    !ofnode_device_is_compatible(root, "linux,dummy-virt"))',
                'if (!mocha_av_board_matches(root))')


def build(work, out):
    for path, pin in PINS.items():
        require(sha(path) == pin, 'Pinned input changed: ' + str(path))
    inputs, wrap, sd = fw.inputs_for(work, 'winpe')
    require(not wrap and inputs.count(str(work / 'acpi.o')) == 1, 'Unexpected RAM link')
    baseline = join(work, sd, 'winpe', True, publisher=PUBLISHER)
    plain = work / 'board-namespace.c'
    require(sha(plain) == CTRL_SOURCE, 'Not the corrected R7 control publisher')
    base = body(baseline, b'DSDT')
    gpu, extra, _ = r7.verify_tables(work, base)
    compile_object('common/.main.o.cmd', plain, work / 'acpi.o', r7.R7_FLAGS)
    for name, source in [('ap_entry', r7.AP_ENTRY), ('parking_v1', r7.PARKING_V1)]:
        compile_object('arch/arm/lib/.crt0.o.cmd', source, work / (name + '.o'))
    inputs[-2:-2] = [str(work / 'ap_entry.o'), str(work / 'parking_v1.o')]
    dtb, staged = fw.compile_efi(work, inputs)
    require(sha(dtb) == CTRL_DTB, 'Board DT changed')
    control = fw.link(work, inputs, 'control', wrap)
    old = fw.package_parts(r7.R6_PE, work / 'control.bin', control, dtb, 'winpe')
    require([fw.digest(x) for x in old] == [CTRL_PREFIX, CTRL_SUFFIX] and
            sha(work / 'control.bin') == CTRL_LINK, 'Control relink differs from corrected R7')
    nm = fw.USR / 'bin/arm-linux-gnueabihf-nm'
    plain_nm = run([nm, '-n', '--defined-only', work / 'control.elf'])
    require(fw.digest(plain_nm.encode()) == CTRL_NM, 'Control symbol map mismatch')
    print('Corrected R7 control binary, symbol map and both exteriors reproduced.', flush=True)

    run([IASL, '-we', '-p', work / 'speaker', AUD0])
    audio = body((work / 'speaker.aml').read_bytes(), b'SSDT')
    factory = body(R6_TABLE.read_bytes(), b'DSDT')
    require(base.count(b'XCID') == 1 and factory == base.replace(b'XCID', b'_CID') + audio,
            'AUD0 not exactly the trailing scope in frozen R6 no-radio DSDT')
    combined = work / 'triad-acpi.c'
    combined.write_text(overlay(plain.read_text(), base, audio))
    flags = (*r7.R7_FLAGS, '-I' + str(GUARD.parent), '-I' + str(work / 'src' / fw.EFI), '-Werror')
    compile_object('common/.main.o.cmd', combined, work / 'triad-acpi.o', flags)
    inputs[inputs.index(str(work / 'acpi.o'))] = str(work / 'triad-acpi.o')
    sym = fw.link(work, inputs, 'firmware', wrap)
    prefix, suffix = fw.package_parts(r7.R6_PE, work / 'firmware.bin', sym, dtb, 'winpe')
    layout = dict(format='mocha-winpe-touch-parts-v1', page_bytes=fw.PAGE, disk_offset=len(prefix),
                  disk_bytes=fw.DISK_SIZE, suffix_offset=len(prefix) + fw.DISK_SIZE, suffix_bytes=len(suffix),
                  prefix_sha256=fw.digest(prefix), suffix_sha256=fw.digest(suffix),
                  image_bytes=len(prefix) + fw.DISK_SIZE + len(suffix))
    (out / 'firmware-prefix.bin').write_bytes(prefix)
    (out / 'firmware-suffix.bin').write_bytes(suffix)
    fw.write_json(out / 'layout.json', layout)
    (out / 'firmware.nm').write_text(run([nm, '-n', '--defined-only', work / 'firmware.elf']))
    from checks import validate
    proof = validate(work, out, plain, combined, control, sym, dtb, base, audio, gpu, extra,
                     R6_TABLE, GUARD, old, prefix, suffix, layout)
    proof.update(format='mocha-triad-r7-board-v1', build='RAM firmware parts only; no OS media',
                 control=dict(prefix=CTRL_PREFIX, suffix=CTRL_SUFFIX, binary=CTRL_LINK,
                              nm=CTRL_NM, generated_c=CTRL_SOURCE, dtb=CTRL_DTB),
                 inputs_sha256={str(k.relative_to(ROOT)): v for k, v in PINS.items()},
                 generated_c_sha256=sha(combined), linked_binary_sha256=sha(work / 'firmware.bin'),
                 linked_elf_sha256=sha(work / 'firmware.elf'), nm_sha256=sha(out / 'firmware.nm'),
                 wrapper_sha256={f:sha(HERE / f) for f in ('build.py', 'checks.py', 'host_gates.py', 'guard_checks.py')},
                 staged_touch_sha256=staged, layout=layout, hardware_tested=False, windows_boot_tested=False,
                 firmware_executed=False, runtime_cpu_count=None, acceleration_verified=False,
                 speaker_playback_verified=False)
    fw.write_json(out / 'verification.json', proof)
    (out / 'SHA256SUMS').write_text(''.join(sha(f) + '  ' + f.name + '\n' for f in sorted(out.iterdir())))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--out', type=Path, default=ROOT / 'build/windows-triad-r7/board', help='New directory only')
    p.add_argument('--keep-work', type=Path, help='Retain link intermediates in this new directory')
    args = p.parse_args()
    dest = args.out.absolute()
    require(not os.path.lexists(dest), 'Output exists: ' + str(dest))
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='mocha-triad-r7-', dir='/var/tmp') as scratch:
        work = args.keep_work.absolute() if args.keep_work else Path(scratch)
        if args.keep_work:
            work.mkdir(mode=0o700)
        with tempfile.TemporaryDirectory(prefix='.triad-stage-', dir=dest.parent) as stage:
            out = Path(stage) / 'board'
            out.mkdir()
            build(work, out)
            require(not os.path.lexists(dest), 'Output appeared during validation')
            out.rename(dest)
    print(dest)


if __name__ == '__main__':
    main()
