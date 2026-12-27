"""Read the exact passive PE1, field v2, and CPU identity console RAM packages; no target IO."""
import bisect
import hashlib
import importlib.util
import json
import mmap
from pathlib import Path
import struct
import sys
import tempfile

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
BUILD = ROOT/'build/windows-triad-r7'
import mask15035
from mask15035 import media, require


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


fw = load('name_flow_firmware', HERE.parent/'cpu-smbios-identity/cpu_replay.py')
sys.path.insert(0, str(HERE.parent/'cpu-identity-console'))
import reader_test as reader
from cli_test import run_cli
sha = lambda data: hashlib.sha256(data).hexdigest()
CAND = 'cpu-identity-console-1'
FIELD = 'audio-host-path-2'
PINS = {
    'field_page': 'b5dba546d3dfdbb20ddd45c1dd33bae443d895dbc1ff5089d9d0f70e1dfa681b',
    'cpu_page': 'ab92055f4d0d9042974178384ffb64213e96387bba46483d12297d2c244a8301',
    'cpu_map': '9a7f63a3dfccbf67254a74e9fe0126166e9cbd4424cdc044e113ba0078a78f6c',
    'cpu_head': 'b5a052bf8ce32fea5d2cbc927131497ee25be2c35bcbb503f2f32d6b8e30e24d',
    'cpu_tail': 'e65344097f01a4c51ac3a821173efca0aa30ed7b971c3faaeea84bad8e3df6a2',
    'cpu_receipt': 'c1474b5cf057c4c52dcc08dd0d3e7e03dff3e133f1e2e8253760c36cf9943510',
}


def firmware(image, candidate):
    mapdir = BUILD/'ram-passive-cpu-identity-1' if candidate else fw.field.BASE
    nm = (mapdir/'firmware.nm').read_bytes()
    require(sha(nm) == (PINS['cpu_map'] if candidate else fw.field.NM), 'symbol map mismatch')
    names = [(int(a,16), t, n) for a,t,n in (s.split() for s in nm.decode().splitlines())]
    addrs = sorted(set(a for a,t,n in names))
    # Firmware replay uses extent only to identify the PC of the HIDREV/MIDR reads.
    def span(a):
        i = bisect.bisect_right(addrs, a)
        return addrs[i]-a if i < len(addrs) else 0
    syms = {n:(a,t,span(a)) for a,t,n in names}
    start, lo, hi, end = [syms[n][0] for n in ('_start','diagnostic_media','diagnostic_media_end','_end')]
    prefix, suffix = image[:2048+lo-start], image[2048+hi-start:]
    require((sha(prefix),sha(suffix)) == ((PINS['cpu_head'],PINS['cpu_tail']) if candidate else fw.field.EXTERIORS),
            'packed firmware extents changed')
    require(prefix[:8] == b'ANDROID!' and struct.unpack_from('<I', prefix, 36)[0] == 2048 and
            len(prefix) == 968704 and hi-lo == 268435456, 'wrong RAM layout')
    klen, = struct.unpack_from('<I', prefix, 8)
    dt = suffix[end-hi:klen+start-hi]
    require(sha(dt) == fw.field.PACKED_DT and suffix[end-hi+len(dt):] == bytes(-klen % 2048), 'wrong packed DT or padding')
    head, tail = prefix[2048:], suffix[:end-hi]
    sites = [(start+4*i,(w >> 12)&15,w) for i,(w,) in enumerate(struct.iter_unpack('<I',head)) if w & 0x0fff0fff == 0x0e100f10]
    link = syms, head, tail, sites
    def generate(hid,gate,want):
        trace, page = fw.replay(link,dt,hid,fw.NATIVE,gate,'new')
        require(sha(page) == PINS[want] and trace['lookup'] == hex(fw.TABLE) and trace['mmio_writes'] == 0, 'firmware output mismatch')
        return trace, page
    pages = {'match':generate(0x4011,'match' if candidate else 'dt','cpu_page' if candidate else 'field_page')}
    if candidate:
        pages['other_soc'] = generate(0x3511,'hid','field_page')
    return pages


def packed():
    info, systems, firmwares, shared, binary = {}, {}, {}, {}, None
    for label, (imgpin, wimpin) in mask15035.IMAGES.items():
        package = BUILD/('ram-passive-'+label)
        image = package/('mocha-triad-passive-'+label+'.img')
        with image.open('rb') as src, mmap.mmap(src.fileno(),0,access=mmap.ACCESS_READ) as data:
            require(sha(data) == imgpin and len(data) == 269516800, 'different image: '+label)
            if label in (FIELD,CAND):
                firmwares[label] = firmware(data, label == CAND)
        with tempfile.TemporaryDirectory(prefix='mocha-cpu-flow-') as work:
            wim = Path(work)/'boot.wim'
            media.copy_wim(media.fat_volume(image,968704),wim)
            require(media.sha(wim) == wimpin, 'wrong packed WIM: '+label)
            index = media.wim_index(wim)
            require((index['index'],index['architecture'],index['build']) == (1,'ARM','15035'), 'different WIM index')
            files = {n:media.wim_file(wim,'Windows/System32/'+n) for n in ('ntoskrnl.exe','winload.efi','C_1252.NLS','config/SYSTEM')}
            require(not shared or files == shared, 'packed Windows inputs do not match')
            shared, systems[label] = files, files['config/SYSTEM']
            info[label] = dict(image_sha256=imgpin, wim_sha256=wimpin, index=1, windows_members={n:sha(v) for n,v in files.items()})
            if label == CAND:
                rec = (package/'verification.json').read_bytes()
                require(sha(rec) == PINS['cpu_receipt'], 'unrecognized reader link receipt')
                raw = media.wim_file(wim,'MochaTriad/MochaCompute.exe')
                require(sha(raw) == reader.SHA, 'wrong packed CPU reader')
                binary = reader.arm.Binary(raw,json.loads(rec)['reader_build'])
                with reader.arm.pefile.PE(data=raw, fast_load=True) as pe:
                    entry = pe.OPTIONAL_HEADER.AddressOfEntryPoint
                require(binary.base + entry == binary.symbols['mainCRTStartup'] | 1, 'wrong linked reader process entry')
                info[label]['reader_sha256'] = binary.sha
                info[label]['reader_entry_rva'] = hex(entry)
    return info, systems, firmwares, shared, binary
