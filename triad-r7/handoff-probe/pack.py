#!/usr/bin/python3 -B
"""Pack the read-only handoff probe (README.md) on this host. Never touches a device or a card.

Run only after the owner has authorised packing in chat ("授权打包") for THIS image.

The image is an Android boot image like the desktop images that ran (boot header + raw link + its device tree
as the kernel section) with two sections those did not have:
  RAM disk     13 MiB of generated words (build.py ramdisk()); no Android content
  device tree  the stock recovery image's section, 84,648 bytes, with one descriptive string replaced by our
               marker (build.py probe_tree()). This is stock content inside the image; the owner was told.
Header: as the reference desktop header, plus the two sizes, the stock RAM disk address, the SHA-1 id the way the
stock image has it (checked here on the stock image), and the command line CMDLINE. The probe shows the first
androidboot.mode it finds, so "MHP MODE from-header" on the screen means that the boot loader passes on the
command line of the header.
Before packing, build.py's build() runs again and must equal receipt.json, and the published parts must equal
the fresh ones. After packing the file is read back and taken apart by a parser that does not share the packing
code; the image hash is not a held image (../EXPERIMENT-HOLDS.md) nor an earlier image.
On the board this image is an active AP-start experiment that starts the installed Windows, exactly as image
e0d66e76 (four CPUs, 1020 MHz, 1.94 GB, board reset at shutdown). New here: hprobe.c, which reads and prints.
--publish creates build/windows-triad-r7/tf-ap-desk4-hprobe-1 once; --verify repeats everything in scratch
and compares with the published image and its verification.json. MOCHA_TMP names another temporary directory.
"""
import argparse
import contextlib
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import struct
import sys
import tempfile

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
TRIAD = HERE.parent
ROOT = TRIAD.parent
OUT = ROOT / 'build/windows-triad-r7/tf-ap-desk4-hprobe-1'
NAME = 'mocha-tf-ap-desk4-hprobe-1.img'
FQDIR = TRIAD / 'cpu-freq-1020-2'
PINNED = {
    HERE / 'build.py': 'bd610003495b8fdf799a4194a522beb4b3ed19c3da23c9f00179d524f0ded5ce',
    HERE / 'hprobe.c': 'e485e3dae854d6502300982fce50767f458dffc34d6d41596a257ce6861dd0a6',
    HERE / 'receipt.json': '726ba550d87f2b5183345e6f92817cadc347173049b2346b7f9c088ef5eea4ae',
    FQDIR / 'build.py': '912591a99ba95aa46f47ed4292c54856f79a957200f0affcfcc7491dd3125eef',
    FQDIR / 'cpufreq.c': '14331a584c63f884b3a258ee8e20dd5eb530190cd56310ef9f39f3e2a163ac42',
    FQDIR / 'receipt.json': '8a664eea19834428b027955c2141945d1ac100efa0dfd2dd155f28a0bbf05ce3',
    TRIAD / 'mem-top-2/memtop.c': '8239df96b8efa38104c23607a69ed3da32a32bb1d1506fba9800742254c3c48d',
    TRIAD / 'mem-top-2/receipt.json': '9ce23f3ae9ecee940f8b1cca099b688301810af9bb47691d658efabff535d3aa',
    TRIAD / 'shutdown-reset/reset.c': '206c77e9efc8935d8e49420a14b359113daedc7edd0982a28cd105aea2a4ea76',
    TRIAD / 'shutdown-reset/receipt.json': 'b5874bc6d3f40d7afcbf4c5af0d52b995cd0e8903831942b9a81d61afd5ee5e3',
    TRIAD / 'cpu-ap-desk4/receipt.json': '4b75059abb8eea0c434c479959d03e6618fc42d4541b5495a77592fc4e444b2a',
    TRIAD / 'EXPERIMENT-HOLDS.md': 'e0f0b2567e7ac744abc382cc20c817c542fdb85f7905388c16ad4815b6011380',
}
BASELINE_IMAGE = 'e0d66e761545f0e574ddcbf373a26512e845e28fed1e1ac2c1d0005cd66b9f7a'
HELD = {'d99bde1c65a0ee6c12fe3a846c27fc406b0e19f13cd9271096fbe8025196919e',
        '443166a374c471af0ff0f60fa7c9b061aa3e3308fe1197839c624fe1ddc365fb'}
