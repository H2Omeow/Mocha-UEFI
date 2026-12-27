#!/usr/bin/python3 -B
"""Pack the merged boot image on this host: the menu firmware and the owner's own Android (README.md). Never touches a
device or a card.

Run only after the owner has authorised packing in chat ("授权打包") for THIS image.

  header       the one of the boot partition's copy; only the kernel size and the id are new
  kernel       layout.py: firmware, its device tree, a page of numbers, Android's kernel unchanged, end mark
  RAM disk     Android's, unchanged
  device tree  Android's, unchanged

THE IMAGE HOLDS THE OWNER'S ANDROID KERNEL AND RAM DISK (with the files of Magisk). It is written outside the project
(IMAGE below) and must not be passed on. In the project there are only sizes and hashes (verification.json).

The parts are build.py's published output, which must match receipt.json. That the sources still give this output is
checked by build.py --verify, which takes minutes and is run on its own. After packing the file is read back, taken
apart by a parser that does not share the packing code, and Android is started from those very bytes in emulation
(check_android.py): to the first instruction of the unpacked kernel, and the decision with and without volume up.
The hash is not that of a held image (../EXPERIMENT-HOLDS.md) nor of an earlier image.

On the board this image starts the owner's Android, or from its menu the installed Windows exactly as image e0d66e76
(four CPUs, 1020 MHz, 1.94 GB, board reset at shutdown), which is an active AP-start experiment.

--publish writes the image and build/windows-triad-r7/tf-ap-desk4-merge-1/verification.json once; --verify repeats
everything in scratch and compares with both. MOCHA_TMP names another temporary directory.
"""
import argparse, hashlib, json, os, re, struct, sys, tempfile
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
TRIAD = HERE.parent
ROOT = TRIAD.parent
FQDIR = TRIAD / 'cpu-freq-1020-2'
NAME = 'mocha-tf-ap-desk4-merge-1.img'
IMAGE = Path.home() / 'mocha-merged-boot' / NAME                                # outside the project
OUT = ROOT / 'build/windows-triad-r7/tf-ap-desk4-merge-1'
PARTITION_BYTES = 20971520                       # LNX on the tablet, ../2026-12-23T212557+0800-android-boot-partition.json
PINNED = {
    HERE / 'build.py': '5423ea683cf72c5243841e48c7701d958edc4a054fb8f4489cdedb0bbb80d3a6',
    HERE / 'receipt.json': 'ea994b0dab79fc01f5d472a5bcb0b30820ddccc1a3e2bb508921a47cd8f39775',
    HERE / 'check_android.py': '2627facd035b0e8148b4024608d8f748f0637601bc69fa77211651750e1c9bb2',
    HERE / 'android.json': '5076ffa6742d64eb3d62b3f380de6f663f9347a9656860d07bb84f64dcc2b3f9',
    HERE / 'layout.py': 'fe8233465a3b5b6fc86074be285d29a51b4905715dc8a75e53acf07c22993c27',
    HERE / 'start.c': '1cc917b0c4213f9e38ac17bf4bad4fcb63362e03a400cad39d53574a8a32c311',
    HERE / 'menu.c': 'acb63377ae811996ad83f22b4c14709553daea7f11bb256c2f8c1b5dba633746',
    HERE / 'merge.h': '6668bcb05d1842f186f033d2faa65b5413eeda8c5cc4773ac0e6db538a03ff16',
    HERE / 'assets.py': '0259a77c5445aceab5ca390018c37a75f5701402910f0e109ad7848021fa7f9f',
    FQDIR / 'receipt.json': '8a664eea19834428b027955c2141945d1ac100efa0dfd2dd155f28a0bbf05ce3',
    TRIAD / 'mem-top-2/receipt.json': '9ce23f3ae9ecee940f8b1cca099b688301810af9bb47691d658efabff535d3aa',
    TRIAD / 'shutdown-reset/receipt.json': 'b5874bc6d3f40d7afcbf4c5af0d52b995cd0e8903831942b9a81d61afd5ee5e3',
    TRIAD / 'cpu-ap-desk4/receipt.json': '4b75059abb8eea0c434c479959d03e6618fc42d4541b5495a77592fc4e444b2a',
    TRIAD / '2026-12-23T212557+0800-android-boot-partition.json': '827783f1f15131ba31ef700fb61276e008273bd0ef0b3767d250d9241e75711d',
    TRIAD / 'EXPERIMENT-HOLDS.md': 'e0f0b2567e7ac744abc382cc20c817c542fdb85f7905388c16ad4815b6011380',
}
BASELINE_IMAGE = 'e0d66e761545f0e574ddcbf373a26512e845e28fed1e1ac2c1d0005cd66b9f7a'
HELD = {'d99bde1c65a0ee6c12fe3a846c27fc406b0e19f13cd9271096fbe8025196919e',
        '443166a374c471af0ff0f60fa7c9b061aa3e3308fe1197839c624fe1ddc365fb'}
