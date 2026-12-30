#!/usr/bin/python3 -B
"""Pack the firmware of build.py on this host. Never touches a device or a card.

Run only after the owner has authorised packing in chat ("授权打包") for THIS image; that was said on 2026-12-30.

The image is laid out as the one before (../boot-logo-2, 53ebbead...): Android boot header, raw link, device tree, no RAM disk.
Its header is taken over and only the length in it changes. The parts are the published ones of build.py: they must be those
of receipt.json. `build.py --verify` makes them again from the sources; it takes five minutes and is a command of its own.

After packing, from the bytes as read back:
  * header and device tree are those of the image before, but for the length
  * the decoder runs once more with the code out of this image: three chips are recognised, without one it goes on
  * all starts of ../boot-logo-2's check.py run once more: the logo is for Windows only
  * the call record is at its initial value; the firmware's own block write and erase still return zero
  * it is neither a held image (../EXPERIMENT-HOLDS.md) nor any other image in build/windows-triad-r7
On the board it does everything the image before does: an active AP start, the test and release of the top of RAM, the CPU at
1020 MHz, the clocks and the identity of the WLAN chip, then the program on the card. New is how the touch chip is looked for, and that
the start goes on without one.
--publish creates build/windows-triad-r7/tf-ap-desk4-touch-any-1 once; --verify repeats everything and compares.
"""
import argparse, hashlib, importlib.util, json, os, re, struct, sys, tempfile, types
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
TRIAD = HERE.parent
ROOT = TRIAD.parent
OUT = ROOT / 'build/windows-triad-r7/tf-ap-desk4-touch-any-1'
NAME = 'mocha-tf-ap-desk4-touch-any-1.img'
LAST = ROOT / 'build/windows-triad-r7/tf-ap-desk4-logo-2/mocha-tf-ap-desk4-logo-2.img'
PINNED = {
    LAST: '53ebbead68fe5ef6197d1194dc3ad73b7228f342832655eeb4c71cf71150354f',
    LAST.with_name('verification.json'): '2ef5019685b933f6f01becb6fa5b681d63ee7300fff294a10fd04c14582c1f57',
    HERE / 'build.py': '8dbf13dbf201810971e5a6cc3924c2e2777ae2007de813423244decb18184e5c', HERE / 'check.py': '50cb2a95ec469fa33bb7a6d3c2edc84349810ebb5fd67504aa453f006a1fcb6d', HERE / 'receipt.json': '3680242120ec2eba161f0099f369fdb869f6687c443d260a446e3e46957c42ce',
    TRIAD / 'EXPERIMENT-HOLDS.md': 'e0f0b2567e7ac744abc382cc20c817c542fdb85f7905388c16ad4815b6011380',
}
HELD = {'d99bde1c65a0ee6c12fe3a846c27fc406b0e19f13cd9271096fbe8025196919e',
        '443166a374c471af0ff0f60fa7c9b061aa3e3308fe1197839c624fe1ddc365fb'}


def need(ok, message):
    if not ok:
        raise SystemExit('FAIL: ' + message)


def sha(path):
    with Path(path).open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


for _path, _digest in PINNED.items():
    need(_path.is_file() and sha(_path) == _digest, f'pinned file changed: {_path}')
spec = importlib.util.spec_from_file_location('mocha_touch_any_build_for_pack', HERE / 'build.py')
touch = importlib.util.module_from_spec(spec)
spec.loader.exec_module(touch)
logo = touch.logo
PAGE, MOST = logo.fw.PAGE, logo.fw.FASTBOOT_MAX_DOWNLOAD