EARLIER = {'0f563f2dad7946652629aff42dff3908f2f041ed81ff35282bf21e65870096e3': 'baseline plus the boot menu, ran 12-22 13:01 and later',
           BASELINE_IMAGE: '1020 MHz, 4 CPUs, 1.94 GB, ran 12-22 01:41 and later',
           '97b78adf3cf5690f27a2fdf14946046edd8dce244b569b6cd69e45cdb9ea2767': 'top-of-RAM release version 2: 4 CPUs and 1.94 GB, ran 12-22 01:04',
           'c1e8ffde7ed7b69e549dba3bff12d22e9958d61fb05b3ba8d7b6308fdf128264': '1020 MHz on release version 1, never booted, superseded',
           '480597d4905f9a61ddaf41540ef295b62dbe70d88097f86e344d336b636e39b0': 'the read-only supply and clock probe, ran 12-21 23:17',
           '8337a01b7a4b223178ec4743631b98d49749adcaff9b37d9ac3c0022936de613': 'four CPUs, board reset, top-of-RAM release, ran 12-21 22:37',
           'b9475682318c882ca4dcb4841512e3fdff9eb3db9293cfee29e600695fce4cab': 'four CPUs and board reset, ran 12-21 19:14 and later',
           '3e8f5c7e5bdd7aeb92811a9d36a62da40ec067dc05a8a84d179368ee38183fd2': 'four-CPU desktop firmware, ran 12-21 17:36',
           'c56fa2f65b9c1478d840f90a4bb10f1b0240c88857c381c0bfdfe4e0a8d9947c': 'R6 desktop firmware (one CPU)',
           'f980543895c5d02653fce636310deec4ae6bd3937ff2feebc952afc85a502ee9': 'first desktop firmware',
           'd449f7109f570d54d76557357c2a8b518cdde951a507281a2eb0faf19fbccc3e': 'four-CPU RAM PE, ran 12-21 16:45',
           'a0b5958580b4d3e3a1a34e3aa09261859625eb7d9304b271fd5d885c4b849ab4': 'one CPU, Tegra timer, ran 12-21 00:15',
           '976cf5e65876b7c05099a902d304f4570aa40220d0d882bff5434c2e5c4c49fb': 'CPU1-3 test, ran 12-20 20:07'}
RD_ADDR = 0x11000000                             # the stock recovery header's value; ours had 0x12000000 with no RAM disk
CMDLINE = b'androidboot.mode=from-header'


def need(ok, message):
    if not ok:
        raise SystemExit('FAIL: ' + message)


def sha(path):
    with Path(path).open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def digest(data):
    return hashlib.sha256(data).hexdigest()


for _path, _digest in PINNED.items():
    need(_path.is_file() and sha(_path) == _digest, f'pinned file changed: {_path}')

spec = importlib.util.spec_from_file_location('mocha_ap_hprobe_build_for_pack', HERE / 'build.py')
db = importlib.util.module_from_spec(spec)
spec.loader.exec_module(db)
fq = db.load('mocha_freq1020b_for_hprobe_pack', FQDIR / 'build.py')
d4, fw = fq.d4, fq.fw
w4, qr, ib = d4.w4, d4.qr, d4.ib
FQ = json.loads((FQDIR / 'receipt.json').read_bytes())
MT = json.loads((TRIAD / 'mem-top-2/receipt.json').read_bytes())
SR = json.loads((TRIAD / 'shutdown-reset/receipt.json').read_bytes())
D4 = json.loads((TRIAD / 'cpu-ap-desk4/receipt.json').read_bytes())


def boot_id(sections):
    """The id field: SHA-1 over each section followed by its size, the device tree included, as in the stock image."""
    h = hashlib.sha1()
    for s in sections:
        h.update(s + struct.pack('<I', len(s)))
    return h.digest().ljust(32, b'\0')


def take_apart(data):
    """Read a boot image from its header alone."""
    need(data[:8] == b'ANDROID!', 'boot magic')
    names = ('kernel_size', 'kernel_addr', 'ramdisk_size', 'ramdisk_addr', 'second_size', 'second_addr', 'tags_addr',
             'page_size', 'tree_size', 'os_version')
    h = dict(zip(names, struct.unpack('<10I', data[8:48])))
    at, parts = h['page_size'], []
    for n in ('kernel_size', 'ramdisk_size', 'second_size', 'tree_size'):
        end = at + h[n]
        upto = (end + h['page_size'] - 1) // h['page_size'] * h['page_size']
        need(upto <= len(data) and not any(data[end:upto]), f'{n}: section bounds or padding')
        parts.append(data[at:end])
        at = upto
    need(at == len(data), 'bytes after the last section')
    return h, parts, data[48:64], data[64:576], data[576:608], data[608:h['page_size']]


