#!/usr/bin/env python3
"""Decode clock and reset declarations in two retained Mocha DTBs.

Consumer groups contain matching nodes even when their arrays are absent. A missing
property is None. Each array row preserves its cell offset, consumer name, provider
path, phandle, declared argument width and argument cells. CAR clock symbols come
from the pinned clock bindings. Reset names come from the consumer's reset-names.
Provider reg contains the original cells, with parent address and size cell counts
in that order. available_in_tree evaluates the node and its ancestors' status.
The trees supply no observation of clock enablement, reset state or runtime ownership.
"""
import argparse
import hashlib
import json
from pathlib import Path
import re
import runpy
import struct

ROOT = Path(__file__).resolve().parents[2]
INPUTS = {
    'miui': ('build/windows-avwifi-15035/audio/ref/stock-boot-86d000.dtb',
             '4a274221594e83fee7a721a69e3178f5a8c1474302eb948165f2166e78661f54'),
    'ram_control': ('build/windows-triad-r7/passive-board/board-touch.dtb',
                    '319a56983e1e3a3f7d1847f199becb19c38a8e78bbfda9d8d620032c69949063'),
}
RECEIPT = ('triad-r7/gpu-board-bindings/receipt.json',
           '142429ae26a6e80c05aa92baf4ad1c8efe159cdef9193b1693b092b3ee9d7dd3')
BINDINGS = '.deps/sources/u-boot-2025.10/dts/upstream/include/dt-bindings/clock/'
CLOCK_HEADERS = {
    BINDINGS + 'tegra124-car-common.h': '09b2fac779d92fedf021607537e820a1802fd93d26e8e44402c053eb33e63e07',
    BINDINGS + 'tegra124-car.h': 'eb6d1a3cd3b3dc890c5d334f12070ec1405cacfcc1b5700ddcf62ae74abe163b',
}
CAR = 'nvidia,tegra124-car'
GROUPS = {
    'gpu': {'nvidia,tegra124-gk20a', 'nvidia,gk20a'},
    'sd': {'nvidia,tegra124-sdhci'},
    'audio': {f'nvidia,tegra124-{name}' for name in ('ahub', 'i2s', 'amx', 'adx', 'spdif', 'hda')},
    'i2c': {'nvidia,tegra124-i2c'},
}
# Known consumers with mixed providers. CPU0's final clock points to the DFLL.
CONTROLS = {'/pmc', '/pmc@7000e400', '/cpus/cpu@0'}
ARRAYS = {'clocks': ('#clock-cells', 'clock-names'), 'resets': ('#reset-cells', 'reset-names')}
DT_NODES = runpy.run_path(str(ROOT / 'triad-r7/cpu-os-owner/inputs.py'))['dt_nodes']


def require(condition, message):
    if not condition:
        raise ValueError(message)


def pinned(path, digest):
    source = ROOT / path
    require(source.is_file(), f'{path}: missing regular file')
    data = source.read_bytes()
    require(hashlib.sha256(data).hexdigest() == digest, f'{path}: SHA-256 mismatch')
    return data


def bindings():
    symbols = {}
    for path, digest in CLOCK_HEADERS.items():
        text = pinned(path, digest).decode('ascii')
        for name, number in re.findall(r'^#define[ \t]+(TEGRA124_CLK_\w+)[ \t]+(\d+)\b', text, re.M):
            if name != 'TEGRA124_CLK_CLK_MAX':
                symbols.setdefault(int(number), []).append(name)
    return symbols


def cells(props, key, path):
    data = props[key]
    require(len(data) % 4 == 0, f'{path} {key}: partial u32 cell')
    return [value for value, in struct.iter_unpack('>I', data)]


def one(props, key, path):
    values = cells(props, key, path)
    require(len(values) == 1, f'{path} {key}: expected one u32 cell')
    return values[0]


def strings(props, key, path):
    data = props[key]
    require(data.endswith(b'\0'), f'{path} {key}: unterminated string list')
    values = data[:-1].decode('ascii').split('\0')
    require(all(values), f'{path} {key}: empty string in list')
    return values


