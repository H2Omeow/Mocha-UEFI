#!/usr/bin/env python3
"""Reconstruct R6 RAM byte-for-byte, then change only its board ACPI owner."""
import importlib.util
import json
import os
from pathlib import Path
import shutil
import struct
import sys

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT/'windows-desktop/avwifi-board'))
import build_board as av
import check_r6
from build_board import fw
from build_sd_diagnostic import require, sha
from board_namespace import body
from release_inputs import release_source

R6 = fw.RELEASE_ROOTS[6]
PE = R6/'pe-firmware'
REF = R6/'board/mocha-pe-r6.img'
RAM_SHA = 'b89e6d015c1087e8614abe8317c105366a0b28f9cad2b7dca8bdb24157bb62fa'
PINS = {'firmware-prefix.bin':'af633b6e9a016c11b4edd82e0fd5c2994b239150efe0e9f5a0f93b060f6d271f',
        'firmware-suffix.bin':'56784c1d54d45048cb5293b0eb594b58f8aa5cdbcfff9ad1269dd5b72bfc5d70',
        'installed-dsdt.aml':'571833514514882eda18873a82b2971ed7374236c9a122760c52427bf7c59c69',
        'board-touch.aml':'d39d4d7ed29412e0994e4d780008345e101344c372a922606746f3d01299cd23',
        'board-touch.dtb':'319a56983e1e3a3f7d1847f199becb19c38a8e78bbfda9d8d620032c69949063',
        'layout.json':'9fc41db64c081b9a757f76393b3427ae04c1fb341a17ecff2a10ce255be25863'}


def module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    item = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(item)
    return item


def pe_body(table, original):
    a = body(table, b'DSDT')
    desktop = original.replace(b'XCID', b'_CID')
    require(original.count(b'XCID') == 1 and a.startswith(desktop), 'Desktop lacks exact R6 PE prefix')
    return av.dsdt(table, original + a[len(desktop):])