def pack(work):
    scratch = work / 'link'
    scratch.mkdir()
    with contextlib.redirect_stdout(sys.stderr):
        result, files = db.build(scratch)
    receipt = json.loads((HERE / 'receipt.json').read_bytes())
    need(json.loads(json.dumps(result)) == receipt, 'fresh build differs from receipt.json')
    need({p.name: p.read_bytes() for p in db.OUT.iterdir()} == files, 'published parts differ from the fresh build')
    raw, dt = files['firmware.bin'], files['board-touch.dtb']
    sym = {k: int(v, 16) for k, v in receipt['desk4']['symbols'].items()}
    need(len(raw) == sym['_end'] - sym['_start'] and sym['_start'] == 0x80a00000, 'raw link bounds')

    # the id rule, on the stock image
    h, parts, _, _, ident, _ = take_apart(db.STOCK.read_bytes())
    need(digest(db.STOCK.read_bytes()) == db.STOCK_SHA and boot_id(parts) == ident and h['ramdisk_addr'] == RD_ADDR,
         'id rule or RAM disk address differs from the stock image')
    stock_header = h

    rd, tree = db.ramdisk(db.RD_BYTES), db.probe_tree()
    extra = receipt['for_the_boot_image']
    need((len(rd), digest(rd), len(tree), digest(tree)) == (extra['ramdisk_bytes'], extra['ramdisk_sha256'],
                                                           extra['tree_bytes'], extra['tree_sha256']), 'RAM disk or tree')
    with fw.DESKTOP.open('rb') as f:
        reference = f.read(fw.PAGE)
    fields = struct.unpack_from('<10I', reference, 8)
    need(reference[:8] == b'ANDROID!' and fields[2] == fields[4] == fields[8] == fields[9] == 0 and
         fields[7] == fw.PAGE and not any(reference[48:1632]), 'reference boot header')
    kernel = raw + dt
    header = bytearray(reference)
    struct.pack_into('<4I', header, 8, len(kernel), fields[1], len(rd), RD_ADDR)
    struct.pack_into('<I', header, 40, len(tree))
    header[64:64 + len(CMDLINE)] = CMDLINE
    header[576:608] = boot_id((kernel, rd, b'', tree))
    data = b''.join((bytes(header), *(s + bytes(-len(s) % fw.PAGE) for s in (kernel, rd, tree))))
    need(len(data) <= fw.FASTBOOT_MAX_DOWNLOAD, 'image size')
    image = work / NAME
    image.open('xb').write(data)

    back = image.read_bytes()
    image_hash = digest(back)
    h, parts, name, cmdline, ident, rest = take_apart(back)
    need(back == data and parts == [kernel, rd, b'', tree] and parts[0][:len(raw)] == raw and parts[0][len(raw):] == dt,
         'readback')
    need(h == dict(kernel_size=len(kernel), kernel_addr=0x10008000, ramdisk_size=db.RD_BYTES, ramdisk_addr=RD_ADDR,
                   second_size=0, second_addr=0x10f00000, tags_addr=0x10000100, page_size=2048, tree_size=84648,
                   os_version=0) and not any(name) and cmdline == CMDLINE.ljust(512, b'\0') and
         ident == boot_id(parts) and rest == reference[608:], 'header')
    need({k: h[k] for k in ('kernel_addr', 'ramdisk_addr', 'second_addr', 'tags_addr', 'page_size', 'tree_size')} ==
         {k: stock_header[k] for k in ('kernel_addr', 'ramdisk_addr', 'second_addr', 'tags_addr', 'page_size', 'tree_size')},
         'addresses differ from the stock header')
    changed = [i for i, (a, b) in enumerate(zip(db.stock_tree(), parts[3])) if a != b]
    _, _, at, size, _ = next(x for x in db.walk(db.stock_tree()) if x[:2] == ('/', 'nvidia,dtsfilename'))
    need(changed and at <= changed[0] and changed[-1] < at + size and parts[3][at:at + 16] == db.TREE_MARK,
         'the tree differs from the stock tree outside one string')
    need(parts[1][:16] == db.RD_MARK and struct.unpack_from('<2I', parts[1], 16) == (len(rd), ~len(rd) & 0xffffffff) and
         all(struct.unpack_from('<I', parts[1], 4 * i)[0] == (i * 0x9e3779b1 & 0xffffffff) ^ 0xa5c3f017
             for i in (8, 9, 4095, 4096, 1 << 20, len(rd) // 4 - 1)), 'pattern')

    # the baseline's parts, as in the images that ran
    def at_symbol(name, n):
        off = sym[name] - sym['_start']
        need(0 <= off and off + n <= len(raw), 'symbol outside the link: ' + name)
        return raw[off:off + n]
    need(at_symbol(qr.RECORD, ib.SIZE) == (bytes(4) + b'\xff' * 28) * 2, 'call record not at its initial value')
    need(at_symbol(ib.TRAMP_SYMBOL, 4 * len(qr.TRAMP)) == struct.pack('<%dI' % len(qr.TRAMP), *qr.TRAMP),
         'trampoline constant differs')
    need(at_symbol('csrt_body', len(w4.csrt_body())) == w4.csrt_body(), 'CSRT bytes not in the packed image')
    nm = {line.split()[2]: int(line.split()[0], 16) for line in files['firmware.nm'].decode().splitlines()
          if len(line.split()) == 3}

    def code(name, n):
        return raw[nm[name] - sym['_start']:][:n]
    for name in ('__wrap_blk_dwrite', '__wrap_blk_derase'):
        need(code(name, 8) == bytes.fromhex('0000a0e31eff2fe1'), 'physical block guard differs in the image')
    need(raw.count(b'Starting Windows Boot Manager from') == 1 and
         b'Starting signed Windows diagnostics from' not in raw and b'Windows will not start' not in raw, 'launcher text')
    ran = ROOT / 'build/windows-triad-r7/ap-desk4-reset-1'
    old_nm = {l.split()[2]: int(l.split()[0], 16) for l in (ran / 'firmware.nm').read_text().splitlines() if len(l.split()) == 3}
    old_raw = (ran / 'firmware.bin').read_bytes()
    n = 4 * (len(SR['reset']['instructions']) - 1)
    o = old_nm['efi_reset_system'] - old_nm['_start']
    need(digest(old_raw) == SR['link']['raw_sha256'] and n >= 24 and code('efi_reset_system', n) == old_raw[o:o + n] and
         struct.unpack('<I', code('mocha_reset_pmc', 4))[0] == 0x7000e400, 'reset code differs from the image that ran')
    need(struct.pack('<I', 0xfd300000) in code('mocha_memtop_release', 4 * 48) and
         MT['memtop']['limit'] == '0xfd300000' and MT['memtop']['in_runtime_image'] is False and
         MT['link']['wrapped'] == ['efi_set_watchdog'] and FQ['baseline']['mem_top_results_equal_on_this_link'] is True,
         'top-of-RAM release not in the image')
    need(raw.count(b'MCF state=%u') == 1 and all(struct.pack('<I', v) in raw for v in (0x20008848, 0x20008888)) and
         FQ['cpufreq']['to_hz'] == 1020000000 and receipt['baseline']['freq_results_equal_on_this_link'] is True and
         receipt['baseline']['raw_sha256'] == FQ['link']['raw_sha256'], 'frequency change not in the image as checked')

    # the probe: its entry wrapper word for word, its texts, and the results it was checked with
    words = struct.unpack('<10I', code('__wrap_save_boot_params_ret', 40))
    branch = ((nm['save_boot_params_ret'] - nm['__wrap_save_boot_params_ret'] - 32 - 8) >> 2) & 0xffffff
    need(words == (0xe59fc01c, 0xe58c0000, 0xe58c1004, 0xe58c2008, 0xe10f3000, 0xe58c300c, 0xe58cd010, 0xe58ce014,
                   0xea000000 | branch, nm['mocha_handoff_regs']), 'entry wrapper: ' + ' '.join('%08x' % w for w in words))
    em = receipt['emulation']
    need(all(raw.count(t) == 1 for t in (b'MHP %s\0', b'MHP MODE \0', b'MHP DONE\n\0')) and b'MVP ' not in raw and
         b'nvidia,dtsfilename\0' in raw and receipt['probe']['read_only'] is True and
         receipt['probe']['in_runtime_image'] is False and receipt['link']['added_to_baseline'] == ['hprobe.o'] and
         receipt['link']['wrapped'] == ['save_boot_params_ret', 'board_early_init_f', 'efi_smbios_register'] and
         'mocha_menu' not in nm and len(em) == 24 and
         any('every word is right' in f for f in em['full-size RAM disk']['findings']), 'probe not in the image as checked')
    need(digest(dt) == D4['device_tree']['sha256'], 'U-Boot device tree differs from desk4')
    holds = set(re.findall(r'\b[0-9a-f]{64}\b', (TRIAD / 'EXPERIMENT-HOLDS.md').read_text()))
    need(HELD <= holds and image_hash not in holds | HELD | set(EARLIER), 'held image or an earlier image')

    proof = dict(
        format='mocha-tf-ap-desk4-hprobe-1', image=NAME, bytes=len(data), sha256=image_hash,
        scope='Host packing and full readback only. Not a board result.',
        boot_target='external SD GPT ESP (/EFI/BOOT/BOOTARM.EFI on partition 1 of the TF card)',
        raw_sha256=receipt['link']['raw_sha256'], device_tree_sha256=D4['device_tree']['sha256'],
        link_receipt_sha256=PINNED[HERE / 'receipt.json'], baseline=receipt['baseline']['note'],
        baseline_raw_sha256=receipt['baseline']['raw_sha256'], baseline_image_sha256=BASELINE_IMAGE,
        header=dict({k: (hex(v) if k.endswith('addr') else v) for k, v in h.items()}, command_line=CMDLINE.decode(),
                    id=ident[:20].hex(), id_rule='SHA-1 of kernel, RAM disk, second, device tree, each followed by its size; '
                                                 'reproduces the stock image'),
        ramdisk=dict(bytes=len(rd), sha256=digest(rd), content='generated words, no Android content'),
        android_device_tree=dict(bytes=len(tree), sha256=digest(tree), stock_sha256=db.STOCK_TREE_SHA,
                                 stock_content_in_this_image=True, changed_bytes=len(changed),
                                 changed='the string nvidia,dtsfilename only'),
        new_to_the_boot_loader_on_this_board=['a RAM disk in our image', 'a device tree in our image',
                                              'a command line in our header', 'a non-zero id'],
        probe=dict(writes_to_devices='none', hold_seconds=receipt['probe']['hold_seconds'],
                   screen_lines='MHP REG CPU TREE HEAD MODE RD (RAW TAGS FIND) KEY PMC SCRA SCRB, KEY2 after 10 s, DONE',
                   mode_from_header_means='the boot loader passes on the command line of the header',
                   decode='build.py --decode FILE', a_probe_image_not_one_to_keep=True),
        acpi_root=D4['publisher_replay']['root'], gtdt_published=False,
        every_table_byte_identical_to_the_ram_pe_image=True,
        needs_on_the_card='\\Windows\\System32\\HalExtTegra2.dll and the OSExtensionDatabase key (card.py apply)',
        reset_service=dict(behaviour=SR['reset']['behaviour'], code_same_as_baseline_image=True),
        top_of_ram=dict(expected_release_mib=MT['memtop']['expected_release_mib'], still_reserved_above='0xfd300000',
                        writes_test_patterns_into_the_reserved_range=True),
        cpu_frequency=dict(from_hz=696000000, to_hz=1020000000, nothing_written_unless_nine_checks_hold=True,
                           thermal_protection='none'),
        active_ap_start_experiment=True, cores_powered_at_most=['CPU1', 'CPU2', 'CPU3'],
        power_only_if_iram_intact_and_r0_zero=True,
        published_cpus='CPU0 and each witnessed core of CPU1-3 (at most 4)', windows_started=True,
        firmware_block_write_erase_return_zero=True, windows_writes_the_card=True, signed_boot_manager_replaced=False,
        not_a_held_image=True, not_an_earlier_image=True, earlier_images=EARLIER,
        held_images_checked=sorted(holds), hardware_executed=False)
    return image, proof, files['firmware.nm']


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument('--publish', action='store_true')
    mode.add_argument('--verify', action='store_true')
    a = ap.parse_args()
    need(a.verify == OUT.exists(), 'use --publish once, then --verify')
    with tempfile.TemporaryDirectory(prefix='mocha-ap-hprobe-pack-', dir=os.environ.get('MOCHA_TMP', '/var/tmp')) as tmp:
        image, proof, nm = pack(Path(tmp))
        text = json.dumps(proof, indent=2) + '\n'
        if a.publish:
            stage = OUT.parent / ('.stage-' + OUT.name)
            need(not os.path.lexists(stage), 'stale stage directory')
            stage.mkdir()
            shutil.copyfile(image, stage / NAME)
            need(sha(stage / NAME) == proof['sha256'], 'published image differs')
            (stage / 'firmware.nm').write_bytes(nm)
            (stage / 'verification.json').write_text(text)
            stage.rename(OUT)
        else:
            need({p.name for p in OUT.iterdir()} == {NAME, 'firmware.nm', 'verification.json'} and
                 (OUT / NAME).read_bytes() == image.read_bytes() and (OUT / 'firmware.nm').read_bytes() == nm and
                 (OUT / 'verification.json').read_text() == text, 'published image differs')
    print('OK:', 'published' if a.publish else 'verified', NAME, proof['bytes'], 'bytes', proof['sha256'])


if __name__ == '__main__':
    main()
