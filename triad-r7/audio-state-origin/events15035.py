#!/usr/bin/python3
"""Decode the 15035 field event schemas and offline configuration; never boot or query Windows.

Call audit(field_wim=None, *, compare_pe1=True), or run with --help. JSON separates
package observations from registry settings; it contains no board event records.
"""
import argparse
import contextlib
import hashlib
import json
import os
from pathlib import Path
import stat
import struct
import subprocess
import sys
import uuid

sys.dont_write_bytecode = True
import pefile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'windows-desktop'))
from deploy_media import hivex_module, hive_node, hive_value, run

BUILD = ROOT / 'build/windows-triad-r7'
FIELD_IMAGE = BUILD / 'ram-passive-audio-host-path-2/mocha-triad-passive-audio-host-path-2.img'
PE1 = BUILD / 'media/pe1/boot.wim'
IMAGE_SHA = '79aba4c268166f93c5be8091edf71b562d126641827d1041c29a4df8a653e3ff'
FIELD_SHA = '2d438ddbc45588db811ded12252c5c5f40806c37a7ed8ce62e6b422304388d48'
PE1_SHA = '51d4b423ac29b2a128248dee001813e587df6607d237d3339d335934d679e561'
AUDIO = 'ae4bd3be-f36f-45b6-8d21-bdd6fb832853'
PNP = '9c205a39-1250-487d-abd7-e831c6290539'
BUILDER = '0e7e8596-d648-5c94-adbd-3d780faa58e8'
SPECS = ((AUDIO, 'Microsoft-Windows-Audio', 'AudioSes.dll', (0, 1, 3, 61, 65)),
         (PNP, 'Microsoft-Windows-Kernel-PnP', 'microsoft-windows-kernel-pnp-events.dll', (400, 410, 411, 420)))
MEMBERS = ('AudioEndpointBuilder.dll', 'config/SOFTWARE', 'config/SYSTEM', 'wevtapi.dll', 'wevtutil.exe') + tuple(
    f for _, _, dll, _ in SPECS for f in (dll, 'en-US/' + dll + '.mui'))
INPUTS = {1: 'UnicodeString', 8: 'UInt32', 13: 'Boolean', 15: 'GUID', 16: 'Pointer', 20: 'HexInt32'}
OUTPUTS = {1: 'String', 8: 'UnsignedInt', 13: 'Boolean', 14: 'GUID', 18: 'HexInt32', 19: 'HexInt64'}


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def checked_file(path):
    path = Path(path)
    require(stat.S_ISREG(path.lstat().st_mode), 'Expected a local regular file: ' + str(path))
    return path.open('rb')


@contextlib.contextmanager
def field_input(path):
    if path is not None:
        with checked_file(path) as f:
            yield f
        return
    with checked_file(FIELD_IMAGE) as src, os.fdopen(os.memfd_create('field-wim'), 'w+b') as out:
        require(hashlib.file_digest(src, 'sha256').hexdigest() == IMAGE_SHA, 'Wrong field image')
        # The hash-pinned console-v2 image has its GPT at 968704, ESP at GPT+1048576.
        run('mcopy', '-i', str(FIELD_IMAGE) + '@@2017280', '::/sources/boot.wim', '-', stdout=out)
        out.seek(0)
        yield out


def held_members(file, expected):
    file.seek(0)
    require(hashlib.file_digest(file, 'sha256').hexdigest() == expected, 'Wrong packed boot WIM')
    file.seek(0)
    hdr = file.read(128)
    require(hdr.startswith(b'MSWIM\0\0\0') and struct.unpack_from('<I', hdr, 44)[0] == 1 and
            struct.unpack_from('<I', hdr, 120)[0] == 1, 'Expected exactly one WIM image, boot index 1')
    fd = file.fileno()

    def seven(op, *args):
        # -so only; even the nested WIM is an anonymous fd in default mode.
        return subprocess.run(['/usr/bin/7z', op, '-twim', '/proc/self/fd/' + str(fd), *args],
                              check=True, capture_output=True, pass_fds=(fd,),
                              env=dict(os.environ, LC_ALL='C.UTF-8')).stdout

    listed = [line[7:] for line in seven('l', '-slt').decode().splitlines() if line.startswith('Path = ')]
    inventory = {p.casefold(): p for p in listed}
    files = {f: seven('x', '-so', inventory['windows/system32/' + f.casefold()]) for f in MEMBERS}
    require(all(files.values()), 'Empty or missing targeted WIM member')
    logs = sorted(p for p in listed if p.casefold().endswith(('.evtx', '.etl')))
    return dict(wim_sha256=expected, boot_index=1, staged_evtx_or_etl=logs,
                system32_member_sha256={f: digest(v) for f, v in files.items()}), files