def parent(path):
    return path.rsplit('/', 1)[0] or '/'


def status(nodes, path):
    props = nodes[path]
    if 'status' in props:
        values = strings(props, 'status', path)
        require(len(values) == 1, f'{path}: expected one status')
        return values[0]
    return None


def node_info(nodes, path):
    props = nodes[path]
    local_status = status(nodes, path)
    available = local_status in (None, 'ok', 'okay')
    ancestor = path
    while available and ancestor != '/':
        ancestor = parent(ancestor)
        available = status(nodes, ancestor) in (None, 'ok', 'okay')
    return {'path': path, 'compatible': strings(props, 'compatible', path),
            'status': local_status, 'available_in_tree': available}


def handle_index(nodes):
    """The two handle spellings on one node may alias. Each value has exactly one owner."""
    owners = {}
    for path, props in nodes.items():
        handles = {one(props, key, path) for key in ('phandle', 'linux,phandle') if key in props}
        if not handles:
            continue
        require(len(handles) == 1, f'{path}: conflicting phandle and linux,phandle')
        handle = handles.pop()
        require(handle not in (0, 0xffffffff), f'{path}: reserved phandle {handle:#x}')
        require(handle not in owners, f'{path}: duplicate phandle {handle:#x} at {owners.get(handle)}')
        owners[handle] = path
    return owners


def provider_info(nodes, path):
    props = nodes[path]
    record = node_info(nodes, path)
    handles = {key: one(props, key, path) for key in ('phandle', 'linux,phandle') if key in props}
    record.update(kind='car' if CAR in record['compatible'] else 'other',
                  phandle=next(iter(handles.values()), None), phandle_properties=handles,
                  reg=None, reg_parent_cells=None)
    if 'reg' in props:
        bus_path = parent(path)
        bus = nodes[bus_path]
        widths = [one(bus, k, bus_path) if k in bus else default for k, default in
                  (('#address-cells', 2), ('#size-cells', 1))]
        raw = cells(props, 'reg', path)
        require(raw and sum(widths) and len(raw) % sum(widths) == 0, f'{path} reg: bad bus tuple')
        record.update(reg=raw, reg_parent_cells=widths)
    for key in ('#clock-cells', '#reset-cells', 'clock-frequency'):
        record[key] = one(props, key, path) if key in props else None
    record['clock-output-names'] = strings(props, 'clock-output-names', path) if 'clock-output-names' in props else None
    return record


def specifiers(nodes, path, key, owners, providers, symbols):
    props = nodes[path]
    width_key, name_key = ARRAYS[key]
    if key not in props:
        require(name_key not in props, f'{path} {name_key}: names without {key}')
        return None
    words = cells(props, key, path)
    require(words, f'{path} {key}: empty specifier array')
    rows = []
    offset = 0
    while offset < len(words):
        handle = words[offset]
        provider_path = owners.get(handle)
        require(provider_path is not None, f'{path} {key}[{offset}]: unknown phandle {handle:#x}')
        provider = providers.get(provider_path, {})
        width = provider.get(width_key)
        require(width is not None, f'{path} {key}[{offset}]: {provider_path} lacks {width_key}')
        end = offset + 1 + width
        require(end <= len(words), f'{path} {key}[{offset}]: truncated {width}-cell specifier for {provider_path}')
        args = words[offset + 1:end]
        car_id = None
        clock_symbols = []
        if provider['kind'] == 'car':
            require(width == 1, f'{provider_path} {width_key}: expected one CAR identifier')
            car_id = args[0]
            if key == 'clocks':
                require(car_id in symbols, f'{provider_path}: unknown CAR clock ID {car_id}')
                clock_symbols = symbols[car_id]
        rows.append({'cell_offset': offset, 'name': None, 'provider': provider_path,
                     'phandle': handle, 'arg_cells': width, 'args': args, 'car_id': car_id,
                     'clock_symbols': clock_symbols})
        offset = end
    if name_key in props:
        names = strings(props, name_key, path)
        require(len(names) == len(rows), f'{path} {name_key}: name/specifier count mismatch')
        for row, name in zip(rows, names):
            row['name'] = name
    return rows


