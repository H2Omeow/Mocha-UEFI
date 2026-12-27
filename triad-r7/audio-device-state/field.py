"""Read the two December 5 Details 8 records and the audio members of their RAM WIMs."""
import hashlib
import json
from pathlib import Path
import runpy
import sys
import tempfile


TRIAD = Path(__file__).resolve().parents[1]
ROOT = TRIAD.parent
CAPTURES = (
    ('state-origin', '02bdbfba86990ff4a57077b78d93a56a8203b967692de2d3a506842310befe68',
     'audio-state-origin/build.json'),
    ('cpu-mp-channel', '2f42a3b46052c879bb339924cc7be00bedc551ba0c1be95588e9c117ecf73706',
     'audio-channel-source/build.json'),
)
PROOF_RECEIPT = 'audio-enumerator-lookup/evidence.json'
PROOF_RECEIPT_SHA = '394626c5a9f49f606900632c20d3d0e09d693c8fcb41144aae1e1d0759d30435'
SYSTEM_DLLS = ('MMDevAPI.dll', 'msvcrt.dll')
READER, MENU, DRIVER = 'AUSTATE.EXE', 'TRIAD.EXE', 'Drivers/Audio/MochaAud.sys'


def equal(actual, expected, label):
    if actual != expected:
        raise ValueError(f'{label}: expected {expected!r}, got {actual!r}')


def digest(data):
    return hashlib.sha256(data).hexdigest()


def record(name, expected):
    raw = (TRIAD / name).read_bytes()
    equal(digest(raw), expected, name)
    return json.loads(raw)


def system_dlls(media, wim, expected):
    result = {}
    for name in SYSTEM_DLLS:
        member = 'Windows/System32/' + name
        raw = media['wim_file'](wim, member)
        sha = digest(raw)
        equal(sha, expected[name], member)
        result[name] = {'path': member, 'bytes': len(raw), 'sha256': sha}
    return result


def proof_source(media):
    receipt = record(PROOF_RECEIPT, PROOF_RECEIPT_SHA)
    runner = 'audio-enumerator-lookup/proof.py'
    loader = 'audio-host-decision/inputs.py'
    pins = {runner: receipt['source_sha256']['proof.py'], loader: receipt['source_sha256'][loader]}
    for name, pin in pins.items():
        equal(media['sha'](TRIAD / name), pin, name)
    # The pinned runner's measure() calls this loader's dll() on image 1 of install.wim.
    # Independently extract from those source bytes without constructing emulator objects.
    path = '../.deps/windows-media/15035-arm32/sources/install.wim'
    wim = (TRIAD / path).resolve()
    sha = media['sha'](wim)
    equal({'image': 1, 'sha256': sha}, receipt['wim'], path)
    dlls = system_dlls(media, wim, receipt['dll_sha256'])
    return {'source_sha256': pins, 'receipt': PROOF_RECEIPT, 'receipt_sha256': PROOF_RECEIPT_SHA,
            'wim': {'path': path, 'index': 1, 'sha256': sha}, 'dlls': dlls,
            'lookup_fixture_samDesired': receipt['registry_args']['samDesired']}


def speaker_screen(session):
    screen = record(session['first_screen'], session['first_screen_sha256'])
    equal(screen['transport']['receipt_sha256'], session['boot_receipt_sha256'], 'Details 2 boot')
    equal(screen['transport']['host_image_sha256'], session['host_image_sha256'], 'Details 2 image')
    row = screen['speaker_snapshot']
    equal(screen['not_established_by_photo']['typed_endpoint_DeviceState'], None, 'Details 2 raw value')
    return {'record': session['first_screen'], 'sha256': session['first_screen_sha256'],
            'selection': row['selection'], 'system_render_states': row['system_render_states'],
            'fresh_route': row['fresh_route'], 'native_exit': row['native_exit'],
            'typed_board_DeviceState': None, 'playback_performed': row['playback_performed']}


def build_sources(media, name, pin, reader_sha, channel):
    build = record(name, pin)
    equal(build['sha256'], reader_sha, 'build vs. packaged reader')
    # These are the source inputs relevant to endpoint attribution, state reads and the history boundary.
    names = ['av-pe-r6/audio-details/board.c', 'triad-r7/endpoint-owner/owner.h',
             'triad-r7/endpoint-owner/owner.c', 'triad-r7/endpoint-owner/win_reader.c',
             'triad-r7/audio-presence/presence.c', 'triad-r7/audio-state-origin/reader.c',
             'triad-r7/audio-state-origin/history.c']
    if channel:
        names += ['triad-r7/audio-channel-source/channel.h', 'triad-r7/audio-channel-source/build.py']
    pins = {}
    for rel in names:
        pins[rel] = media['sha'](ROOT / rel)
        equal(pins[rel], build['sources'][rel], rel)
    return {'record': name, 'sha256': pin, 'source_sha256_from_project_root': pins}


