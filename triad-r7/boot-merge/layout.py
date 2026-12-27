#!/usr/bin/python3 -B
"""What stands in the kernel section of the merged boot image, and the backup of the boot partition it is made from.

  firmware | its device tree | zeros to the next 4 KiB | page with the numbers (struct mocha_android in merge.h)
  | Android's zImage | zeros to the next 16 bytes | end mark

Android's RAM disk and device tree are not here: they stay the RAM disk and device tree sections of the boot image,
unchanged, so the boot loader treats them as it always does.

Used by build.py, check_android.py and, later, the script that packs the image. Writes nothing.
"""
import hashlib, struct, sys
from pathlib import Path

sys.dont_write_bytecode = True
PAGE = 0x800                                     # of the boot image
ALIGN, MARK, END = 0x1000, b'MOCHA-ANDROID-1\0', b'MOCHA-ANDROID-E\0'          # merge.h
FIRMWARE_AT, RAMDISK_AT, TREE_AT = 0x80a00000, 0x82000000, 0x83400000            # where the boot loader puts things
MOVE = 0x800000                                  # start.c copies this much if it is started somewhere else
ZIMAGE_MAGIC = 0x016f2818
M32 = 0xffffffff

# The copy of the tablet's boot partition. Outside the project, only read, never copied into it.
BACKUP = Path.home() / 'mocha-boot-backup/2026-12-23/boot.img'
BACKUP_SHA = '943f5224e49e96aa82941522d8b3cfbc2caa3856f0e34f4d7597eabb37569f89'


def require(ok, message):
    if not ok:
        raise ValueError(message)


def up(n, to):
    return -(-n // to) * to


def kernel_section(firmware, own_tree, zimage):
    """(the section, offset of Android's zImage in it)"""
    require(own_tree[:4] == b'\xd0\x0d\xfe\xed' and struct.unpack_from('>I', own_tree, 4)[0] == len(own_tree),
            'the firmware\'s own device tree')
    magic, start, end = struct.unpack_from('<3I', zimage, 0x24)
    require((magic, start, end) == (ZIMAGE_MAGIC, 0, len(zimage)), 'zImage header: not one that runs at any address')
    page = up(len(firmware) + len(own_tree), ALIGN)
    kernel_at = ALIGN
    end_at = up(kernel_at + len(zimage), 16)
    numbers = MARK + struct.pack('<4I', kernel_at, len(zimage), end_at, ~(kernel_at + len(zimage) + end_at) & M32)
    out = (firmware + own_tree).ljust(page, b'\0') + numbers.ljust(kernel_at, b'\0') + zimage
    out = out.ljust(page + end_at, b'\0') + END
    require(len(out) <= MOVE and FIRMWARE_AT + len(out) <= RAMDISK_AT, f'the kernel section is too large: {len(out)}')
    return out, page + kernel_at


def android(path=BACKUP):
    """The parts of the boot partition: kernel, RAM disk, device tree, command line."""
    require(path.is_file(), f'missing (only read, never copied): {path}')
    data = path.read_bytes()
    require(hashlib.sha256(data).hexdigest() == BACKUP_SHA and data[:8] == b'ANDROID!', 'the boot partition backup')
    ksize, _, rsize, _, ssize, _, _, page, tsize = struct.unpack_from('<9I', data, 8)
    require(page == PAGE and not ssize, 'boot image header')
    at, parts = page, []
    for size in (ksize, rsize, tsize):
        parts.append(data[at:at + size])
        at += up(size, page)
    want = hashlib.sha1()
    for part in (parts[0], parts[1], b'', parts[2]):
        want.update(part + struct.pack('<I', len(part)))
    require(data[576:596] == want.digest(), 'boot image id')
    return dict(kernel=parts[0], ramdisk=parts[1], tree=parts[2], cmdline=data[64:576].split(b'\0')[0], name=data[48:64],
                header=data[:page])


if __name__ == '__main__':
    raise SystemExit(__doc__)