def res(data, name):
    with pefile.PE(data=data, fast_load=True) as pe:
        pe.parse_data_directories(directories=[pefile.DIRECTORY_ENTRY['IMAGE_DIRECTORY_ENTRY_RESOURCE']])
        t, = [x for x in pe.DIRECTORY_ENTRY_RESOURCE.entries if str(x.name or x.id) == name]
        lang = [l for r in t.directory.entries for l in r.directory.entries if l.id == 1033]
        s, = [x.data.struct for x in lang]
        return pe.get_data(s.OffsetToData, s.Size)


def messages(buf):
    result = {}
    for i in range(struct.unpack_from('<I', buf)[0]):
        lo, hi, p = struct.unpack_from('<III', buf, 4 + 12*i)
        for msg_id in range(lo, hi + 1):
            size, flags = struct.unpack_from('<HH', buf, p)
            require(size >= 4 and p + size <= len(buf), 'Invalid message entry')
            result[msg_id] = buf[p+4:p+size].decode('utf-16le' if flags & 1 else 'ascii').rstrip('\0\r\n ')
            p += size
    return result


def string_at(buf, offset):
    size, = struct.unpack_from('<I', buf, offset)
    require(size >= 6 and not size % 2 and offset + size <= len(buf), 'Invalid counted string')
    return buf[offset+4:offset+size].decode('utf-16le').rstrip('\0')


def event_schemas(buf, msg, guid, ids):
    require(buf[:4] == b'CRIM', 'Not a compiled manifest')
    providers, = struct.unpack_from('<I', buf, 12)
    guids = {str(uuid.UUID(bytes_le=buf[p:p+16])): struct.unpack_from('<I', buf, p+16)[0]
             for p in range(16, 16 + 20*providers, 20)}
    p = guids[guid]
    require(buf[p:p+4] == b'WEVT', 'Wrong provider record')
    count, = struct.unpack_from('<I', buf, p+12)
    # Read this provider's directory, not the first EVNT anywhere in a multi-provider DLL.
    sections = {buf[off:off+4]: off for i in range(count)
                for off, in [struct.unpack_from('<I', buf, p+20+i*8)]}
    c = sections[b'CHAN']; n, = struct.unpack_from('<I', buf, c+8)
    channels = {id_: string_at(buf, name) for i in range(n)
                for _, name, id_, _ in [struct.unpack_from('<4I', buf, c+12+16*i)]}
    e = sections[b'EVNT']; n, = struct.unpack_from('<I', buf, e+8)
    events = []
    for i in range(n):
        event_id, ver, ch, lvl, op, task, keywords, msg_id, temp = struct.unpack_from('<HBBBBHQII', buf, e+16+48*i)
        if event_id not in ids:
            continue
        require(buf[temp:temp+4] == b'TEMP', 'Selected event has no property template')
        prop_count, top_count, tab = struct.unpack_from('<III', buf, temp+8)
        require(prop_count == top_count, 'Unexpected nested template')
        fields = []
        for j in range(prop_count):
            flags, it, ot, _, map_, count_, length_, name_ = struct.unpack_from('<IBBHIHHI', buf, tab+20*j)
            require(not flags and not map_ and not count_ and not length_, 'Expected plain scalar field')
            fields.append({'name': string_at(buf, name_), 'in_type': INPUTS[it], 'out_type': OUTPUTS[ot]})
        events.append(dict(id=event_id, version=ver, channel=channels[ch], channel_id=ch, level=lvl,
                           opcode=op, task=task, keyword_mask=f'0x{keywords:016x}', message_id=f'0x{msg_id:08x}',
                           en_US_message=msg[msg_id], fields=fields))
    require(sorted((r['id'], r['version']) for r in events) == [(i, 0) for i in sorted(ids)],
            'Unexpected event versions/IDs in selected 15035 templates')
    return events


@contextlib.contextmanager
def hive(data):
    with os.fdopen(os.memfd_create('registry-hive'), 'w+b') as f:
        f.write(data); f.flush()
        yield hivex_module().Hivex('/proc/self/fd/' + str(f.fileno()), write=False)


