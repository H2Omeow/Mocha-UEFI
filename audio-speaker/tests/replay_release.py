#!/usr/bin/python3 -B
"""Replay the released R6 speaker SYS against the pinned linked-image fixtures."""
import argparse
from hashlib import sha256
import io
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile

import pefile
import unicorn

sys.dont_write_bytecode = True
import pinned_arm

RELEASE = 'c301e89bcdd83d74a3930d90c8d9315dd1cd55b9ce45a1a7757cd5e79b8e4886'
HOST = '975642319b96ce4f7c6f9f4cba44f5b1037097514623aad07e928c551d537962'
SIGNED = '69cf582bc674a4eb300e8fc21f48067aa5fb93f8efed364f787e62a17f78d07d'
LINKED = '23a7e2e286e152de054a95b70b67ea454c4497d6e7210f6691eafffd87c92acc'
SUITE = 'e8a3fad3fda5b384611e277cc44e4403c065a6871e0827184a80c7d88cd65224'
COMPANIONS = {
    'MochaAud.map': 'ef0164fc182f95382217f6844c22687f183ddb8c97ac3d111e18409d9e565671',
    'arm-layout.json': 'd794fe142938b14e77471f17ed49b3df1627613b6970375cbebb7ead0d5cec63',
}
MEMBER = 'drivers/audio/MochaAud.sys'


def digest(data):
    return sha256(data).hexdigest()


def verify(data, pin, name):
    if digest(data) != pin:
        raise ValueError('SHA-256 mismatch: ' + name)
    return data


def archive(path, pin):
    return ZipFile(io.BytesIO(verify(path.read_bytes(), pin, str(path))))


def sections(image):
    return [(s.Name, s.VirtualAddress, s.Misc_VirtualSize, s.SizeOfRawData,
             s.Characteristics, s.get_data()) for s in image.sections]


def replay(release_path, host_path, companion_dir):
    if not __debug__:
        raise RuntimeError('Run with Python assertions enabled')
    suite_path = Path(pinned_arm.__file__)
    suite_bytes = verify(suite_path.read_bytes(), SUITE, suite_path.name)
    with archive(release_path, RELEASE) as z, archive(host_path, HOST) as h:
        assert z.namelist().count(MEMBER) == h.namelist().count(MEMBER) == 1
        signed = verify(z.read(MEMBER), SIGNED, 'release ' + MEMBER)
        linked = verify(h.read(MEMBER), LINKED, 'host ' + MEMBER)
        assert json.loads(h.read('receipts/audio-build.json'))['sys_sha256'] == LINKED
        assert h.read('source/audio-speaker/tests/pinned_arm.py') == suite_bytes
    actual = pefile.PE(data=signed)
    original = pefile.PE(data=linked)
    for image in (actual, original):
        assert image.FILE_HEADER.Machine == 0x1c4 and image.OPTIONAL_HEADER.Magic == 0x10b
    for field in ('ImageBase', 'SizeOfImage', 'AddressOfEntryPoint', 'SectionAlignment', 'Subsystem'):
        assert getattr(actual.OPTIONAL_HEADER, field) == getattr(original.OPTIONAL_HEADER, field), field
    assert sections(actual) == sections(original), 'released executable sections differ from the MAP companion'
    cert = actual.OPTIONAL_HEADER.DATA_DIRECTORY[4]
    assert cert.Size > 8 and 0 < cert.VirtualAddress <= len(signed) - cert.Size
    # The original suite loads this fixed relative path. Give it release bytes and
    # an independent release hash in a private fixture, never relabel the linked build receipt.
    with TemporaryDirectory(prefix='mocha-r6-speaker-') as tmp:
        d = Path(tmp)
        (d/'unsigned').mkdir()
        (d/'unsigned/MochaAud.sys').write_bytes(signed)
        (d/'build.json').write_text(json.dumps({'sys_sha256': SIGNED, 'origin': MEMBER}))
        for name, pin in COMPANIONS.items():
            (d/name).write_bytes(verify((companion_dir/name).read_bytes(), pin, name))
        cases = pinned_arm.suite(d)
    assert len(cases) == 29 and all(c['status'] == 'pass' for c in cases.values())
    return dict(result='pass', archive_sha256=RELEASE, member=MEMBER,
                executed_sys_sha256=SIGNED, linked_sys_sha256=LINKED, host_inputs_zip_sha256=HOST,
                certificate_directory_bytes=cert.Size, all_mapped_sections_equal=True,
                mapped_sections=[s.Name.rstrip(bytes(1)).decode() for s in actual.sections],
                companion_sha256=COMPANIONS, suite_sha256=SUITE, runner_sha256=digest(Path(__file__).read_bytes()),
                backend='Unicorn ' + unicorn.__version__ + ' / ARM Thumb-2', pefile_version=pefile.__version__,
                boundary='Released speaker driver instructions; synthetic timer, kernel, MMIO, clock, DMA residue, RT and amplifier responses. No Windows/PnP, hardware, acoustic or actual stereo-output test.',
                physical_hardware_tested=False, windows_guest_tested=False, acoustic_validation=False,
                case_count=len(cases), cases=cases)


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    for key in ('release_zip', 'host_inputs_zip', 'companion_dir', 'report'):
        p.add_argument(key, type=Path)
    args = p.parse_args()
    result = replay(args.release_zip, args.host_inputs_zip, args.companion_dir)
    with args.report.open('x', encoding='utf-8') as out:
        json.dump(result, out, indent=2)
        out.write('\n')
    print(f"{result['case_count']} signed ARMNT speaker model cases passed; {args.report}")