EARLIER = {'f7569fcde137d95333d4e665161c79394eaa4dc5470d82c719bee03ab2f8b6d2': 'baseline plus the read-only handoff probe, ran 12-23 14:22',
           '0f563f2dad7946652629aff42dff3908f2f041ed81ff35282bf21e65870096e3': 'baseline plus the boot menu, ran 12-22 13:01 and later',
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
FIELDS = ('kernel_size', 'kernel_addr', 'ramdisk_size', 'ramdisk_addr', 'second_size', 'second_addr', 'tags_addr', 'page_size',
          'tree_size', 'os_version')
M32 = 0xffffffff


def need(ok, message):
    if not ok:
        raise SystemExit('FAIL: ' + message)


def digest(data):
    return hashlib.sha256(data).hexdigest()


for _path, _digest in PINNED.items():
    need(_path.is_file() and digest(_path.read_bytes()) == _digest, f'pinned file changed: {_path}')

sys.path.insert(0, str(HERE))
import check_android as ca                       # noqa: E402  (and through it our build.py and layout.py)
b, layout = ca.b, ca.layout
d4, fw = b.d4, b.fw
w4, qr, ib = d4.w4, d4.qr, d4.ib


def receipt_of(path):
    return json.loads(path.read_bytes())


def boot_id(sections):
    """The id field: SHA-1 over each section followed by its size, the device tree included, as in the boot partition."""
    h = hashlib.sha1()
    for s in sections:
        h.update(s + struct.pack('<I', len(s)))
    return h.digest().ljust(32, b'\0')


def take_apart(data, partition=False):
    """Read a boot image from its header alone. partition: zeros may follow the last section."""
    need(data[:8] == b'ANDROID!', 'boot magic')
    h = dict(zip(FIELDS, struct.unpack('<10I', data[8:48])))
    at, parts = h['page_size'], []
    for n in ('kernel_size', 'ramdisk_size', 'second_size', 'tree_size'):
        end = at + h[n]
        upto = (end + h['page_size'] - 1) // h['page_size'] * h['page_size']
        need(upto <= len(data) and not any(data[end:upto]), f'{n}: section bounds or padding')
        parts.append(data[at:end])
        at = upto
    need(not any(data[at:]) if partition else at == len(data), 'bytes after the last section')
    return h, parts, data[:h['page_size']], at


def android_part(section):
    """What start.c will find: the only page with the mark, its numbers and the kernel they point to. Shares no code with layout.py."""
    pages = [i for i in range(0, len(section), 4096) if section[i:i + 16] == b'MOCHA-ANDROID-1\0']
    need(len(pages) == 1, f'pages with the mark: {pages}')
    page = pages[0]
    at, size, end, check = struct.unpack_from('<4I', section, page + 16)
    need(check == ~(at + size + end) & M32 and not any(section[page + 32:page + at]) and at % 4 == 0 and at + size <= end and
         section[page + end:] == b'MOCHA-ANDROID-E\0' and not any(section[page + at + size:page + end]), 'the page of numbers')
    zimage = section[page + at:page + at + size]
    need(struct.unpack_from('<3I', zimage, 36) == (0x016f2818, 0, size), 'zImage header')
    return page, page + at, zimage


def baseline_parts(raw, nm, receipt):
    """The parts of the images that ran, in the bytes that are packed."""
    fq, mt, sr = receipt_of(FQDIR / 'receipt.json'), receipt_of(TRIAD / 'mem-top-2/receipt.json'), receipt_of(TRIAD / 'shutdown-reset/receipt.json')
    base = nm['_start']

    def code(name, n):
        off = nm[name] - base
        need(0 <= off and off + n <= len(raw), 'symbol outside the link: ' + name)
        return raw[off:off + n]
    need(code(qr.RECORD, ib.SIZE) == (bytes(4) + b'\xff' * 28) * 2, 'call record not at its initial value')
    need(code(ib.TRAMP_SYMBOL, 4 * len(qr.TRAMP)) == struct.pack('<%dI' % len(qr.TRAMP), *qr.TRAMP), 'trampoline constant differs')
    need(code('csrt_body', len(w4.csrt_body())) == w4.csrt_body(), 'CSRT bytes not in the packed image')
    for name in ('__wrap_blk_dwrite', '__wrap_blk_derase'):
        need(code(name, 8) == bytes.fromhex('0000a0e31eff2fe1'), 'physical block guard differs in the image')
    need(raw.count(b'Starting Windows Boot Manager from') == 1 and b'Starting signed Windows diagnostics from' not in raw and
         b'Windows will not start' not in raw, 'launcher text')
    ran = ROOT / 'build/windows-triad-r7/ap-desk4-reset-1'
    old_nm = {x[2]: int(x[0], 16) for x in map(str.split, (ran / 'firmware.nm').read_text().splitlines()) if len(x) == 3}
    old = (ran / 'firmware.bin').read_bytes()
    n, o = 4 * (len(sr['reset']['instructions']) - 1), old_nm['efi_reset_system'] - old_nm['_start']
    need(digest(old) == sr['link']['raw_sha256'] and n >= 24 and code('efi_reset_system', n) == old[o:o + n] and
         struct.unpack('<I', code('mocha_reset_pmc', 4))[0] == 0x7000e400, 'reset code differs from the image that ran')
    need(struct.pack('<I', 0xfd300000) in code('mocha_memtop_release', 4 * 48) and mt['memtop']['limit'] == '0xfd300000' and
         mt['memtop']['in_runtime_image'] is False and fq['baseline']['mem_top_results_equal_on_this_link'] is True,
         'top-of-RAM release not in the image')
    need(raw.count(b'MCF state=%u') == 1 and all(struct.pack('<I', v) in raw for v in (0x20008848, 0x20008888)) and
         fq['cpufreq']['to_hz'] == 1020000000 and receipt['baseline']['freq_results_equal_on_this_link'] is True and
         receipt['baseline']['raw_sha256'] == fq['link']['raw_sha256'], 'frequency change not in the image as checked')
    return fq, mt, sr


def pack(work):
    receipt, android = receipt_of(HERE / 'receipt.json'), receipt_of(HERE / 'android.json')
    files = {p.name: p.read_bytes() for p in b.OUT.iterdir()}
    need({k: digest(v) for k, v in files.items()} == receipt['outputs'], 'build.py output differs from receipt.json')
    raw, dt = files['firmware.bin'], files['board-touch.dtb']
    nm = {x[2]: int(x[0], 16) for x in map(str.split, files['firmware.nm'].decode().splitlines()) if len(x) == 3}
    need(len(raw) == nm['_end'] - nm['_start'] and nm['_start'] == 0x80a00000 and digest(raw) == receipt['link']['raw_sha256'] ==
         android['firmware']['raw_sha256'], 'raw link')
    need(digest(dt) == receipt_of(TRIAD / 'cpu-ap-desk4/receipt.json')['device_tree']['sha256'], 'U-Boot device tree differs from desk4')
    fq, mt, sr = baseline_parts(raw, nm, receipt)

    # the boot partition's copy, read by the parser that will read our image too; its id follows the same rule
    parts = layout.android()
    backup = layout.BACKUP.read_bytes()
    old_h, old_parts, old_page, used = take_apart(backup, partition=True)
    record = receipt_of(TRIAD / '2026-12-23T212557+0800-android-boot-partition.json')
    need(len(backup) == PARTITION_BYTES and digest(backup) == layout.BACKUP_SHA and layout.BACKUP_SHA in json.dumps(record) and
         old_parts == [parts['kernel'], parts['ramdisk'], b'', parts['tree']] and boot_id(old_parts) == old_page[576:608],
         'the copy of the boot partition')

    # pack
    section, _ = layout.kernel_section(raw, dt, parts['kernel'])
    header = bytearray(parts['header'])
    struct.pack_into('<I', header, 8, len(section))
    header[576:608] = boot_id((section, parts['ramdisk'], b'', parts['tree']))
    data = b''.join((bytes(header), *(s + bytes(-len(s) % layout.PAGE) for s in (section, parts['ramdisk'], parts['tree']))))
    need(len(data) <= PARTITION_BYTES and len(data) <= fw.FASTBOOT_MAX_DOWNLOAD, 'image size')
    image = work / NAME
    image.open('xb').write(data)

    # read back
    back = image.read_bytes()
    h, got, page, end = take_apart(back)
    changed = [i for i in range(len(page)) if page[i] != old_page[i]]
    need(back == data and {k: v for k, v in h.items() if k != 'kernel_size'} == {k: v for k, v in old_h.items() if k != 'kernel_size'} and
         all(8 <= i < 12 or 576 <= i < 596 for i in changed) and page[576:608] == boot_id(got) and end == len(back), 'header')
    need(got[1:] == old_parts[1:], 'RAM disk or device tree is not Android\'s')
    page_at, kernel_at, zimage = android_part(got[0])
    need(zimage == old_parts[0] and got[0][:len(raw)] == raw and got[0][len(raw):len(raw) + len(dt)] == dt and
         not any(got[0][len(raw) + len(dt):page_at]) and page_at - len(raw) - len(dt) < 4096, 'kernel section')
    need(digest(got[0]) == android['kernel_section']['sha256'] and hex(0x80a00000 + kernel_at) == android['kernel_section']['android_kernel_at'],
         'not the kernel section check_android.py has run')

    # start Android from the bytes in the file, placed as the boot loader places them
    first, menu = 0x80a00000 + kernel_at, nm['save_boot_params_ret']
    tree, note = ca.filled(got[3], b'normal'), (b.NOTE_ANDROID, ~b.NOTE_ANDROID & M32)
    run, plain, key = b.together([lambda: ca.boot(got[0], first, got[1], tree, note=note),
                                  lambda: ca.decide(got[0], first, menu, got[1], tree),
                                  lambda: ca.decide(got[0], first, menu, got[1], tree, held=(6,))])
    plain, key = json.loads(json.dumps([plain, key]))        # as they are in the receipt: lists, not tuples
    n, known = android['unpacked_kernel']['bytes'], android['decisions_with_the_real_tree']
    need(digest(run['memory'][0x8000:0x8000 + n]) == android['unpacked_kernel']['sha256'], 'another kernel was unpacked from the packed bytes')
    need(run['at_kernel'] == android['registers_at_the_kernel'], f'registers at the kernel: {run["at_kernel"]}')
    need(plain['goes_to'] == 'menu' and plain == known['nothing asked for'], f'decision without a key: {plain}')
    need(key['goes_to'] == 'android' and key == known['volume up held'], f'decision with volume up: {key}')

    holds = set(re.findall(r'\b[0-9a-f]{64}\b', (TRIAD / 'EXPERIMENT-HOLDS.md').read_text()))
    image_hash = digest(back)
    need(HELD <= holds and image_hash not in holds | HELD | set(EARLIER) | {layout.BACKUP_SHA}, 'held image or an earlier image')
    hexed = {k: hex(v) if k.endswith('addr') or k == 'os_version' else v for k, v in h.items()}
    proof = dict(
        format='mocha-tf-ap-desk4-merge-1', image=NAME, image_directory='~/' + str(IMAGE.parent.relative_to(Path.home())),
        bytes=len(back), sha256=image_hash,
        scope='Host packing, full readback and emulation only. Not a board result. Nothing was flashed.',
        private='The image holds the owner\'s Android kernel and RAM disk (with the files of Magisk). It stays outside the project and is not passed on.',
        raw_sha256=receipt['link']['raw_sha256'], device_tree_sha256=digest(dt), link_receipt_sha256=PINNED[HERE / 'receipt.json'],
        android_receipt_sha256=PINNED[HERE / 'android.json'], baseline=receipt['baseline']['note'],
        baseline_raw_sha256=receipt['baseline']['raw_sha256'], baseline_image_sha256=BASELINE_IMAGE,
        header=dict(hexed, id=page[576:596].hex(), command_line=page[64:576].split(b'\0')[0].decode(),
                    differs_from_the_boot_partition_only_in=['kernel_size', 'id'],
                    id_rule='SHA-1 of kernel, RAM disk, second, device tree, each followed by its size; reproduces the boot partition'),
        kernel_section=dict(bytes=len(got[0]), sha256=digest(got[0]), numbers_at=hex(0x80a00000 + page_at), android_kernel_at=hex(first)),
        android=dict(boot_partition_copy_sha256=layout.BACKUP_SHA, kernel_sha256=digest(zimage), ramdisk_sha256=digest(got[1]),
                     device_tree_sha256=digest(got[3]), all_three_unchanged=True),
        fits=dict(partition_bytes=PARTITION_BYTES, image_bytes=len(back), boot_partition_used_until_now=used),
        started_in_emulation_from_the_packed_bytes=dict(unpacked_kernel_sha256=android['unpacked_kernel']['sha256'],
                                                        registers=run['at_kernel'], no_key='menu', volume_up='Android'),
        default_after_seconds={'Android': receipt['assets']['seconds']}, version_shown=receipt['assets']['version_shown'],
        note=receipt['decision']['note'],
        new_to_the_board=['the decision before the menu and the jump to Android\'s kernel', 'the note in PMC scratch 118 and 119',
                          'the menu before the card is looked at', 'the way back to the menu when Windows does not start',
                          'Windows from an image with this Android\'s device tree and command line'],
        acpi_root=receipt_of(TRIAD / 'cpu-ap-desk4/receipt.json')['publisher_replay']['root'], gtdt_published=False,
        boot_target='Android in this image; from the menu the TF card (/EFI/BOOT/BOOTARM.EFI on partition 1)',
        needs_on_the_card='\\Windows\\System32\\HalExtTegra2.dll and the OSExtensionDatabase key (card.py apply)',
        reset_service=dict(behaviour=sr['reset']['behaviour'], code_same_as_baseline_image=True),
        top_of_ram=dict(expected_release_mib=mt['memtop']['expected_release_mib'], still_reserved_above='0xfd300000',
                        writes_test_patterns_into_the_reserved_range=True),
        cpu_frequency=dict(from_hz=696000000, to_hz=fq['cpufreq']['to_hz'], nothing_written_unless_nine_checks_hold=True,
                           thermal_protection='none'),
        active_ap_start_experiment='only when Windows is chosen in the menu', cores_powered_at_most=['CPU1', 'CPU2', 'CPU3'],
        power_only_if_iram_intact_and_r0_zero=True, firmware_block_write_erase_return_zero=True, windows_writes_the_card=True,
        signed_boot_manager_replaced=False, not_a_held_image=True, not_an_earlier_image=True, earlier_images=EARLIER,
        held_images_checked=sorted(holds), hardware_executed=False)
    return back, proof


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument('--publish', action='store_true')
    mode.add_argument('--verify', action='store_true')
    a = ap.parse_args()
    need(ROOT not in IMAGE.resolve().parents, 'the image must not be inside the project')
    need(a.verify == OUT.exists() == IMAGE.exists(), 'use --publish once, then --verify')
    with tempfile.TemporaryDirectory(prefix='mocha-ap-merge-pack-', dir=os.environ.get('MOCHA_TMP', '/var/tmp')) as tmp:
        data, proof = pack(Path(tmp))
    text = json.dumps(proof, indent=2, ensure_ascii=False) + '\n'
    sums = f'{proof["sha256"]}  {NAME}\n'
    if a.publish:
        IMAGE.parent.mkdir(mode=0o700, exist_ok=True)
        need(not any(IMAGE.parent.iterdir()), f'{IMAGE.parent} is not empty')
        IMAGE.open('xb').write(data)
        need(digest(IMAGE.read_bytes()) == proof['sha256'], 'published image differs')
        IMAGE.chmod(0o444)
        (IMAGE.parent / 'SHA256SUMS').open('x').write(sums)
        OUT.mkdir()
        (OUT / 'verification.json').open('x').write(text)
    else:
        need(IMAGE.read_bytes() == data and (IMAGE.parent / 'SHA256SUMS').read_text() == sums and
             {p.name for p in OUT.iterdir()} == {'verification.json'} and (OUT / 'verification.json').read_text() == text,
             'published image differs')
    print('OK:', 'published' if a.publish else 'verified', IMAGE, proof['bytes'], 'bytes', proof['sha256'])


if __name__ == '__main__':
    main()
