"""Bind the archived Dec 9 endpoint observation to members of its transferred image."""
import hashlib
import json
from pathlib import Path
import runpy
import sys
import tempfile


TRIAD = Path(__file__).resolve().parents[1]
ROOT = TRIAD.parent
FIELD = '2026-12-09-audio-live-1-field.json'
BUILD = 'audio-channel-source/build.json'
HELPER = 'windows-desktop/touch-pe/media.py'
READER_SOURCE = 'triad-r7/endpoint-owner/win_reader.c'
FIELD_SHA = 'c4e50af1f00f53226076c8acc02f09b69859e47254b1a034843d1a8edae6194c'
BUILD_SHA = '430ec601ebf8951af9139c0cf92d64033c5f4c58061f241ec91c0b40227e825f'
HELPER_SHA = 'ef30b9c824208b41121a5360088d66218ca0ba5e6d9bcc28bd3f612769f4d187'
REPLAY = {
    'MMDevAPI.dll': '591bc3742896c9cbd8e1349a246cd05f0de91277c61394df5727d75c5736967c',
    'msvcrt.dll': '80ddf3ea896100e7c3733ba8b13913396f838611c3fb51b07cd68a492902b9f9',
}
RAW_DLLS = {
    'MMDevAPI.dll': 'ee1d4210077c5c624668c3902fe2ab4e407c9e450ce88cc7f6a2e67097611257',
    'msvcrt.dll': 'b42cf4da66c449169b857a4bb9ba268cb55636f38302b44083b945665e4c2e68',
}
ENDPOINT = '{0.0.0.00000000}.{018a4fd8-e97e-494b-9e60-9106b3457d28}'


def equal(actual, expected, label):
    if actual != expected:
        raise ValueError(f'{label}: expected {expected!r}, got {actual!r}')


def checked(data, pin, label):
    actual = hashlib.sha256(data).hexdigest()
    equal(actual, pin, label)
    return actual


def measure() -> dict:
    """Read local regular files and return JSON-safe evidence. Scratch stays in the repo."""
    records = {}

    def record(name, pin):
        path = (TRIAD / name).resolve()
        raw = path.read_bytes()
        records[str(path.relative_to(ROOT))] = checked(raw, pin, name)
        return json.loads(raw)

    field = record(FIELD, FIELD_SHA)
    session = field['same_session']
    boot = record(session['boot_receipt'], session['boot_receipt_sha256'])
    host = boot['host_image']
    audit = record(host['media_audit'], host['media_audit_sha256'])
    build = record(BUILD, BUILD_SHA)
    equal((boot['action']['sending_acknowledged'], boot['action']['booting_acknowledged'],
           boot['action']['exit_code']), (True, True, 0), 'RAM transfer acknowledgement')
    endpoint = field['runtime']['endpoint']
    equal((endpoint['board_render_id'], endpoint['public_GetState'], endpoint['registry_DeviceState'],
           endpoint['registry_type'], endpoint['reader_checked_same_endpoint_and_state_twice']),
          (ENDPOINT, '0x00000004', '0x00000004', 'REG_DWORD', True), 'photographed endpoint')

    source = (ROOT / READER_SOURCE).read_bytes()
    reader_sha = checked(source, build['sources'][READER_SOURCE], READER_SOURCE)
    helper = ROOT / HELPER
    checked(helper.read_bytes(), HELPER_SHA, HELPER)
    old_path, old_bytecode = sys.path[:], sys.dont_write_bytecode
    try:
        media = runpy.run_path(str(helper))
    finally:
        sys.path[:] = old_path
        sys.dont_write_bytecode = old_bytecode

    image = (TRIAD / host['path']).resolve()
    image_sha = media['sha'](image)
    image_size = image.stat().st_size
    equal((image.name, image_sha, image_size), (audit['image'], audit['sha256'], audit['bytes']), 'media audit')
    equal((image_sha, image_size), (host['sha256'], host['bytes']), 'transfer receipt')
    equal(image_sha, session['host_image_sha256'], 'field image link')
    offset = audit['layout']['disk_offset']
    volume = media['fat_volume'](image, offset)
    with tempfile.TemporaryDirectory(dir=ROOT, prefix='.property-field-') as scratch:
        wim = Path(scratch) / 'boot.wim'
        media['copy_wim'](volume, wim)
        wim.chmod(0o400)
        wim_sha = media['sha'](wim)
        index = media['wim_index'](wim)
        size = wim.stat().st_size
        equal((wim_sha, size, index), (audit['wim_sha256'], audit['wim_bytes'], audit['wim_index']), 'packaged WIM')
        equal(wim_sha, session['wim_sha256'], 'field WIM link')

        def member(path, pin):
            raw = media['wim_file'](wim, path)  # Image 1, extract to stdout.
            return {'path': path, 'bytes': len(raw), 'sha256': checked(raw, pin, path)}

        # The replay pins identify PE memory-mapped images, not raw WIM file bytes.
        # Keep both identities explicit; never present a mapped digest as raw extraction.
        import pefile
        dlls = {}
        for name, mapped_pin in REPLAY.items():
            path = 'Windows/System32/' + name
            raw = media['wim_file'](wim, path)
            with pefile.PE(data=raw) as pe:
                mapped = pe.get_memory_mapped_image()
                mapped_sha = checked(mapped, mapped_pin, path + ' mapped image')
                image_base, mapped_size = pe.OPTIONAL_HEADER.ImageBase, pe.OPTIONAL_HEADER.SizeOfImage
            dlls[name] = {'path': path, 'bytes': len(raw), 'sha256': checked(raw, RAW_DLLS[name], path),
                          'mapped_image_bytes': len(mapped), 'mapped_image_sha256': mapped_sha,
                          'mapped_image_base': hex(image_base), 'mapped_image_size': hex(mapped_size)}
        reader = member('MochaTriad/AUSTATE.EXE', build['sha256'])
        equal(reader['sha256'], field['preboot_readback']['member_sha256'][reader['path']], 'field reader pin')

    return {
        'records_sha256': records, 'source_sha256': {HELPER: HELPER_SHA, READER_SOURCE: reader_sha},
        'image': {'path': str(image.relative_to(ROOT)), 'bytes': image_size, 'sha256': image_sha},
        'wim': {'path': 'sources/boot.wim', 'disk_offset': offset, 'bytes': size, 'sha256': wim_sha, **index},
        'dlls': dlls, 'matches_replay_mapped_image_pins': True,
        'dll_hash_basis': 'raw WIM bytes and PE memory-mapped image separately SHA-256 pinned',
        'endpoint': endpoint,
        'reader_contract': {'binary': reader, 'basis': 'packaged binary matched to pinned reader build and source',
                            'call': 'IMMDevice_OpenPropertyStore(device, STGM_READ, &store)',
                            'property': 'DEVPKEY_Device_InstanceId'},
        'scope': {'field_basis': session['basis'], 'on_screen_image_digest': session['on_screen_image_digest'],
                  'actual_acl_measured': False, 'read_write_call_observed_on_device': False},
    }


if __name__ == '__main__':
    print(json.dumps(measure(), indent=2, sort_keys=True))
