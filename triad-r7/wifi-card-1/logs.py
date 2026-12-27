#!/usr/bin/python3 -B
"""What Windows and our drivers wrote down about the WLAN devices in the last start. Read-only.

  logs.py --device /dev/sdX    mount the card read-only, copy registry and logs to a new private folder, explain them
  logs.py --copy FOLDER        explain an earlier copy
"""
import argparse
import re
import struct
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))
import card                                                     # noqa: E402
import evtx                                                     # noqa: E402
desk = card.desk
PRIVATE = ROOT / 'build/windows-triad-r7/card-wifi-1'
LOGS = ('System', 'Microsoft-Windows-Kernel-PnP%4Configuration', 'Microsoft-Windows-CodeIntegrity%4Operational', 'Microsoft-Windows-WLAN-AutoConfig%4Operational')
OURS = re.compile(r'MOCH0001|VID_02D0|mochawifi|mochasdio|mochawlan', re.I)
PROBLEM = {0: '正常', 0x0a: '驱动已装入，但没能启动', 0x12: '需要重新安装驱动', 0x1c: '没有驱动', 0x1f: '驱动没有装入',
           0x27: '驱动文件被拒或损坏', 0x34: '签名不被接受', 0x15: '正在移除', 0x2b: '驱动报告设备有问题'}
STATUS = {0xc0000018: '文件头里那个标志位', 0xc000026c: '驱动没能装入（改写后的状态）', 0xc0000428: '签名不对',
          0xc0000182: '驱动自己报告配置不对', 0xc0000185: '读写出错', 0xc00000b5: '超时', 0xc00000bb: '不支持'}


# what the drivers of ../wifi-start-fix write into their devices' keys
OPEN = {1: '取得总线接口', 2: '登记目标设备', 3: '读功能号', 4: '设块长', 5: '读回块长'}
START = {1: '找功能 2 并打开总线', 2: '读卡内信息', 3: '启用功能 1', 4: '时钟', 5: '读芯片编号', 6: '列出核心', 7: '设 SDIO 核心', 8: '停住芯片的 CPU',
         9: '算内存大小', 10: '上传固件并读回', 11: '启动芯片的 CPU', 12: '快速时钟', 13: '启用功能 2', 14: '等固件就绪', 15: '发配置命令', 16: '完成'}
RESULT = {0: '成功', -1: '总线出错', -2: '格式不对', -3: '参数超范围', -4: '不是预期的内容', -5: '空', -6: '不支持', -7: '忙', -8: '超时', -9: '设备不在',
          -10: '固件报错', -11: '没有发送额度'}
CARD = ('size version function cccr_revision io_enable io_ready interrupt_enable common_pointer common_vendor common_product function_pointer '
        'function_vendor function_product chip_id block_length irq_resources common_status function_status chip_status bus_status cccr_status').split()


def copy(device):
    folder = PRIVATE / ('read-' + desk.now())
    folder.mkdir(mode=0o700, parents=True)
    _, _, part = desk.card(device)
    with desk.Mounted(part['path'], readonly=True) as root:
        s32 = desk.resolve(root, 'Windows', 'System32')
        files = [desk.resolve(s32, 'config', n) for n in ('SYSTEM', 'DRIVERS')]
        files += [p for n in LOGS if (p := desk.child(desk.resolve(s32, 'winevt', 'Logs'), n + '.evtx'))]
        files += [p for p in (desk.child(desk.resolve(root, 'Windows', 'INF'), 'setupapi.dev.log'),) if p]
        dumps = [p.name for f in ('Minidump',) if (d := desk.child(desk.resolve(root, 'Windows'), f)) for p in d.iterdir()]
        for path in files:
            (folder / path.name).write_bytes(path.read_bytes())
            (folder / path.name).chmod(0o600)
        print('驱动文件:', {n: sorted({x['sha256'][:8] for x in v.values() if isinstance(x, dict)}) for n, v in card.drivers(root).items()})
        print('蓝屏转储:', dumps or '没有')
    return folder


def value(kind, raw):
    if kind in (1, 2):
        return raw.decode('utf-16le', 'replace').rstrip('\0')
    if kind == 7:
        return [x for x in raw.decode('utf-16le', 'replace').split('\0') if x]
    return int.from_bytes(raw, 'little') if kind in (4, 11) else raw.hex()


def registry(folder):
    """The SYSTEM hive and the number of its current control set."""
    hive = desk.dm.hivex_module().Hivex(str(folder / 'SYSTEM'))
    select = desk.dm.hive_node(hive, 'Select')
    now, = [value(*hive.value_value(v)) for v in hive.node_values(select) if hive.value_key(v) == 'Current']
    return hive, now


def wlan_service(folder, since):
    """How Windows' WLAN service is started, and its events since a time. Numbers only, because the events name networks."""
    hive, now = registry(folder)
    node = desk.dm.hive_node(hive, f'ControlSet{now:03}\\Services\\wlansvc')
    start = {hive.value_key(v): value(*hive.value_value(v)) for v in hive.node_values(node)}.get('Start') if node else None
    log = folder / (LOGS[3] + '.evtx')
    seen = Counter(r['id'] for r in evtx.records(log.read_bytes()) if r['time'] >= since) if log.exists() else {}
    return ({2: '自动启动', 3: '手动启动', 4: '禁用'}.get(start, '没有这个服务' if start is None else hex(start)),
            '，'.join(f'{k} 号 {n} 条' for k, n in sorted(seen.items())) or '没有')