def parts(image, tree_bytes):
    """(header, raw firmware, device tree) of a packed image; nothing may follow but zeros up to the page end."""
    payload, _, disk, _, second, _, _, page, version = struct.unpack_from('<9I', image, 8)
    need(image[:8] == b'ANDROID!' and (disk, second, page, version) == (0, 0, PAGE, 0), 'boot header')
    end = PAGE + payload
    need(len(image) == -(-end // PAGE) * PAGE and not any(image[end:]), 'image length or padding')
    return image[:PAGE], image[PAGE:end - tree_bytes], image[end - tree_bytes:end]


def touch_of(raw, symbols):
    """check.py's decoder() on a firmware of which there is no ELF file: only the bytes and the published list of symbols."""
    place = raw.parent / 'touch'
    place.mkdir()
    (place / 'firmware.bin').write_bytes(raw.read_bytes())
    board = logo.wd.em.hc.board
    before, board.syms = board.syms, lambda elf: symbols
    try:
        return touch.check.decoder(types.SimpleNamespace(R=touch.ab.replay, place=place))
    finally:
        board.syms = before


def pack(work):
    receipt = json.loads((HERE / 'receipt.json').read_text())
    files = {p.name: p.read_bytes() for p in touch.OUT.iterdir()}
    need({n: hashlib.sha256(d).hexdigest() for n, d in files.items()} == receipt['outputs'], 'the parts are not those of receipt.json')
    need(all(sha(ROOT / n) == d for n, d in receipt['sources'].items()), 'a source changed after receipt.json')
    raw, tree, nm = files['firmware.bin'], files['board-touch.dtb'], files['firmware.nm']
    last = LAST.read_bytes()
    old_header, old_raw, old_tree = parts(last, len(tree))
    header = bytearray(old_header)
    struct.pack_into('<I', header, 8, len(raw) + len(tree))
    data = bytes(header) + raw + tree
    image = work / NAME
    image.open('xb').write(data + bytes(-len(data) % PAGE))

    # ---- from here on only what was read back from the two image files counts ----
    back = image.read_bytes()
    digest = hashlib.sha256(back).hexdigest()
    new_header, new_raw, new_tree = parts(back, len(tree))
    need(new_raw == raw and new_tree == tree == old_tree and new_header[:8] + new_header[12:] == old_header[:8] + old_header[12:],
         'readback: firmware, device tree or header')
    need(len(back) <= MOST, 'image size')
    need(old_raw == (touch.BEFORE / 'firmware.bin').read_bytes() and hashlib.sha256(new_raw).hexdigest() == receipt['link']['raw_sha256'], 'the two firmwares')
    symbols = {f[2]: (int(f[0], 16), f[1], 0) for f in (x.split() for x in nm.decode().splitlines()) if len(f) == 3}
    at = {n: s[0] for n, s in symbols.items()}
    word = lambda name, n: new_raw[at[name] - at['_start']:][:n]
    need(at['_start'] == 0x80a00000 and at['_end'] == at['_start'] + len(new_raw) and new_tree[:4] == bytes.fromhex('d00dfeed') and
         int.from_bytes(new_tree[4:8], 'big') == len(new_tree), 'the device tree is not where the firmware looks for it')
    need(all(x in back for x in (b'The touch chip was not recognised', b'MTCH chip: Atmel maXTouch')) and b'was not recognised' not in last, 'the texts of the decoder')
    (work / 'readback.bin').write_bytes(new_raw)
    found = touch_of(work / 'readback.bin', symbols)
    need(json.loads(json.dumps(found)) == receipt['decoder_on_the_image'], 'the decoder out of this image does something else than in receipt.json')
    starts = logo.check.everything(logo.wd.em.hc, work / 'readback.bin', symbols)
    need(json.loads(json.dumps(starts)) == json.loads((touch.LOGO / 'receipt.json').read_text())['starts'], 'the starts out of this image differ from ../boot-logo-2')
    need(word(logo.wd.qr.RECORD, logo.wd.d4.ib.SIZE) == (bytes(4) + b'\xff' * 28) * 2, 'call record not at its initial value')
    need(all(word(n, 8) == bytes.fromhex('0000a0e31eff2fe1') for n in ('__wrap_blk_dwrite', '__wrap_blk_derase')), 'the block guards differ')
    holds = set(re.findall(r'\b[0-9a-f]{64}\b', (TRIAD / 'EXPERIMENT-HOLDS.md').read_text()))
    same_size = [p for p in OUT.parent.glob('*/*.img') if p.parent != OUT and p.stat().st_size == len(back)]
    need(HELD <= holds and digest not in holds and digest not in map(sha, same_size), 'held image or an earlier image')
    before = json.loads(LAST.with_name('verification.json').read_text())
    proof = dict(
        format='mocha-tf-ap-desk4-touch-any-1', image=NAME, bytes=len(back), sha256=digest,
        scope='Host packing and full readback only. Not a board result.', boot_target=before['boot_target'],
        raw_sha256=receipt['link']['raw_sha256'], device_tree_sha256=hashlib.sha256(tree).hexdigest(), link_receipt_sha256=PINNED[HERE / 'receipt.json'],
        against_the_image_before=dict(sha256=PINNED[LAST], bytes=len(last), header_equal_but_the_length=True, device_tree_equal=True,
                                      objects_before_and_now=receipt['link']['objects_before_and_now'], firmware_word_by_word=receipt['link']['compared']),
        in_emulation_from_the_packed_bytes=dict(touch=found, starts={k: len(v) for k, v in starts.items()}),
        as_the_image_before=before['as_the_public_image'],
        not_a_held_image=True, not_an_earlier_image=True, held_images_checked=sorted(holds), hardware_executed=False)
    return image, proof, nm


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument('--publish', action='store_true')
    mode.add_argument('--verify', action='store_true')
    a = ap.parse_args()
    need(a.verify == OUT.exists(), 'use --publish once, then --verify')
    with tempfile.TemporaryDirectory(prefix='mocha-touch-any-pack-', dir='/var/tmp') as tmp:
        image, proof, nm = pack(Path(tmp))
        text = json.dumps(proof, indent=2) + '\n'
        if a.publish:
            stage = OUT.parent / ('.stage-' + OUT.name)
            need(not os.path.lexists(stage), 'stale stage directory')
            stage.mkdir()
            (stage / NAME).write_bytes(image.read_bytes())
            need(sha(stage / NAME) == proof['sha256'], 'published image differs')
            (stage / 'firmware.nm').write_bytes(nm)
            (stage / 'verification.json').write_text(text)
            stage.rename(OUT)
        else:
            need(sha(OUT / NAME) == proof['sha256'] and (OUT / 'firmware.nm').read_bytes() == nm and (OUT / 'verification.json').read_text() == text, 'published image differs')
    print('OK:', 'published' if a.publish else 'verified', NAME, proof['bytes'], 'bytes', proof['sha256'])


if __name__ == '__main__':
    main()
