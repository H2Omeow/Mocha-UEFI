#!/usr/bin/env python3
"""File-only round trip with an empty FAT32 ESP; no WIM or OS is used."""
import hashlib
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
from link_board import fw, require, sha
from pack_winpe import pack


def run(work, parts, receipt):
    require(work.is_relative_to('/dev/shm') and not receipt.exists(), 'Private temporary work and a fresh receipt required')
    layout = json.loads((parts/'layout.json').read_bytes())
    with tempfile.TemporaryDirectory(prefix='empty-pack-', dir=work) as folder:
        d = Path(folder)
        disk, image = d/'only-empty-gpt.bin', d/'not-bootable.img'
        with disk.open('xb') as f:
            f.truncate(268435456)
        subprocess.run(['/usr/sbin/sgdisk','--clear','--disk-guid=7ca15dc8-8039-4f73-9c17-61dc2675673e',
                        '--new=1:2048:264191','--typecode=1:ef00','--change-name=1:EMPTY',
                        '--partition-guid=1:3379a877-c319-46ea-ba68-ba7b65046e59',disk],check=True, capture_output=True)
        subprocess.run(['/usr/sbin/mkfs.fat','-F','32','-S','512','-h','2048','--invariant','-n','BOARDTEST',
                        '--offset','2048',disk,'131072'],check=True, capture_output=True)
        result = pack(parts,disk,image)
        require(result['disk_sha256'] == sha(disk) and result['image_sha256'] == sha(image), 'Packer hash mismatch')
        offset = layout['disk_offset']
        with image.open('rb') as f:
            head = f.read(offset)
            h = hashlib.sha256()
            for _ in range(64):
                buf = f.read(4 << 20)
                require(len(buf) == 4 << 20, 'Short disk readback')
                h.update(buf)
            tail = f.read()
        require(head == (parts/'firmware-prefix.bin').read_bytes() and tail == (parts/'firmware-suffix.bin').read_bytes() and
                h.hexdigest() == result['disk_sha256'] and image.stat().st_size==269516800, 'Packed boundaries changed')
        try:
            pack(parts,disk,image)
        except ValueError as exc:
            require('Output already exists:' in str(exc), 'Unexpected re-pack error')
        else:
            raise ValueError('Packer overwrote an existing file')
        # Keep only the written receipt. The explicitly empty media must not be confused with a release image.
        result.pop('image')
        result.update(all_three_extents_read_back=True, existing_output_rejected=True, contains_wim=False,
                      output_retained=False, header_version=struct.unpack_from('<I',head,40)[0],
                      android_header_id_hex=head[576:608].hex(), boundary='file format/extent checks only')
        fw.write_json(receipt,result)
        print(json.dumps(result,indent=2))


if __name__=='__main__':
    run(*(Path(p).resolve() for p in sys.argv[1:]))