def audit(field_wim=None, *, compare_pe1=True):
    """Return JSON-serializable metadata authenticated to the held console-v2 WIM."""
    with field_input(field_wim) as f:
        field, data = held_members(f, FIELD_SHA)
    comparison = None
    if compare_pe1:
        with checked_file(PE1) as f:
            pe1, prior = held_members(f, PE1_SHA)
        require(data == prior, 'PE1/console-v2 targeted files differ')
        comparison = dict(wim_sha256=PE1_SHA, boot_index=pe1['boot_index'],
                          matching_targeted_members=sorted(prior), staged_evtx_or_etl=pe1['staged_evtx_or_etl'])
    reg = r'Microsoft\Windows\CurrentVersion\WINEVT'
    providers = {}
    with hive(data['config/SOFTWARE']) as sw, hive(data['config/SYSTEM']) as system:
        current = hive_value(system, 'Select', 'Current')
        cs = f'ControlSet{current:03d}'
        for guid, name, dll, ids in SPECS:
            pub = reg + '\\Publishers\\{' + guid + '}'
            require(hive_value(sw, pub, '') == name, 'Publisher registration mismatch')
            resources = {key: hive_value(sw, pub, key) for key in ('ResourceFileName', 'MessageFileName')}
            require(all(s.casefold() == ('%SystemRoot%\\system32\\' + dll).casefold() for s in resources.values()),
                    'Unexpected publisher file')
            template = res(data[dll], 'WEVT_TEMPLATE'); mui = res(data['en-US/' + dll + '.mui'], '11')
            events = event_schemas(template, messages(mui), guid, ids)
            channels = {}
            for r in events:
                cname = r['channel']; ch = reg + '\\Channels\\' + cname
                require(hive_value(sw, ch, 'OwningPublisher').casefold() == '{' + guid + '}', 'Channel owner mismatch')
                refs = hive_node(sw, pub + r'\ChannelReferences')
                id_list = [hive_value(sw, pub + r'\ChannelReferences' + '\\' + sw.node_name(k), 'Id')
                           for k in sw.node_children(refs)
                           if hive_value(sw, pub + r'\ChannelReferences' + '\\' + sw.node_name(k), '') == cname]
                require(id_list == [r['channel_id']], 'Channel ID differs between registry and compiled event')
                channels[cname] = dict(id=r['channel_id'], enabled=hive_value(sw, ch, 'Enabled'))
            providers[name] = dict(guid=guid, registry_files=resources, channels=channels, events=events,
                                   wevt_template_sha256=digest(template), message_table_sha256=digest(mui))
        auto_path = cs + r'\Control\WMI\Autologger\Audio'
        autologger = {key: hive_value(system, auto_path, key) for key in ('GUID', 'Start', 'FileName', 'LogFileMode')}
        autologger['providers'] = {guid: {key: hive_value(system, auto_path + '\\{' + guid + '}', key)
                                         for key in ('Enabled', 'EnableLevel')} for guid in (AUDIO, BUILDER)}
        eventlog_start = hive_value(system, cs + r'\Services\EventLog', 'Start')
        registered = bool(hive_node(sw, reg + '\\Publishers\\{' + BUILDER + '}'))
    name = b'Microsoft.Windows.Audio.EndpointBuilder\0'
    # TraceLogging provider metadata: {GUID} immediately before USHORT metadata extent and NUL-terminated name.
    dll = data['AudioEndpointBuilder.dll']; at = dll.index(name)
    guid = str(uuid.UUID(bytes_le=dll[at-18:at-2])); extent, = struct.unpack_from('<H', dll, at-2)
    require(dll.count(name) == 1 and guid == BUILDER and extent >= len(name) + 2 and
            at-2 + extent <= len(dll), 'Wrong TraceLogging provider registration data')
    return dict(schema='mocha-15035-staged-event-evidence-v1', source_kind='offline, pre-boot WIM metadata',
                field=field, pe1_comparison=comparison, providers=providers,
                embedded_trace_logging=dict(name=name[:-1].decode(), guid=guid, system32_member='AudioEndpointBuilder.dll',
                                            guid_file_offset=at-18, registered_WINEVT_publisher=registered),
                system_hive=dict(selected_control_set=cs, EventLog_Start=eventlog_start, Audio_autologger=autologger),
                interpretation=[
                    'ID 65 records DeviceId and NewState when emitted. Match the full same-boot render endpoint ID; a friendly name or time alone is not identity.',
                    'Audio IDs 0, 1 and 3 carry error/subsystem context, not DeviceId. PnP 400/410/411/420 apply only to their exact DeviceInstanceId; adapter start is not render activation.',
                    'Channel Enabled, service Start and autologger Start/EnableLevel are offline settings, not a running session, retained records or proof of a setter call. Audio autologger level 3 does not select level-4 event 65.',
                    'An empty WIM log inventory says nothing about records Windows might later create on X:. Silence or a single state notice cannot identify the state writer, prior state or reason.'
                ])


if __name__ == '__main__':
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--field-wim', type=Path, help='Optional regular file with the exact published console-v2 WIM hash')
    ap.add_argument('--no-pe1', action='store_true', help='Skip byte comparison with the local PE1 WIM')
    args = ap.parse_args()
    print(json.dumps(audit(args.field_wim, compare_pe1=not args.no_pe1), indent=2, sort_keys=True))