def devices(folder):
    hive, now = registry(folder)
    for bus in ('ACPI', 'SD'):
        top = desk.dm.hive_node(hive, f'ControlSet{now:03}\\Enum\\{bus}')
        for kind in hive.node_children(top) if top else []:
            if OURS.search(hive.node_name(kind)):
                for node in hive.node_children(kind):
                    v = {hive.value_key(x): value(*hive.value_value(x)) for x in hive.node_values(node)}
                    own = hive.node_get_child(node, 'Device Parameters')
                    notes = {hive.value_key(x): value(*hive.value_value(x)) for x in hive.node_values(own)} if own else {}
                    when = datetime.fromtimestamp(hive.node_timestamp(own) / 10**7 - 11644473600, timezone.utc) if own else None
                    yield (f'{bus}\\{hive.node_name(kind)}\\{hive.node_name(node)}', v.get('Service', '—'), str(v.get('DeviceDesc', '—')).split(';')[-1],
                           v.get('ConfigFlags', 0), {k: x for k, x in notes.items() if k.startswith('Mocha')}, when)


def told(notes):
    """The drivers' own notes in words."""
    signed = lambda x: x - (1 << 32) if x >> 31 else x
    if 'MochaOpenStep' in notes:
        yield f"打开总线: 到第 {notes['MochaOpenStep']} 步（{OPEN.get(notes['MochaOpenStep'], '?')}），结果 {notes['MochaOpenStatus']:#x}"
    if 'MochaCard' in notes:
        words = struct.unpack(f'<{len(CARD)}I', bytes.fromhex(notes['MochaCard']))
        yield f"读到的芯片信息（结果 {notes.get('MochaCardStatus', 0):#x}）: " + '，'.join(f'{k}={signed(v) if k.endswith("status") else hex(v)}' for k, v in zip(CARD, words) if k not in ('size', 'version'))
    if 'MochaStartStep' in notes:
        step, result = notes['MochaStartStep'], notes['MochaStartResult']
        yield f"启动芯片: 到第 {step} 步（{START.get(step, '?')}），结果 " + (f'{result:#x}' if step == 1 else f'{signed(result)}（{RESULT.get(signed(result), "?")}）')
        yield f"最后一次总线错误 {notes['MochaBusStatus']:#x}，命令参数 {notes['MochaBusCommand']:#010x}；固件返回 {signed(notes['MochaFirmwareStatus'])}"


def explain(folder):
    header = desk.hive_header((folder / 'SYSTEM').read_bytes())
    system = evtx.records((folder / 'System.evtx').read_bytes())
    pnp = evtx.records((folder / (LOGS[1] + '.evtx')).read_bytes())
    first = [r for r in system if r['id'] == 12 and r['provider'].endswith('Kernel-General')][-1]
    boot = [r for r in system if r['number'] >= first['number']]
    cpus = [r['values'][4] for r in boot if r['id'] == 55]
    print(f"最近一次启动: 平板时钟 {first['time']}，日志第 {first['number']}–{boot[-1]['number']} 条")
    print(f"  处理器 {len(cpus)} 颗，{sorted(set(cpus))} MHz；正常关机: {any(r['id'] == 6006 for r in boot)}；注册表完整: {header['clean']}")
    print('  意外断电或蓝屏的记录:', [r['number'] for r in boot if r['id'] in (41, 1001, 6008)] or '没有')
    print('这次启动里的无线设备:')
    lines = [r for r in boot if OURS.search(str(r['values']))]
    for r in lines or []:
        status = r['values'][2] if r['id'] == 219 else None
        print('  系统日志', r['number'], r['id'], r['values'][1] if r['id'] == 219 else r['values'],
              f'{status:#x} {STATUS.get(status, "")}' if status else '')
    for r in pnp:
        if r['time'] >= first['time'] and OURS.search(str(r['values'])):
            v, text = r['values'], ''
            if r['id'] in (410, 411):
                problem, status = int(v[6], 16), int(v[7], 16)
                text = f"{v[3]}: {PROBLEM.get(problem, hex(problem))}" + (f' {status:#x} {STATUS.get(status, "")}' if status else '')
            elif r['id'] == 400:
                text = f'配置为 {v[1]} {v[4]}'
            elif r['id'] == 430:
                text = '等安装程序来装'
            print('  配置日志', r['number'], r['id'], v[0], text)
    print('Windows 的无线服务: {}；这次启动里它的日志: {}'.format(*wlan_service(folder, first['time'])))
    print('注册表里的无线设备:')
    for path, service, name, flags, notes, when in devices(folder):
        print(f'  {path}: 服务 {service}，{name}' + (f'，标志 {flags:#x}' if flags else ''))
        if notes:
            print(f'    驱动自己记下的（写于平板时钟 {when:%Y-%m-%d %H:%M:%S} UTC；早于这次启动就是旧的）:')
            for line in told(notes):
                print('     ', line)


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = cli.add_mutually_exclusive_group(required=True)
    mode.add_argument('--device')
    mode.add_argument('--copy', type=Path)
    a = cli.parse_args()
    where = a.copy or copy(a.device)
    print('副本:', where)
    explain(where)
