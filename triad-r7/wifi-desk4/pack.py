#!/usr/bin/python3 -B
"""Pack the desktop firmware with the WLAN step (README.md) on this host. Never touches a device or a card.

Run only after the owner has authorised packing in chat ("授权打包") for THIS image.

The image is an Android boot header + the raw link + the device tree, laid out as the image in use now
(../cpu-freq-1020-2, e0d66e76...): its header is taken over and only the length in it changes. No RAM disk:
Windows comes from the TF card. Before packing, build.py's build() runs again and must equal receipt.json, and
the published parts must equal the fresh ones. After packing, from the files as read back:
  * header and device tree are those of the image in use, but for the length
  * the firmware in this image against the firmware in that one, word by word (build.py, compare()): equal or
    moved, but one call in start_windows and three lengths
  * what wifi.c adds is there once: its text, the SSDT, the list of 32 kHz registers; the call record is at its
    initial value; the firmware's own block write and erase still return zero
  * it is neither a held image (../EXPERIMENT-HOLDS.md) nor any other image in build/windows-triad-r7
On the board this image does everything the image in use does: an active AP start, the test and release of the top
of RAM, the CPU at 1020 MHz, then the installed Windows, which writes to the card. New: it sets three PMIC
registers (32 kHz outputs), powers the WLAN module off and on, resets its host and reads its identity.
--publish creates build/windows-triad-r7/tf-ap-desk4-wifi-1 once; --verify repeats everything in scratch and
compares with the published image and its verification.json.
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
OUT = ROOT / 'build/windows-triad-r7/tf-ap-desk4-wifi-1'
NAME = 'mocha-tf-ap-desk4-wifi-1.img'
IN_USE = ROOT / 'build/windows-triad-r7/tf-ap-desk4-freq1020-2/mocha-tf-ap-desk4-freq1020-2.img'
PINNED = {
    IN_USE: 'e0d66e761545f0e574ddcbf373a26512e845e28fed1e1ac2c1d0005cd66b9f7a',
    HERE / 'build.py': '87ee8d370d26b2de764333f0dd9f4505ca3bf0beb64799f02c332e52da991f31',
    HERE / 'receipt.json': '91b8085ea807877ec07782153e1c9ce16153bf0ce222a8b375f20f547cdde2fb',
    HERE / 'tables-test.json': '417033768d9c25a05b6a1347866d23bc9ddb79648a5520b42368eb9a915e7b7e',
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

spec = importlib.util.spec_from_file_location('mocha_wifi_desk4_build_for_pack', HERE / 'build.py')
wd = importlib.util.module_from_spec(spec)
spec.loader.exec_module(wd)
PAGE = wd.fw.PAGE


def parts(image, tree_bytes):
    """(header, raw firmware, device tree) of a packed image; nothing may follow but zeros up to the page end."""
    payload, _, disk, _, second, _, _, page, version = struct.unpack_from('<9I', image, 8)
    need(image[:8] == b'ANDROID!' and (disk, second, page, version) == (0, 0, PAGE, 0), 'boot header')
    end = PAGE + payload
    need(len(image) == -(-end // PAGE) * PAGE and not any(image[end:]), 'image length or padding')
    return image[:PAGE], image[PAGE:end - tree_bytes], image[end - tree_bytes:end]


def pack(work):
    scratch = work / 'link'
    scratch.mkdir()
    with contextlib.redirect_stdout(sys.stderr):
        result, files = wd.build(scratch)
    receipt = json.loads((HERE / 'receipt.json').read_bytes())
    need(json.loads(json.dumps(result)) == receipt, 'fresh build differs from receipt.json')
    need({p.name: p.read_bytes() for p in wd.OUT.iterdir()} == files, 'published parts differ from the fresh build')
    raw, tree, nm = files['firmware.bin'], files['board-touch.dtb'], files['firmware.nm']
    old_header, old_raw, old_tree = parts(IN_USE.read_bytes(), len(tree))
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
    need(len(back) == receipt['desk4']['desktop_layout']['image_bytes_if_packed'] <= wd.fw.FASTBOOT_MAX_DOWNLOAD, 'image size')
    need(hashlib.sha256(old_raw).hexdigest() == receipt['baseline']['raw_sha256'], 'firmware in the image in use')
    was = wd.Image(old_raw, (scratch / 'wifi-control/desk4.elf').read_bytes(), (wd.FQOUT / 'firmware.nm').read_text())
    now = wd.Image(new_raw, (scratch / 'firmware.elf').read_bytes(), nm.decode())
    count, other = wd.compare(was, now)
    need(count == receipt['link']['whole_image_compared'] and
         sorted(x[0] for x in other) == ['_image_copy_end_ofs', '_rel_dyn_end_ofs', '_rel_dyn_start_ofs', 'start_windows'],
         f'firmware against the image in use: {other[:9]}')

    at = {f[2]: int(f[0], 16) for f in (x.split() for x in nm.decode().splitlines()) if len(f) == 3}
    need(at['_start'] == 0x80a00000 and at['_end'] == at['_start'] + len(new_raw) and new_tree[:4] == bytes.fromhex('d00dfeed') and
         int.from_bytes(new_tree[4:8], 'big') == len(new_tree), 'the device tree is not where the firmware looks for it')
    aml = (wd.WIFI_OUT / 'SDC1.aml').read_bytes()
    need(new_raw.count(aml) == 1 and now.part(at['sdc1_ssdt'], len(aml)) == aml and
         now.part(at['mw_clk32k'], 9) == bytes(x for r in wd.em.ORDER for x in (r, *wd.em.WANT[r])) and
         all(new_raw.count(t) == 1 and not old_raw.count(t) for t in (b'MWF 32 kHz clocks', b'MWF clk=%x', b'WLAN: chip %04x:%04x answered')),
         'the new parts are not in the image once')
    need(now.part(at[wd.qr.RECORD], wd.d4.ib.SIZE) == (bytes(4) + b'\xff' * 28) * 2, 'call record not at its initial value')
    need(all(now.part(at[n], 8) == bytes.fromhex('0000a0e31eff2fe1') for n in ('__wrap_blk_dwrite', '__wrap_blk_derase')),
         'the block guards differ')
    holds = set(re.findall(r'\b[0-9a-f]{64}\b', (TRIAD / 'EXPERIMENT-HOLDS.md').read_text()))
    same_size = [p for p in OUT.parent.glob('*/*.img') if p.parent != OUT and p.stat().st_size == len(back)]
    need(HELD <= holds and digest not in holds and digest not in map(sha, same_size), 'held image or an earlier image')
    proof = dict(
        format='mocha-tf-ap-desk4-wifi-1', image=NAME, bytes=len(back), sha256=digest,
        scope='Host packing and full readback only. Not a board result.',
        boot_target='external SD GPT ESP (/EFI/BOOT/BOOTARM.EFI on partition 1 of the TF card)',
        raw_sha256=receipt['link']['raw_sha256'], device_tree_sha256=hashlib.sha256(tree).hexdigest(),
        link_receipt_sha256=PINNED[HERE / 'receipt.json'], windows_takes_the_table=PINNED[HERE / 'tables-test.json'],
        against_the_image_in_use=dict(
            sha256=PINNED[IN_USE], board='in use since 2026-12-22 01:41: 1.02 GHz, 4 CPUs, 1.94 GB (read by the owner)',
            header_equal_but_the_length=True, device_tree_equal=True, firmware_word_by_word=count,
            firmware_differences=sorted(x[0] for x in other)),
        new_on_the_board=dict(
            pmic_registers={hex(r): dict(mask=hex(wd.em.WANT[r][0]), value=hex(wd.em.WANT[r][1])) for r in wd.em.ORDER},
            wlan='module power off and on, SDMMC1 host reset, SDIO identity read, both once more; nothing is downloaded to the chip',
            tables='one more SSDT (SDC1) if the last host start succeeded', extra_seconds='about 5.5, at most about 9.5',
            card_change_needed=False),
        as_the_image_in_use=dict(
            active_ap_start_experiment=True, cores_powered_at_most=['CPU1', 'CPU2', 'CPU3'], top_of_ram_tested_and_released_if_good=True,
            cpu_hz=1020000000, thermal_protection='none', windows_started=True, windows_writes_the_card=True,
            firmware_block_write_erase_return_zero=True, signed_boot_manager_replaced=False),
        not_a_held_image=True, not_an_earlier_image=True, held_images_checked=sorted(holds), hardware_executed=False)
    return image, proof, nm


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument('--publish', action='store_true')
    mode.add_argument('--verify', action='store_true')
    a = ap.parse_args()
    need(a.verify == OUT.exists(), 'use --publish once, then --verify')
    with tempfile.TemporaryDirectory(prefix='mocha-ap-wifi-pack-', dir='/var/tmp') as tmp:
        image, proof, nm = pack(Path(tmp))
        if a.publish:
            stage = OUT.parent / ('.stage-' + OUT.name)
            need(not os.path.lexists(stage), 'stale stage directory')
            stage.mkdir()
            shutil.copyfile(image, stage / NAME)
            need(sha(stage / NAME) == proof['sha256'], 'published image differs')
            (stage / 'firmware.nm').write_bytes(nm)
            (stage / 'verification.json').write_text(json.dumps(proof, indent=2) + '\n')
            stage.rename(OUT)
        else:
            need(sha(OUT / NAME) == proof['sha256'] and (OUT / 'firmware.nm').read_bytes() == nm and
                 json.loads((OUT / 'verification.json').read_bytes()) == proof, 'published image differs')
    print('OK:', 'published' if a.publish else 'verified', NAME, proof['bytes'], 'bytes', proof['sha256'])


if __name__ == '__main__':
    main()