def counts(consumers, providers):
    result = {'nodes_by_group': {group: len(rows) for group, rows in consumers.items()}}
    result['nodes'] = sum(result['nodes_by_group'].values())
    all_nodes = [node for group in consumers.values() for node in group]
    for key, (width_key, _) in ARRAYS.items():
        rows = [row for node in all_nodes for row in node[key] or []]
        result[key] = len(rows)
        result['car_' + key] = sum(row['car_id'] is not None for row in rows)
        result['other_' + key] = len(rows) - result['car_' + key]
        result[key + '_providers'] = sum(p[width_key] is not None for p in providers.values())
    return result


def decode(nodes, symbols):
    owners = handle_index(nodes)
    providers = {path: provider_info(nodes, path) for path, props in sorted(nodes.items())
                 if '#clock-cells' in props or '#reset-cells' in props}
    cars = [p for p in providers.values() if p['kind'] == 'car']
    require(len(cars) == 1, 'expected one Tegra124 CAR provider')
    car = cars[0]
    require(car['phandle'] is not None and car['reg_parent_cells'] == [1, 1]
            and car['reg'] == [0x60006000, 0x1000], 'CAR phandle or register range mismatch')
    consumers = {group: [] for group in (*GROUPS, 'controls')}
    for path, props in sorted(nodes.items()):
        if path in CONTROLS:
            group = 'controls'
        else:
            compatible = props.get('compatible', b'').rstrip(b'\0').decode('ascii').split('\0')
            group = next((g for g, tags in GROUPS.items() if tags.intersection(compatible)), None)
        if group is not None:
            node = node_info(nodes, path)
            for key in ARRAYS:
                node[key] = specifiers(nodes, path, key, owners, providers, symbols)
            consumers[group].append(node)
    return {'board_compatible': strings(nodes['/'], 'compatible', '/'), 'car_path': car['path'],
            'providers': providers, 'consumers': consumers, 'counts': counts(consumers, providers)}


def run() -> dict:
    """Return JSON-compatible data derived from the verified binaries and local binding headers."""
    symbols = bindings()
    provenance = json.loads(pinned(*RECEIPT))
    trees = {}
    for label, (path, digest) in INPUTS.items():
        data = pinned(path, digest)
        tree = decode(DT_NODES(data), symbols)
        source = {'path': path, 'sha256': digest, 'bytes': len(data)}
        if label == 'miui':
            origin = provenance['stock_origin_receipt']
            require((origin['dtb_sha256'], origin['dtb_bytes']) == (digest, len(data)), 'MiUI origin mismatch')
            source['stock_boot_dtb_offset'] = origin['dtb_offset']
        else:
            offsets = {}
            for role in ('field_source', 'menu_9'):
                item = provenance['images'][role]
                require(item['extracted_sha256']['control_dtb'] == digest, f'{role}: packaged DTB mismatch')
                offsets[role] = item['offsets']['control_dtb']
            source['packaged_dtb_offsets'] = offsets
        trees[label] = dict(source=source, **tree)
    return {'format': 'mocha-car-tree-v1', 'runtime_use': 'unobserved', 'trees': trees,
            'clock_binding_sha256': CLOCK_HEADERS.copy(), 'provenance_receipt': {'path': RECEIPT[0], 'sha256': RECEIPT[1]}}