def build(work, out):
    require(sha(REF) == RAM_SHA and all(sha(PE/name) == pin for name, pin in PINS.items()), 'Frozen R6 PE changed')
    require(sha(fw.OBJECTS/'sd-windows.o') == fw.CARD_SHA and sha(fw.BASE/'mocha-sdmmc3.dtb') == fw.DTB_SHA,
            'Input SD controller policy changed')
    desktop = check_r6.firmware()
    oem = module('mocha_oem_evidence', av.WIFI/'oem_board.py').inspect()
    inputs, wrap, base = fw.inputs_for(work, 'winpe')
    require(fw.digest(base) == fw.BOARD_DSDT_SHA and not wrap, 'Wrong RAM recipe')
    touch = fw.compile_namespace(work, inputs, base, 'winpe', True)
    require(touch == (PE/'board-touch.aml').read_bytes(), 'Frozen RAM base AML differs')
    dt, staged = fw.compile_efi(work, inputs)
    stage_hash = release_source(6, staged)
    require(sha(dt) == PINS['board-touch.dtb'], 'Frozen R6 DT differs')
    controls = fw.link(work, inputs, 'control', wrap)
    exterior = fw.package_parts(REF, work/'control.bin', controls, dt, 'winpe')
    require(all(data == (PE/name).read_bytes() for name, data in zip(('firmware-prefix.bin','firmware-suffix.bin'), exterior)),
            'Reconstructed R6 is not byte-exact')
    with REF.open('rb') as f:
        require(f.read(len(exterior[0])) == exterior[0], 'R6 image prefix mismatch')
        f.seek(fw.DISK_SIZE, os.SEEK_CUR)
        require(f.read() == exterior[1], 'R6 image suffix mismatch')
    print('Identical to the original RAM R6 prefix, suffix, DT and board AML.', flush=True)
    for name in ('control.elf','control.bin'):
        path = work/name
        require(path.parent.resolve() == work and work.is_relative_to('/dev/shm') and not path.is_symlink(), 'Unsafe control cleanup')
        path.unlink()

    desktop_tables = av.prepare_namespace(work, inputs, base)
    original = body(touch, b'DSDT')
    tables = [pe_body(t, original) for t in desktop_tables]
    for i, name in enumerate(('dsdt-no-wifi.aml', 'dsdt.aml')):
        factory = (R6/'desktop'/name).read_bytes()
        require(sha(R6/'desktop'/name) == av.TF_TABLES[name] and desktop_tables[i][36:] == factory[36:], 'Desktop reference mismatch')
        changed = [j for j, (u,v) in enumerate(zip(factory[36:], tables[i][36:])) if u != v]
        require(changed == [original.index(b'XCID')], 'Unapproved PE vs desktop body change')
        (work/name).write_bytes(tables[i])
    source = (work/'avwifi-acpi.c').read_text()
    source = av.replace_once(source, ','.join(map(hex, desktop_tables[1][36:])), ','.join(map(hex, tables[1][36:])))
    source = av.replace_once(source, '#include "mocha_wifi.h"', '#include "mocha_wifi.h"\n#include "board_guard.h"')
    old = ('if (!ofnode_device_is_compatible(root, "xiaomi,mocha") &&\n'
           '\t    !ofnode_device_is_compatible(root, "linux,dummy-virt"))')
    source = av.replace_once(source, old, 'if (!mocha_av_board_matches(root))')
    source = av.replace_once(source, 'WINPROBE unsupported GICv2 or architected timers in FDT',
                             'MOCHA AV PE: unsupported board, panel, GICv2 or timer')
    (work/'ram-av-acpi.c').write_text(source)
    flags = tuple('-I'+str(p) for p in (av.WIFI, HERE, work/'src'/fw.EFI)) + ('-Werror',)
    fw.compile_object('common/.main.o.cmd', work/'ram-av-acpi.c', work/'acpi.o', flags)
    (work/'SDC3.aml').write_bytes(tables[1])
    symbols = fw.link(work, inputs, 'firmware', wrap)
    (work/'u-boot').symlink_to(work/'firmware.elf')
    binary = work/'firmware.bin'
    p, s = fw.package_parts(REF, binary, symbols, dt, 'winpe')
    layout = dict(format='mocha-winpe-touch-parts-v1', page_bytes=fw.PAGE, disk_offset=len(p), disk_bytes=fw.DISK_SIZE,
                  suffix_offset=len(p)+fw.DISK_SIZE, suffix_bytes=len(s), prefix_sha256=fw.digest(p), suffix_sha256=fw.digest(s),
                  image_bytes=len(p)+fw.DISK_SIZE+len(s))
    (out/'firmware-prefix.bin').write_bytes(p)
    (out/'firmware-suffix.bin').write_bytes(s)
    fw.write_json(out/'layout.json', layout)
    dt_offset = fw.PAGE+binary.stat().st_size
    require(s[dt_offset-layout['suffix_offset']:].startswith(dt.read_bytes()), 'Packaged FDT differs')
    aml_offset = fw.PAGE + symbols['cpu_aml']-symbols['_start']
    require(all(p[aml_offset:aml_offset+len(t)-36] == t[36:] for t in tables), 'Linked tables differ')
    for src,dest in ((dt,'board-touch.dtb'), (work/'ram-av-acpi.c','ram-av-acpi.c')):
        shutil.copyfile(src, out/dest)
    published_inputs=[]
    for x in inputs:
        path=(fw.BOARD/x).resolve()
        published_inputs.append(dict(path=('$WORK/'+str(path.relative_to(work))) if path.is_relative_to(work) else str(path.relative_to(ROOT)),
                                     bytes=path.stat().st_size, sha256=sha(path)))
    fw.write_json(out/'link-inputs.json', published_inputs)
    report = dict(reference_ram_sha256=RAM_SHA, reference_parts_sha256=PINS, byte_identical_control=True,
                  comparison='Both R6 RAM exteriors reproduced before applying the AV changes.',
                  desktop_reference=desktop, oem_board=oem, touch_source_sha256=staged, touch_source_list_sha256=stage_hash,
                  board_dtb_sha256=sha(dt), sd_policy_sha256=fw.CARD_SHA, wifi_source_sha256=sha(av.WIFI/'mocha_wifi.c'),
                  dtb_offset=dt_offset, aml_body_offset=aml_offset, symbols=fw.record_symbols(work, out, binary, symbols),
                  layout=layout, bounds={k:hex(symbols[k]) for k in ('_start','winprobe_early_stack_top','diagnostic_media',
                  'diagnostic_media_end','__image_copy_end','_end','__bss_end')},
                  max_download=fw.FASTBOOT_MAX_DOWNLOAD, reserved_ram_start='0xf1f00000',
                  hardware_tested=False, windows_boot_tested=False, qemu_executed=False)
    fw.write_json(out/'verification.json', report)
    print('Candidate ARM32 parts linked; acceptance pending.', flush=True)


if __name__ == '__main__':
    work, out = (Path(p).resolve() for p in sys.argv[1:])
    require(work.is_relative_to('/dev/shm') and out.is_relative_to(work), 'Private tmpfs work required')
    build(work, out)
