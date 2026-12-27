#!/usr/bin/python3 -B
"""Pack the sixth version of the merged boot image on this host: the menu firmware of this directory and the owner's own
Android (README.md). Never touches a device or a card. From ../boot-merge-4/pack.py, whose image is in the boot partition since
2026-12-24, leaves ghosts on the screen and has no WLAN step. The fifth version was never packed.

Run only after the owner has authorised packing in chat ("授权打包") for THIS image.

  header       the one of the boot partition's copy; only the kernel size and the id are new
  kernel       ../boot-merge/layout.py: firmware, its device tree, a page of numbers, Android's kernel unchanged, end mark
  RAM disk     Android's, unchanged
  device tree  Android's, unchanged

THE IMAGE HOLDS THE OWNER'S ANDROID KERNEL AND RAM DISK (with the files of Magisk). It is written outside the project
(IMAGE below), next to the first four versions, which stay as they are, and must not be passed on. In the project there are
only sizes and hashes (verification.json).

The parts are build.py's published output, which must match receipt.json. That the sources still give this output is
checked by build.py --verify, which takes minutes and is run on its own. After packing the file is read back, taken
apart by a parser that does not share the packing code, and Android is started from those very bytes in emulation
(check_android.py): to the first instruction of the unpacked kernel; and the decision with nothing asked for, with volume
up, and with the two notes that ResetSystem leaves. The code that takes the panel down and the WLAN step are found in those bytes;
build.py has run them from the same link.
The hash is not that of a held image (../EXPERIMENT-HOLDS.md) nor of an earlier image.

On the board this image starts the owner's Android, or the installed Windows: from its menu, or without the menu after
Windows was restarted. Windows starts as from image e0d66e76 (four CPUs, 1020 MHz, 1.94 GB), which is an active
AP-start experiment. When Windows is shut down, two registers of the power chip switch the tablet off at once, as with the
third version. New are the panel, which is put to sleep before every reset and power-off and before the screen is started, and the
WLAN step of ../wifi-desk4 on the way to Windows, which ran on the board in a firmware of its own.

--publish writes the image and build/windows-triad-r7/tf-ap-desk4-merge-6/verification.json once; --verify repeats
everything in scratch and compares with both. MOCHA_TMP names another temporary directory.
"""
import argparse, hashlib, json, os, re, struct, sys, tempfile
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
TRIAD = HERE.parent
ROOT = TRIAD.parent
FQDIR = TRIAD / 'cpu-freq-1020-2'
M1DIR = TRIAD / 'boot-merge'
M2DIR = TRIAD / 'boot-merge-2'
M3DIR = TRIAD / 'boot-merge-3'
M4DIR = TRIAD / 'boot-merge-4'
M5DIR = TRIAD / 'boot-merge-5'
WLANDIR = TRIAD / 'wifi-desk4'
NAME = 'mocha-tf-ap-desk4-merge-6.img'
IMAGE = Path.home() / 'mocha-merged-boot' / NAME                                # outside the project
SUMS = IMAGE.with_name(NAME + '.sha256')
OUT = ROOT / 'build/windows-triad-r7/tf-ap-desk4-merge-6'
FOURTH = ROOT / 'build/windows-triad-r7/tf-ap-desk4-merge-4/verification.json'
INSTALLED = TRIAD / '2026-12-24-ap-desk4-merge-4-installed-field.json'
WLAN = ROOT / 'build/windows-triad-r7/tf-ap-desk4-wifi-1/verification.json'
PARTITION_BYTES = 20971520                       # LNX on the tablet, ../2026-12-23T212557+0800-android-boot-partition.json
PINNED = {
    HERE / 'build.py': 'bb254051f9524ac0c17c42e75582243d8ab52c9dc811d93214330960ef0c41d2',
    HERE / 'receipt.json': '3cb2be35467d252beef40f61f8f61c77f3531bcac241346b21be749f21e61f81',
    HERE / 'check_android.py': '9109ed03a7452dfaab71073c02fdd53560b42984902e2c7137e726f0454a24e1',
    HERE / 'android.json': '9020540d597fefa6d94a7a7f5b352f91a3a2d3598186e9483885f0d5202001d7',
    HERE / 'assets.py': '7c50fcc50f05ababa154725ead4d218cce41559c48e963a76458171550e812e2',
    M5DIR / 'build.py': '643509ee22581f8b3bcad76dfe9d73d79e4799823b5c11cc5e5a00cd7ef730f5',
    M5DIR / 'receipt.json': '166db44cb860ce0a6685aa29984792b649c351befbccf808cf2c1e48c26f46ab',
    M5DIR / 'check_android.py': 'a467f1561103e9b632cd6aa63d2e3ab73467d2b6e6a0416a0cdfa3a63012c8b5',
    M5DIR / 'android.json': 'cad9fba5757eb940da402fb3ec9563d75410c92291d6049357a56ed271d68ca3',
    M5DIR / 'model.py': '241a0587fae5afb998f40b00079872174b0e2597914411d2a6db5042fc57f6e3',
    M5DIR / 'panel.c': '129ae33c6e53a199fd36cba2735936b6596eb7e6968064fab68587571990dfae',
    M5DIR / 'mocha_panel.h': '1ccb768e9ac1ee84cc98de93272109be20c4bd730dcaf559d17ea4b8cf6839d5',
    M5DIR / 'panel_off.h': '7399acb95ad79682607c61c095854d44cc4c2381104e913d87db10f63d5c55fc',
    M5DIR / 'menu.patch': 'd4578654b9ac43ffc5d483b72e8de68ff161c92ca4c15907f92bd4cc03f461f5',
    M5DIR / 'sleep.patch': 'dc5bb5e5e17dd0c3f915d3c92ca3a991c7fc1dec80e4bbd7780c310719d5574b',
    M5DIR / 'assets.py': '5f8b57158a8d10f7d651ef086f1b89ab009f812b63f9b91c29f9ab71a7bcc450',
    WLANDIR / 'build.py': '87ee8d370d26b2de764333f0dd9f4505ca3bf0beb64799f02c332e52da991f31',
    WLANDIR / 'receipt.json': '91b8085ea807877ec07782153e1c9ce16153bf0ce222a8b375f20f547cdde2fb',
    WLANDIR / 'emulate.py': 'c94f61e35116c064fe1a7206293fb5b8e3d3368814a5877599c453bc547527f7',
    WLANDIR / 'faster.py': '64de7d4dc209864351308580dfbbcc1fdf35465d4a6b28c130c1ebe87cf86ca5',
    WLANDIR / 'wifi.c': '53d0e2396cbdeecc2953d789014efdd1b15f39aef637757557d85ad51a036d52',
    M4DIR / 'build.py': 'b9ec374281366418ed93804b1fbdb6e86da7e0146861fdab490a5faf1c41a7eb',
    M4DIR / 'receipt.json': 'c01fa69e6e39fcb91a3d26242dc9dcb3da447a4ba96c3a0cd7391041767fe329',
    M4DIR / 'check_android.py': '861171c7c730db74cf8765b3fa37f0179f172774041246f07facd9b3b6301bbb',
    M4DIR / 'android.json': '034dd6850f65c4785612bce70e57c53f1c6f0f4800dc20d7d586431bfb47e1a2',
    M4DIR / 'screen.py': 'dadf5cb8d6949f26ed0184feb02030e192d9777d7041f0919593a3d37dd10d5b',
    M4DIR / 'display.patch': 'c2b537a4a04ccc30b2bc45d6cfd32c49ca93aecaf0fd858c4ea86583603bd453',
    M4DIR / 'assets.py': '1357c5dde7ef5b031cf5b96083f789298b3ef90d96164aca92e209837ac65033',
    M3DIR / 'build.py': '72f7f11f8c780bc85e1cd5e5795ecec6e9ad78eb5c83ba49de37915a70ba11a8',
    M3DIR / 'receipt.json': '876f5b5aad2ec95d64b6a9bc396a16362ac42c1ad2891066360f1f8e64f755a9',
    M3DIR / 'check_android.py': '4441e81eceb03e2c8d90c5f683f7c9830b445e2a38db0eae78b8d831d4081223',
    M3DIR / 'android.json': '79bc39fabfc9b3ee3576a7f49469c43d90c7dc15fc6cb41ce9587bae5f5989df',
    M3DIR / 'reset.c': 'feaba1f96fe243be23262c812dd734754d557b4421929df7e18712ec0fc21953',
    M3DIR / 'assets.py': '114d1bccb7c8f945dcc29c9821faa15d72b5a4d60feb0e49a807fae25b0d3075',
    M2DIR / 'build.py': 'd6644a1b9b19bf8a32812ca7b6215d53fadbec86d5272496a7c2312be642026e',
    M2DIR / 'receipt.json': '6f23f34e6d2324f28c2ec26ed6a054bfd5f188a54156f0a63225a66a09e396a7',
    M2DIR / 'check_android.py': 'c76dda6e004532846890c1fdfd167f859cf29c0061150984545566855c3a8398',
    M2DIR / 'start.c': '7a9a91b786a807c56d073479c0d47e1416c7b9671f0ad0bbcd5afa988f9a255c',
    M2DIR / 'menu.c': '223998bc3d13b36f10a684de9d4d2eedba489f0df3d63078fc885872e9b8890c',
    M2DIR / 'merge.h': 'c5fd07358f566d25ac707a93d2e27da101fb149e1f7ecdb56741e8cf805aa545',
    M2DIR / 'assets.py': 'bbbc5931757a1747065b9709c1c85dc2bee8fddd32e12a33d84df0e9b87e0e48',
    M1DIR / 'layout.py': 'fe8233465a3b5b6fc86074be285d29a51b4905715dc8a75e53acf07c22993c27',
    M1DIR / 'check_android.py': '2627facd035b0e8148b4024608d8f748f0637601bc69fa77211651750e1c9bb2',
    M1DIR / 'receipt.json': 'ea994b0dab79fc01f5d472a5bcb0b30820ddccc1a3e2bb508921a47cd8f39775',
    FOURTH: '6dd91daeb2c6609a8459cfe18bf63d136d5ae95647b5b104ed02070224790a5c',
    INSTALLED: '165708b3219585355e45b1a9d130d1e16c11d237e126b038078d1678cbab4956',
    WLAN: '0150d08f2f51e9ac607bc9d3a0044002b63a2be98cc5b66f8eb78ed4d0464b77',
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
import check_android as ca                       # noqa: E402  (and through it our build.py and those of the older versions)
b, m2, base, layout = ca.b, ca.b.m2, ca.last.last.last.base.base, ca.last.last.last.base.layout
d4, fw = b.d4, b.fw
w4, qr, ib = d4.w4, d4.qr, d4.ib


def receipt_of(path):
    return json.loads(path.read_bytes())


EARLIER = {receipt_of(FOURTH)['sha256']: 'fourth version of the merged image, ran 12-24 21:44 and later, in the boot partition since 22:15',
           receipt_of(WLAN)['sha256']: 'desktop firmware with the WLAN step, without a menu, ran 12-25 01:00 and later',
           **receipt_of(FOURTH)['earlier_images']}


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
    """The parts of the images that ran, and the new ResetSystem, in the bytes that are packed."""
    fq, mt = receipt_of(FQDIR / 'receipt.json'), receipt_of(TRIAD / 'mem-top-2/receipt.json')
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
    ours, headers = receipt['windows_ends']['reset_system'], {w for packet in b.m3.packets(0) for w in packet if w > 0xffff}
    n = ours['instructions'], len(ours['constants'])                            # the constants stand right behind the code
    words = struct.unpack('<%dI' % sum(n), code('efi_reset_system', 4 * sum(n)))[n[0]:]
    need([hex(v) for v in words] == ours['constants'] and not ours['calls'] and words[0] == nm['mocha_reset_pmc'] and
         headers | {m2.NOTE_OFF, m2.NOTE_WINDOWS} <= set(words) and
         struct.unpack('<5I', code('mocha_reset_pmc', 20)) == (0x7000e000, 0, 0, 0, 0), 'ResetSystem is not the one build.py has run')
    need(struct.pack('<I', 0xfd300000) in code('mocha_memtop_release', 4 * 48) and mt['memtop']['limit'] == '0xfd300000' and
         mt['memtop']['in_runtime_image'] is False and fq['baseline']['mem_top_results_equal_on_this_link'] is True,
         'top-of-RAM release not in the image')
    need(raw.count(b'MCF state=%u') == 1 and all(struct.pack('<I', v) in raw for v in (0x20008848, 0x20008888)) and
         fq['cpufreq']['to_hz'] == 1020000000 and receipt['baseline']['freq_results_equal_on_this_link'] is True and
         receipt['baseline']['raw_sha256'] == fq['link']['raw_sha256'], 'frequency change not in the image as checked')
    return fq, mt


def pack(work):
    receipt, android = receipt_of(HERE / 'receipt.json'), receipt_of(HERE / 'android.json')
    files = {p.name: p.read_bytes() for p in b.OUT.iterdir()}
    need({k: digest(v) for k, v in files.items()} == receipt['outputs'], 'build.py output differs from receipt.json')
    raw, dt = files['firmware.bin'], files['board-touch.dtb']
    nm = {x[2]: int(x[0], 16) for x in map(str.split, files['firmware.nm'].decode().splitlines()) if len(x) == 3}
    need(len(raw) == nm['_end'] - nm['_start'] and nm['_start'] == 0x80a00000 and digest(raw) == receipt['link']['raw_sha256'] ==
         android['firmware']['raw_sha256'], 'raw link')
    need(digest(dt) == receipt_of(TRIAD / 'cpu-ap-desk4/receipt.json')['device_tree']['sha256'], 'U-Boot device tree differs from desk4')
    fq, mt = baseline_parts(raw, nm, receipt)
    shown, panel, wlan = receipt['display'], receipt['panel'], receipt['wlan']
    need(len(b.m4.made_wrong(raw, b.m3.nm_symbols(files['firmware.nm'].decode()))) == len(shown['made_wrong_on_purpose']) + 1 == 10 and
         shown['this_version']['breaks'] == [], 'the display start-up of the fourth version is not in the image')
    ours = panel['code']['run_time_part']
    n, at = (ours['instructions'], len(ours['constants'])), nm[b.m5.SERVICE] - nm['_start']
    words = struct.unpack('<%dI' % sum(n), raw[at:at + 4 * sum(n)])
    need([hex(v) for v in words[n[0]:]] == ours['constants'] and words[n[0] - 1] >> 24 == 0xea and all(panel[k] for k in ('at_the_start', 'ends_of_the_menu', 'ends_of_windows')) and
         not any(raw[nm[b.m5.PAGES_AT] - nm['_start']:][:20]), 'the code that takes the panel down is not the one build.py has run')
    table, ran = (b.wd.WIFI_OUT / 'SDC1.aml').read_bytes(), receipt_of(WLANDIR / 'receipt.json')
    need(digest(table) == ran['tables']['ssdt_sha256'] and raw.count(table) == 1 and raw.count(b'MWF 32 kHz clocks, WLAN power, card identity ...\n') == 1 and
         wlan['objects'] == ran['link']['added_to_baseline'] and wlan['wrapped'] == [b.REAL] and b.WRAP in nm and
         wlan['fifth_version_without_them'] == receipt['fifth_version']['raw_sha256'] == receipt_of(M5DIR / 'receipt.json')['link']['raw_sha256'] and
         receipt_of(WLAN)['raw_sha256'] == ran['link']['raw_sha256'], 'the WLAN step is not the one of ../wifi-desk4')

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
    tree, known = base.filled(got[3], b'normal'), android['decisions_with_the_real_tree']
    off, again = m2.words(m2.NOTE_OFF), m2.words(m2.NOTE_WINDOWS)
    asked = {'nothing asked for': ('menu', {}), 'volume up held': ('android', dict(held=(6,))),
             'note: Windows was shut down': ('menu', dict(note=off)), 'note: Windows was shut down, volume up held': ('android', dict(note=off, held=(6,))),
             'note: Windows was restarted': ('menu', dict(note=again)), 'note: Windows was restarted, volume up held': ('android', dict(note=again, held=(6,)))}
    run, *found = b.together([lambda: base.boot(got[0], first, got[1], tree, note=m2.words(m2.NOTE_ANDROID)),
                              *(lambda kw=kw: base.decide(got[0], first, menu, got[1], tree, **kw) for _, kw in asked.values())])
    n = android['unpacked_kernel']['bytes']
    need(digest(run['memory'][0x8000:0x8000 + n]) == android['unpacked_kernel']['sha256'], 'another kernel was unpacked from the packed bytes')
    need(run['at_kernel'] == android['registers_at_the_kernel'], f'registers at the kernel: {run["at_kernel"]}')
    for (name, (want, _)), d in zip(asked.items(), json.loads(json.dumps(found))):      # as in the receipt: lists, not tuples
        need(d['goes_to'] == want and d == known[name], f'{name}: {d}')

    holds = set(re.findall(r'\b[0-9a-f]{64}\b', (TRIAD / 'EXPERIMENT-HOLDS.md').read_text()))
    image_hash = digest(back)
    need(HELD <= holds and image_hash not in holds | HELD | set(EARLIER) | {layout.BACKUP_SHA}, 'held image or an earlier image')
    hexed = {k: hex(v) if k.endswith('addr') or k == 'os_version' else v for k, v in h.items()}
    proof = dict(
        format='mocha-tf-ap-desk4-merge-6', image=NAME, image_directory='~/' + str(IMAGE.parent.relative_to(Path.home())),
        bytes=len(back), sha256=image_hash,
        scope='Host packing, full readback and emulation only. Not a board result. Nothing was flashed.',
        private='The image holds the owner\'s Android kernel and RAM disk (with the files of Magisk). It stays outside the project and is not passed on.',
        raw_sha256=receipt['link']['raw_sha256'], device_tree_sha256=digest(dt), link_receipt_sha256=PINNED[HERE / 'receipt.json'],
        android_receipt_sha256=PINNED[HERE / 'android.json'], baseline=receipt['baseline']['note'],
        baseline_raw_sha256=receipt['baseline']['raw_sha256'], baseline_image_sha256=BASELINE_IMAGE,
        first_version=receipt_of(FOURTH)['first_version'], second_version=receipt_of(FOURTH)['second_version'], third_version=receipt_of(FOURTH)['third_version'],
        fourth_version=dict(image_sha256=receipt_of(FOURTH)['sha256'], raw_sha256=receipt_of(FOURTH)['raw_sha256'],
                            ran='passed its tests from RAM on 2026-12-24; in the boot partition since 22:15, with a clean menu (../' + INSTALLED.name + '). On '
                                '2026-12-27 the owner reported ghosts of the last picture and flicker on every screen'),
        fifth_version=dict(raw_sha256=receipt['fifth_version']['raw_sha256'], ran='never packed: it is this firmware without the WLAN step'),
        wlan_firmware=dict(image_sha256=receipt_of(WLAN)['sha256'], raw_sha256=receipt_of(WLAN)['raw_sha256'],
                           ran='from RAM on 2026-12-25 and 26, many times; with the drivers on the card since 12-26 10:29 Windows reaches the Internet'),
        header=dict(hexed, id=page[576:596].hex(), command_line=page[64:576].split(b'\0')[0].decode(),
                    differs_from_the_boot_partition_only_in=['kernel_size', 'id'],
                    id_rule='SHA-1 of kernel, RAM disk, second, device tree, each followed by its size; reproduces the boot partition'),
        kernel_section=dict(bytes=len(got[0]), sha256=digest(got[0]), numbers_at=hex(0x80a00000 + page_at), android_kernel_at=hex(first)),
        android=dict(boot_partition_copy_sha256=layout.BACKUP_SHA, kernel_sha256=digest(zimage), ramdisk_sha256=digest(got[1]),
                     device_tree_sha256=digest(got[3]), all_three_unchanged=True),
        fits=dict(partition_bytes=PARTITION_BYTES, image_bytes=len(back), boot_partition_used_until_now=used),
        started_in_emulation_from_the_packed_bytes=dict(unpacked_kernel_sha256=android['unpacked_kernel']['sha256'],
                                                        registers=run['at_kernel'], decisions={k: v for k, (v, _) in asked.items()}),
        default_after_seconds={'Android': receipt['assets']['seconds']}, version_shown=receipt['assets']['version_shown'],
        note=receipt['decision']['note'],
        new_to_the_board=['the panel is put to sleep (picture black, stopped, "display off", "sleep") before the start of the screen, before every way '
                          'out of the menu and when Windows resets or switches off',
                          'ten pages of registers in Windows\' memory map instead of five: if Windows leaves one out, touch and the reset of Windows fail',
                          'the WLAN step together with the menu, and after a restart of Windows without a power cut'],
        display_start_up=dict(ms=shown['this_version']['start_up_ms'], checked='in emulation only; whether the ghosts go shows only after some days of use'),
        wlan=dict(runs='only on the way to Windows', held_on_screen_ms=wlan['held_on_screen_ms'], objects=wlan['objects'], acpi_root_if_the_host_starts=['FACP', 'APIC', 'CSRT', 'SSDT', 'SSDT']),
        acpi_root=receipt_of(TRIAD / 'cpu-ap-desk4/receipt.json')['publisher_replay']['root'], gtdt_published=False,
        boot_target='Android in this image; from the menu, or after a restart of Windows, the TF card (/EFI/BOOT/BOOTARM.EFI on partition 1)',
        needs_on_the_card='\\Windows\\System32\\HalExtTegra2.dll and the OSExtensionDatabase key (card.py apply)',
        reset_service=dict(shutdown='two registers of the power chip over I2C5, as U-Boot\'s driver does it; if the power stays on, as below',
                           every_other_type='a note, then the whole-board reset (PMC MAIN_RST) of the images before',
                           code_same_as_fourth_version='reset' in receipt['fifth_version']['same_objects'], panel_first=True,
                           registers_of_the_chip_written=receipt['windows_ends']['power_off']['registers_of_the_chip_written'],
                           the_same_accesses_switched_this_tablet_off=receipt['windows_ends']['power_off']['switched_this_tablet_off']['record'],
                           reason_if_the_power_stays_on='PMC scratch 115, 0x7000eaec: 4f46, packet, reason, status (reset.c)',
                           code_same_as_baseline_image=False, quick_seconds=receipt['windows_ends']['quick_seconds'],
                           quick_restarts_in_a_row_that_end_in_the_menu=receipt['windows_ends']['quick_limit']),
        top_of_ram=dict(expected_release_mib=mt['memtop']['expected_release_mib'], still_reserved_above='0xfd300000',
                        writes_test_patterns_into_the_reserved_range=True),
        cpu_frequency=dict(from_hz=696000000, to_hz=fq['cpufreq']['to_hz'], nothing_written_unless_nine_checks_hold=True,
                           thermal_protection='none'),
        active_ap_start_experiment='when Windows is chosen in the menu, and after a restart of Windows', cores_powered_at_most=['CPU1', 'CPU2', 'CPU3'],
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
    need(a.verify == OUT.exists() == IMAGE.exists() == SUMS.exists(), 'use --publish once, then --verify')
    with tempfile.TemporaryDirectory(prefix='mocha-ap-merge-6-pack-', dir=os.environ.get('MOCHA_TMP', '/var/tmp')) as tmp:
        data, proof = pack(Path(tmp))
    text = json.dumps(proof, indent=2, ensure_ascii=False) + '\n'
    sums = f'{proof["sha256"]}  {NAME}\n'
    if a.publish:
        others = {p: digest(p.read_bytes()) for p in IMAGE.parent.iterdir()}      # the first four versions and their sums
        IMAGE.open('xb').write(data)
        need(digest(IMAGE.read_bytes()) == proof['sha256'], 'published image differs')
        IMAGE.chmod(0o444)
        SUMS.open('x').write(sums)
        need({p: digest(p.read_bytes()) for p in IMAGE.parent.iterdir() if p not in (IMAGE, SUMS)} == others, 'other files next to the image changed')
        OUT.mkdir()
        (OUT / 'verification.json').open('x').write(text)
    else:
        need(IMAGE.read_bytes() == data and SUMS.read_text() == sums and
             {p.name for p in OUT.iterdir()} == {'verification.json'} and (OUT / 'verification.json').read_text() == text,
             'published image differs')
    print('OK:', 'published' if a.publish else 'verified', IMAGE, proof['bytes'], 'bytes', proof['sha256'])


if __name__ == '__main__':
    main()
