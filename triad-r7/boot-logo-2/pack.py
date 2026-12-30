#!/usr/bin/python3 -B
"""Pack the firmware of build.py on this host. Never touches a device or a card.

Run only after the owner has authorised packing in chat ("授权打包") for THIS image; that was said on 2026-12-30.

The image is laid out as the public one (../wifi-desk4, d12bf10d...): Android boot header, raw link, device tree, no RAM disk.
Its header is taken over and only the length in it changes. The parts are the published ones of build.py: they must be those
of receipt.json. `build.py --verify` makes them again from the sources; it takes four minutes and is a command of its own.

After packing, from the bytes as read back:
  * header and device tree are those of the public image, but for the length
  * the picture out of Windows is not in it, not even a row of it; it is in the public image
  * all starts of check.py run once more, with the code out of this image
  * the call record is at its initial value; the firmware's own block write and erase still return zero
  * it is neither a held image (../EXPERIMENT-HOLDS.md) nor any other image in build/windows-triad-r7
On the board it does everything the public image does: an active AP start, the test and release of the top of RAM, the CPU at
1020 MHz, the clocks and the identity of the WLAN chip, then the program on the card. New is only what is shown and handed over
right before that program starts.
--publish creates build/windows-triad-r7/tf-ap-desk4-logo-2 once; --verify repeats everything and compares.
"""
import argparse, hashlib, importlib.util, json, os, re, struct, sys, tempfile
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
TRIAD = HERE.parent
ROOT = TRIAD.parent
OUT = ROOT / 'build/windows-triad-r7/tf-ap-desk4-logo-2'
NAME = 'mocha-tf-ap-desk4-logo-2.img'
PUBLIC = ROOT / 'build/windows-triad-r7/tf-ap-desk4-wifi-1/mocha-tf-ap-desk4-wifi-1.img'
PINNED = {
    PUBLIC: 'd12bf10d7f2e3181216768f7f9163bb0c82f4ce3bebf16dbc636d7b564bf94d1',
    PUBLIC.with_name('verification.json'): '0150d08f2f51e9ac607bc9d3a0044002b63a2be98cc5b66f8eb78ed4d0464b77',
    HERE / 'build.py': '92e3a42db53d0f6d55b8c7e0cfbf05770471cee2e84749bf38beac984ffdc523', HERE / 'check.py': '0d20df7e59063f1bb2392ee336914b3d7fa956ccc1e505bd7b04ea916f1d6abc', HERE / 'receipt.json': '847ec17163e969b7b50e30701f17005d216a5ad50fc78f48e9ca3f194ba8c234',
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
spec = importlib.util.spec_from_file_location('mocha_logo_build_for_pack', HERE / 'build.py')
logo = importlib.util.module_from_spec(spec)
spec.loader.exec_module(logo)
PAGE, MOST = logo.fw.PAGE, logo.fw.FASTBOOT_MAX_DOWNLOAD


def parts(image, tree_bytes):
    """(header, raw firmware, device tree) of a packed image; nothing may follow but zeros up to the page end."""
    payload, _, disk, _, second, _, _, page, version = struct.unpack_from('<9I', image, 8)
    need(image[:8] == b'ANDROID!' and (disk, second, page, version) == (0, 0, PAGE, 0), 'boot header')
    end = PAGE + payload
    need(len(image) == -(-end // PAGE) * PAGE and not any(image[end:]), 'image length or padding')
    return image[:PAGE], image[PAGE:end - tree_bytes], image[end - tree_bytes:end]


def rows_of_the_picture(data):
    """How many different rows of the picture out of Windows are in data."""
    w, h, rows = logo.check.pixels(logo.check.OLD.read_bytes())
    return sum(row in data for row in {r for r in rows if any(r)}), len({r for r in rows if any(r)})


def pack(work):
    receipt = json.loads((HERE / 'receipt.json').read_text())
    files = {p.name: p.read_bytes() for p in logo.OUT.iterdir()}
    need({n: hashlib.sha256(d).hexdigest() for n, d in files.items()} == receipt['outputs'], 'the parts are not those of receipt.json')
    need(all(sha(ROOT / n) == d for n, d in receipt['sources'].items()), 'a source changed after receipt.json')
    raw, tree, nm = files['firmware.bin'], files['board-touch.dtb'], files['firmware.nm']
    public = PUBLIC.read_bytes()
    old_header, old_raw, old_tree = parts(public, len(tree))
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
    need(len(back) < len(public) and len(back) <= MOST, 'image size')
    need(old_raw == (logo.BEFORE / 'firmware.bin').read_bytes() and hashlib.sha256(new_raw).hexdigest() == receipt['link']['raw_sha256'], 'the two firmwares')
    symbols = {f[2]: (int(f[0], 16), f[1], 0) for f in (x.split() for x in nm.decode().splitlines()) if len(f) == 3}
    at = {n: s[0] for n, s in symbols.items()}
    word = lambda name, n: new_raw[at[name] - at['_start']:][:n]
    need(at['_start'] == 0x80a00000 and at['_end'] == at['_start'] + len(new_raw) and new_tree[:4] == bytes.fromhex('d00dfeed') and
         int.from_bytes(new_tree[4:8], 'big') == len(new_tree), 'the device tree is not where the firmware looks for it')
    was, now = rows_of_the_picture(public), rows_of_the_picture(back)
    need(was[0] == was[1] > 50 and now[0] == 0 and b'boot_logo_bitmap' not in nm, f'the picture out of Windows: {was} {now}')
    (work / 'readback.bin').write_bytes(new_raw)
    starts = logo.check.everything(logo.wd.em.hc, work / 'readback.bin', symbols)
    need(json.loads(json.dumps(starts)) == receipt['starts'], 'the starts out of this image differ from receipt.json')
    need(word(logo.wd.qr.RECORD, logo.wd.d4.ib.SIZE) == (bytes(4) + b'\xff' * 28) * 2, 'call record not at its initial value')
    need(all(word(n, 8) == bytes.fromhex('0000a0e31eff2fe1') for n in ('__wrap_blk_dwrite', '__wrap_blk_derase')), 'the block guards differ')
    holds = set(re.findall(r'\b[0-9a-f]{64}\b', (TRIAD / 'EXPERIMENT-HOLDS.md').read_text()))
    same_size = [p for p in OUT.parent.glob('*/*.img') if p.parent != OUT and p.stat().st_size == len(back)]
    need(HELD <= holds and digest not in holds and digest not in map(sha, same_size), 'held image or an earlier image')
    before = json.loads(PUBLIC.with_name('verification.json').read_text())
    proof = dict(
        format='mocha-tf-ap-desk4-logo-2', image=NAME, bytes=len(back), sha256=digest,
        scope='Host packing and full readback only. Not a board result.', boot_target=before['boot_target'],
        raw_sha256=receipt['link']['raw_sha256'], device_tree_sha256=hashlib.sha256(tree).hexdigest(), link_receipt_sha256=PINNED[HERE / 'receipt.json'],
        against_the_public_image=dict(
            sha256=PINNED[PUBLIC], bytes=len(public), header_equal_but_the_length=True, device_tree_equal=True,
            firmware_replaced=receipt['link']['replaced'], firmware_word_by_word=receipt['link']['compared'],
            rows_of_the_picture_out_of_windows=dict(in_the_public_image=was[0], in_this_image=now[0])),
        started_in_emulation_from_the_packed_bytes={k: len(v) for k, v in starts.items()},
        as_the_public_image=dict(before['as_the_image_in_use'], wlan=before['new_on_the_board']['wlan'], tables=before['new_on_the_board']['tables']),
        not_a_held_image=True, not_an_earlier_image=True, held_images_checked=sorted(holds), hardware_executed=False)
    return image, proof, nm


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument('--publish', action='store_true')
    mode.add_argument('--verify', action='store_true')
    a = ap.parse_args()
    need(a.verify == OUT.exists(), 'use --publish once, then --verify')
    with tempfile.TemporaryDirectory(prefix='mocha-logo2-pack-', dir='/var/tmp') as tmp:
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