def history(photo, channel):
    observed, reader = photo['observed'], photo['reader_interpretation']
    equal((observed['public_GetState'], observed['registry_DeviceState'], reader['registry_type']),
          ('0x00000004', '0x00000004', 'REG_DWORD'), 'photographed state pair')
    equal((observed['verified_report'], observed['board_render_id_printed'], observed['board_instance'],
           observed['driver_version'], observed['cfgret'], observed['problem']),
          (True, True, r'ACPI\MOCH0002\0', '0.2.0.0', 0, 0), 'guarded board render endpoint')
    equal((observed['selection'], observed['native_status'], observed['native_exit'],
           observed['launcher_native_exit'], observed['scanned'], observed['matched'], observed['shown']),
          ('4 Details > 8 Audio state origin', 'INCOMPLETE', 21, 21, 0, 0, 0), 'history boundary')
    if channel:
        equal((observed['event65'], observed['EventLog_service_state'], observed['channel_enabled'],
               observed['channel_file_win32'], observed['EvtQuery_error'], reader['called_EvtNext']),
              ('QUERY_FAILED', 4, 1, 2, 50, False), 'named channel query')
        rechecked = reader['same_board_endpoint_and_state_at_two_checks']
        playback = photo['playback_attempted_by_this_reader']
        source = {'query_channel': reader['query_channel'], 'query_flags': reader['query_flags'],
                  'called_EvtQuery': True, 'called_EvtNext': reader['called_EvtNext']}
    else:
        equal((observed['event65'], observed['RAM_EVTX_attributes_error'],
               reader['checked_eventlog_service'], reader['called_EvtQuery']),
              ('FILE_UNAVAILABLE', 2, False, False), 'fixed file lookup')
        rechecked = reader['same_endpoint_and_state_at_two_checks']
        playback = photo['playback_attempted']
        source = {'fixed_ram_file': reader['fixed_ram_file'], 'checked_eventlog_service': False,
                  'called_EvtQuery': False, 'called_EvtNext': False}
    equal((rechecked, playback), (True, False), 'state recheck and playback')
    return {'observed': observed, 'public_state': reader['public_state'], 'raw_type': reader['registry_type'],
            'equal_endpoint_and_values_before_after_history': rechecked, 'history_source': source,
            'playback_attempted_by_reader': playback}


def packaged_audio(media, work, image, audit, package, reader_sha, expected):
    disk = audit['layout']['disk_offset']
    volume = media['fat_volume'](image, disk)
    with tempfile.TemporaryDirectory(dir=work, prefix='audio-field-') as directory:
        # wimlib requires a named, seekable file. Only this temporary WIM is copied.
        wim = Path(directory) / 'boot.wim'
        media['copy_wim'](volume, wim)
        wim.chmod(0o400)
        size, sha, index = wim.stat().st_size, media['sha'](wim), media['wim_index'](wim)
        equal((size, sha, index), (package['wim_bytes'], package['wim_sha256'], package['wim_index']),
              'packed boot WIM')
        equal((index['index'], index['architecture'], index['build']), (1, 'ARM', '15035'), 'WinRE image')
        dlls = system_dlls(media, wim, {n: expected[n]['sha256'] for n in SYSTEM_DLLS})
        equal(dlls, expected, 'field vs. proof install image members')
        programs = {}
        for name in (READER, MENU, DRIVER):
            path = 'MochaTriad/' + name
            raw = media['wim_file'](wim, path)
            sha256 = digest(raw)
            pin = (package['runtime_pins'] if name == DRIVER else package['programs'])[name]['sha256']
            equal(sha256, pin, path)
            programs[name] = {'path': path, 'bytes': len(raw), 'sha256': sha256}
            if name == MENU:
                equal(raw.count(reader_sha.encode('ascii') + b'\0'), 1, 'reader digest in menu')
    row = package['runtime_pins'][READER]
    equal((programs[READER]['sha256'], row['sha256'], row['group']), (reader_sha, reader_sha, 29),
          'Details 8 group and packaged reader')
    equal((package['signed_packages']['Audio']['version'], package['signed_packages']['Audio']['embedded_sys_verified']),
          ('0.2.0.0', True), 'archived audio package verification')
    return {'path': 'sources/boot.wim', 'disk_offset': disk, 'esp_image_offset': int(volume.rsplit('@@', 1)[1]),
            'bytes': size, 'sha256': sha, 'index': index, 'dlls': dlls, 'matches_proof_dlls': True,
            'programs': programs, 'reader_pin_group': row['group']}