def self_test() -> dict:
    report = run()
    stock, ram = (report['trees'][label] for label in INPUTS)
    passed = []
    rejected = {}

    def check(name, ok):
        require(ok, 'failed positive control: ' + name)
        passed.append(name)

    def pairs(node, key):
        return [(row['name'], row['car_id']) for row in node[key]]

    for tree, path, handle, reset_width in ((stock, '/clock', 14, None), (ram, '/clock@60006000', 3, 1)):
        p = tree['providers'][tree['car_path']]
        check('CAR identity at ' + path, (p['path'], p['compatible'], p['reg'], p['phandle'],
              p['#clock-cells'], p['#reset-cells']) == (path, [CAR], [0x60006000, 0x1000], handle, 1, reset_width))
    for tree, pmc_path, fixed_path, handle in ((stock, '/pmc', '/clocks/clock', 15),
                                                (ram, '/pmc@7000e400', '/clock-32k', 22)):
        pmc = next(n for n in tree['consumers']['controls'] if n['path'] == pmc_path)
        pclk, fixed = pmc['clocks']
        check('mixed clock providers at ' + pmc_path, pairs(pmc, 'clocks') == [('pclk', 261), ('clk32k_in', None)]
              and pclk['clock_symbols'] == ['TEGRA124_CLK_PCLK'] and pclk['cell_offset'] == 0
              and (fixed['provider'], fixed['phandle'], fixed['args'], fixed['arg_cells'], fixed['cell_offset']) ==
              (fixed_path, handle, [], 0, 2) and tree['providers'][fixed_path]['clock-frequency'] == 32768)

    old = stock['consumers']
    check('MiUI GPU, absent SD hosts, audio and I2C', not old['sd'] and old['gpu'][0]['path'] == '/host1x/gk20a'
          and old['gpu'][0]['status'] is None and len(old['audio']) == 11 and len(old['i2c']) == 6
          and all(n['clocks'] is None and n['resets'] is None for g in ('gpu', 'audio', 'i2c') for n in old[g]))
    groups = ram['consumers']
    gpu, = groups['gpu']
    check('disabled RAM GPU', gpu['status'] == 'disabled' and not gpu['available_in_tree']
          and pairs(gpu, 'clocks') == [('gpu', 184), ('pwr', 267)] and pairs(gpu, 'resets') == [('gpu', 184)]
          and gpu['clocks'][1]['clock_symbols'] == ['TEGRA124_CLK_PLL_P_OUT5'])
    sd = groups['sd']
    check('SDMMC host IDs and names', [pairs(n, 'clocks') for n in sd] == [[(None, i)] for i in (14, 9, 69, 15)]
          and [pairs(n, 'resets') for n in sd] == [[('sdhci', i)] for i in (14, 9, 69, 15)]
          and [n['path'] for n in sd if n['available_in_tree']] == ['/sdhci@700b0400'])
    i2c = groups['i2c']
    check('I2C1 through I2C6', [pairs(n, 'clocks') for n in i2c] == [[('div-clk', i)] for i in (12, 54, 67, 103, 47, 166)]
          and [pairs(n, 'resets') for n in i2c] == [[('i2c', i)] for i in (12, 54, 67, 103, 47, 166)]
          and [n['path'] for n in i2c if n['available_in_tree']] == ['/i2c@7000c000', '/i2c@7000d000'])
    audio = {n['path']: n for n in groups['audio']}
    ahub = audio['/ahub@70300000']
    ahub_ids = [106, 107, 30, 11, 18, 101, 102, 108, 109, 110, 10, 153, 185, 154, 180, 186, 187, 188, 189, 190, 191]
    ahub_names = 'd_audio apbif i2s0 i2s1 i2s2 i2s3 i2s4 dam0 dam1 dam2 spdif amx amx1 adx adx1 afc0 afc1 afc2 afc3 afc4 afc5'.split()
    check('AHUB clock and reset namespaces', pairs(ahub, 'clocks') == [('d_audio', 106), ('apbif', 107)]
          and pairs(ahub, 'resets') == list(zip(ahub_names, ahub_ids))
          and all(not row['clock_symbols'] for row in ahub['resets']))
    hda = audio['/hda@70030000']
    i2s = [n for path, n in audio.items() if '/i2s@' in path]
    check('HDA and I2S controls', pairs(hda, 'clocks') == pairs(hda, 'resets') ==
          [('hda', 125), ('hda2hdmi', 128), ('hda2codec_2x', 111)]
          and [pairs(n, 'resets') for n in i2s] == [[('i2s', i)] for i in (30, 11, 18, 101, 102)])
    cpu = next(n for n in groups['controls'] if n['path'] == '/cpus/cpu@0')
    dfll = cpu['clocks'][-1]
    check('CPU0 references the zero-cell DFLL', pairs(cpu, 'clocks') ==
          [('cpu_g', 262), ('cpu_lp', 263), ('pll_x', 227), ('pll_p', 211), ('dfll', None)]
          and (dfll['provider'], dfll['phandle'], dfll['arg_cells'], dfll['args'], dfll['cell_offset']) ==
          ('/clock@70110000', 29, 0, [], 8) and ram['providers'][dfll['provider']]['clock-output-names'] == ['dfllCPU_out'])

    # Exercise malformed properties after decoding so the pin check cannot mask the intended rejection.
    blobs = {label: pinned(*pin) for label, pin in INPUTS.items()}
    nodes = {label: DT_NODES(data) for label, data in blobs.items()}
    symbols = bindings()

    def words(*values):
        return struct.pack(f'>{len(values)}I', *values)

    pmc_path = '/pmc@7000e400'
    mixed = nodes['ram_control'].copy()
    mixed['/test-clock'] = {'compatible': b'test,clock\0', 'linux,phandle': words(0x1234),
                            '#clock-cells': words(2), '#reset-cells': words(0)}
    mixed[pmc_path] = {**mixed[pmc_path], 'clocks': words(0x1234, 3, 22, 22, 3, 261),
                       'clock-names': b'pair\0osc\0bus\0', 'resets': words(0x1234, 3, 184),
                       'reset-names': b'local\0gpu\0'}
    mixed_pmc = next(n for n in decode(mixed, symbols)['consumers']['controls'] if n['path'] == pmc_path)
    check('mixed argument widths and legacy handle', [(r['cell_offset'], r['args']) for r in mixed_pmc['clocks']]
          == [(0, [3, 22]), (3, []), (4, [261])] and pairs(mixed_pmc, 'resets') == [('local', None), ('gpu', 184)])

    def reject(label, expected, operation):
        try:
            operation()
        except ValueError as error:
            require(expected in str(error), f'{label}: unexpected rejection: {error}')
            rejected[label] = str(error)
        else:
            raise ValueError('accepted negative control: ' + label)

    for label, tree, path, prop, value, reason in (
        ('two nodes claim one handle', 'ram_control', '/clock-32k', 'phandle', words(3), 'duplicate phandle'),
        ('one node claims two handles', 'miui', '/clock', 'linux,phandle', words(15), 'conflicting phandle'),
        ('reserved handle', 'ram_control', '/clock-32k', 'phandle', words(0xffffffff), 'reserved phandle'),
        ('unknown clock provider', 'ram_control', gpu['path'], 'clocks', words(0xfffe, 184), 'unknown phandle'),
        ('wrong provider type', 'ram_control', gpu['path'], 'clocks', words(30), '/cpus/cpu@0 lacks #clock-cells'),
        ('clock-only CAR used for reset', 'miui', '/host1x/gk20a', 'resets', words(14, 184), 'lacks #reset-cells'),
        ('truncated final specifier', 'ram_control', gpu['path'], 'clocks', words(3, 184, 3), 'truncated 1-cell'),
        ('partial reset argument', 'ram_control', gpu['path'], 'resets', words(3) + b'\0\0', 'partial u32'),
        ('extra word after fixed clock', 'ram_control', pmc_path, 'clocks', words(3, 261, 22, 0), 'unknown phandle'),
        ('wrong name count', 'ram_control', gpu['path'], 'clock-names', b'gpu\0', 'name/specifier count mismatch'),
        ('malformed width', 'ram_control', '/clock-32k', '#clock-cells', words(0, 1), 'expected one u32'),
    ):
        modified = nodes[tree].copy()
        modified[path] = {**modified[path], prop: value}
        reject(label, reason, lambda: decode(modified, symbols))
    reject('truncated FDT blob', 'FDT bounds', lambda: DT_NODES(blobs['ram_control'][:-1]))
    return {'passed': passed, 'rejected': rejected}


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--self-test', action='store_true', help='exercise real DTB rows and malformed in-memory controls')
    args = cli.parse_args()
    try:
        result = self_test() if args.self_test else run()
    except (OSError, ValueError, KeyError, struct.error) as error:
        cli.exit(1, f'{cli.prog}: {error}\n')
    print(json.dumps(result, indent=2, sort_keys=True))