def capture(media, work, capture_id, photo_sha, build_name, expected):
    name = f'2026-12-05-passive-{capture_id}-history.json'
    photo = record(name, photo_sha)
    session = photo['same_session']
    boot = record(session['boot_receipt'], session['boot_receipt_sha256'])
    host = boot['host_image']
    image = (TRIAD / host['path']).resolve()
    audit = record(host['media_audit'], host['media_audit_sha256'])
    image_sha = media['sha'](image)
    equal((image.name, image.stat().st_size, image_sha), (audit['image'], audit['bytes'], audit['sha256']),
          'complete archived RAM image')
    equal((host['bytes'], host['sha256'], session['host_image_sha256']),
          (audit['bytes'], image_sha, image_sha), 'transfer and photo link')
    equal((boot['kind'], boot['preflight']['product'], boot['action']['exit_code'], photo['kind']),
          ('physical-fastboot-ram-boot-acknowledgement', 'Mocha', 0, 'physical-field-observation'),
          'transport and photograph records')
    channel = capture_id == 'cpu-mp-channel'
    package = audit
    package_name, package_sha = host['media_audit'], host['media_audit_sha256']
    if channel:
        # The 23:22 firmware release retained the entire verified audio-channel RAM disk.
        package_name = '../build/windows-triad-r7/ram-passive-audio-channel-1/verification.json'
        package_sha = audit['source_receipt_sha256']
        package = record(package_name, package_sha)
        equal((audit['identical_entire_gpt'], audit['source_image_sha256'], audit['gpt_sha256'],
               audit['inherited_wim_sha256']), (True, package['sha256'], package['gpt_sha256'], package['wim_sha256']),
              '23:22 audio media inheritance')
    reader_sha = photo['reader_interpretation']['binary_sha256']
    wim = packaged_audio(media, work, image, audit, package, reader_sha, expected)
    sources = build_sources(media, build_name, package['reader_build_receipt_sha256'], reader_sha, channel)
    pins = package['frozen_launcher_sources' if channel else 'package_source_sha256']
    equal(media['sha'](TRIAD / 'audio-state-field/menu.h'), pins['menu.h'], 'Details 8 launcher source')
    row = {'host_start': boot['host_start'], 'host_end': boot['host_end'], 'boot_receipt': session['boot_receipt'],
           'boot_receipt_sha256': session['boot_receipt_sha256'], 'photo_record': name, 'photo_record_sha256': photo_sha,
           'photo_refs_as_recorded': photo['photo_refs'], 'image': {'path': host['path'], 'bytes': host['bytes'],
           'sha256': image_sha}, 'media_audit': host['media_audit'], 'media_audit_sha256': host['media_audit_sha256'],
           'audio_package_receipt': package_name, 'audio_package_receipt_sha256': package_sha, 'wim': wim,
           'reader_build': sources, 'menu_source_sha256': {'audio-state-field/menu.h': pins['menu.h']},
           'details_8': history(photo, channel)}
    if not channel:
        row['details_2'] = speaker_screen(session)
    return row


def run(work: Path) -> dict:
    """Return JSON-safe evidence. work is private scratch for one short-lived WIM at a time."""
    work.mkdir(parents=True, exist_ok=True)
    old_path = sys.path[:]
    try:
        media = runpy.run_path(str(ROOT / 'windows-desktop/touch-pe/media.py'))
    finally:
        sys.path[:] = old_path
    proof = proof_source(media)
    boots = [capture(media, work, *inputs, proof['dlls']) for inputs in CAPTURES]
    return {
        'schema': 'mocha-dec5-speaker-field-v1', 'proof_source': proof, 'boots': boots,
        'reader_contract': {
            'enumeration': 'IMMDeviceEnumerator::EnumAudioEndpoints(eRender, DEVICE_STATEMASK_ALL=0xf); one item',
            'owner': 'One started MochaAud 0.2.0.0 media adapter; the render topology connector resolves to its instance. Conflicting parent evidence refuses the row.',
            'services_required_running': ['AudioEndpointBuilder', 'Audiosrv'],
            'property_store_for_attribution': 'STGM_READ (0) for device instance ID',
            'public_read': 'IMMDevice::GetState on the collection item; GetDevice on the connector peer serves adapter attribution.',
            'raw_open': {'api': 'RegOpenKeyExW', 'root': 'HKEY_LOCAL_MACHINE', 'options': 0,
                         'samDesired': 1, 'access': 'KEY_QUERY_VALUE',
                         'subkey': r'SOFTWARE\Microsoft\Windows\CurrentVersion\MMDevices\Audio\Render\{GetId GUID}'},
            'raw_query': {'api': 'RegQueryValueExW', 'value': 'DeviceState', 'type': 'REG_DWORD', 'bytes': 4,
                          'order': ['type and byte count', 'data with type and byte count rechecked']},
            'verification': 'The reader repeats attribution, ID, public state and typed raw read after the history attempt. Reopening Details 8 replays the cached report.'},
        'limits': {
            'source': 'Host transfer receipts identify image bytes. The field readings come from two archived photograph transcriptions.',
            'endpoint_id_transcribed': None, 'getter_registry_status_on_device': None,
            'first_writer': None, 'transition_time': None, 'cause': None, 'audible_stereo': None,
            'scope': 'Readings are sequential. A separate query succeeded with KEY_QUERY_VALUE. The photographs do not trace the stock getter, its access mask or its registry return. Neither history reached an event. Neither reader attempted playback.'},
    }
