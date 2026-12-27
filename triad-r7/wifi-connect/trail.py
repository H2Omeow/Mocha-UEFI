#!/usr/bin/python3 -B
"""What the WLAN driver MochaWlan.sys wrote down about its last runs: requests, answers, firmware events, frames. Read-only.

  trail.py --device /dev/sdX    copy registry and logs from the card (../wifi-card-1/logs.py does it, read-only) and tell the last run
  trail.py --copy FOLDER        tell the last run of an earlier copy
  trail.py --record FILE        tell one record as it is in the registry; the regression test leaves one
Options: --run N another run (the registry keeps four), --full also every routine request.

The driver writes numbers only: no network name, no address, no key. The times are those of the tablet's clock.
"""
import argparse
from datetime import datetime, timedelta, timezone
import importlib.util
from pathlib import Path
import re
import struct
import sys

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
MAGIC, HEAD, FIRST, ROWS = 0x3154574d, 40, 160, 800                     # as in wifi-ndis/adapter.c
SIZE = HEAD + 20 * ROWS
RESULT = {0: '成功', 1: '总线出错', 2: '格式不对', 3: '参数超范围', 4: '不是预期的内容', 5: '空', 6: '不支持', 7: '忙', 8: '超时', 9: '设备不在', 10: '固件拒绝', 11: '没有发送额度'}
STEP = {1: '找功能 2 并打开总线', 2: '读卡内信息', 3: '启用功能 1', 4: '请求时钟', 5: '读芯片编号', 6: '列出核心', 7: '设 SDIO 核心', 8: '停住芯片的 CPU', 9: '算内存大小',
        10: '上传固件并读回', 11: '启动芯片的 CPU', 12: '快速时钟', 13: '启用功能 2', 14: '等固件就绪', 15: '发配置命令', 16: '完成'}
EVENT = {0: '加入网络', 3: '认证', 5: '解除认证', 6: '被路由器解除认证', 7: '关联', 11: '解除关联', 12: '被路由器解除关联', 16: '链路', 17: '校验值不对', 41: '固件看门狗'}
COMMAND = {1: '查编号方式', 2: '开射频', 20: '设网络类型', 22: '设认证方式', 26: '加入网络', 49: '设被动搜索', 52: '断开', 86: '设省电', 134: '设加密方式', 217: '查可用频道', 262: '读', 263: '写'}
TOLD = {'SCAN_CONFIRM': '搜索结束', 'CONNECTION_START': '开始连接', 'CONNECTION_COMPLETION': '连接结束', 'ASSOCIATION_START': '开始关联', 'ASSOCIATION_COMPLETION': '关联结束',
        'DISASSOCIATION': '断开了', 'PHY_STATE_CHANGED': '开关状态', 'LINK_STATE': '链路状态', 'TKIPMIC_FAILURE': '校验值不对'}
DROPPED = {0: '', 1: '（先留着，等连上再交）', 2: '（没连上，丢掉）', 3: '（还没放行，丢掉）', 4: '（Windows 没要这一类，丢掉）'}
ENDS = {'SUCCESS': '成功', 'FAILURE': '失败', 'UNREACHABLE': '联系不上路由器了', 'RADIO_OFF': '无线关了', 'CANCELLED': 'Windows 取消了', 'SYSTEM_ERROR': '芯片出错',
        'CANDIDATE_LIST_EXHAUSTED': '没有合适的网络', 'DISASSOCIATED_BY_OS': 'Windows 要断开', 'DISASSOCIATED_BY_RESET': 'Windows 重置'}
WRONG = {1: '两分钟没见到', 2: '要的是另一个地址', 4: '频段不对', 8: '被排除', 16: '保护方式不合'}
CIPHER = {0: '开放', 1: 'WEP', 2: 'TKIP', 4: 'CCMP', 5: 'WEP'}
SETTINGS = ('CONNECT', 'DISCONNECT', 'RESET', 'SCAN_REQUEST', 'NIC_POWER', 'CIPHER', 'AUTHENTICATION', 'PACKET_FILTER', 'MULTICAST')


def headers():
    """Request, status and result numbers by name, from the headers the driver is built with."""
    folder = ROOT / '.deps/wdk-rs5/Include/10.0.17763.0'
    dot, ndis, codes, nt = ((folder / n).read_text(errors='replace') if (folder / n).exists() else ''
                            for n in ('shared/windot11.h', 'shared/ntddndis.h', 'km/ndis.h', 'shared/ntstatus.h'))
    oid = {0x0d010300 + int(n): name for name, n in re.findall(r'#define\s+OID_(DOT11_\w+)\s+\(OID_DOT11_NDIS_START\s*\+\s*(\d+)\)', dot)}
    kind, must = {'NWF_OPERATIONAL_OID': 1, 'NWF_STATISTICS_OID': 2}, {'NWF_MANDATORY_OID': 1, 'NWF_OPTIONAL_OID': 2}
    for name, n, k, m in re.findall(r'#define\s+OID_(DOT11_\w+)\s+NWF_DEFINE_OID\(\s*(\w+)\s*,\s*(\w+)\s*,\s*(\w+)\s*\)', dot):
        if k in kind and m in must: oid[0x0e000000 | kind[k] << 16 | must[m] << 8 | int(n, 0)] = name
    for name, n in re.findall(r'#define\s+OID_(\w+)\s+(?:\(\(NDIS_OID\))?\s*(0x[0-9A-Fa-f]{8})', ndis): oid.setdefault(int(n, 16), name)
    status = {}
    for text, start, cast in ((codes, 'NDIS_STATUS', 'NDIS_STATUS'), (nt, 'STATUS', 'NTSTATUS')):
        for name, n in re.findall(rf'#define\s+{start}_(\w+)\s+\(\({cast}\)\s*(0x[0-9A-Fa-f]{{8}})L?\)', text): status.setdefault(int(n, 16), name)
    ended = {int(n, 0): name for name, n in re.findall(r'#define\s+DOT11_ASSOC_STATUS_(\w+)\s+\(?(0x[0-9A-Fa-f]+|\d+)', dot)}
    return oid, status, ended


OID, STATUS, ENDED = headers()


def signed(v):
    return v - (v >> 31 << 32)


def result(v):
    v = signed(v)
    return RESULT.get(-v, '固件错误') + ('' if not v else f'（{v}）')


def parse(blob):
    """Heading and rows (ms, kind, extra, a, b, c), oldest first."""
    if len(blob) != SIZE or struct.unpack_from('<I', blob)[0] != MAGIC:
        raise SystemExit('不是这个驱动的记录')
    names = 'run total clock_low clock_high now sent received unsent dropped'.split()
    head = dict(zip(names, struct.unpack_from('<9I', blob, 4)))
    ring, total = ROWS - FIRST, head['total']
    order = list(range(min(total, FIRST)))
    if total > FIRST:
        order += [FIRST + (n - FIRST) % ring for n in range(max(FIRST, total - ring), total)]
    rows = []
    for i in order:
        ms, kind, a, b, c = struct.unpack_from('<5I', blob, HEAD + 20 * i)
        rows.append((ms, kind & 255, kind >> 8, a, b, c))
    head['lost'] = total - len(rows)
    written = datetime(1601, 1, 1, tzinfo=timezone.utc) + timedelta(microseconds=(head['clock_high'] << 32 | head['clock_low']) // 10)
    head['written'], head['zero'] = written, written - timedelta(milliseconds=head['now'])      # zero: when the tablet's own counter was 0
    return head, rows


def message(info):
    """Which message of the handshake an EAPOL-Key frame is."""
    pair, asks, signed_, safe = info & 8, info & 0x80, info & 0x100, info & 0x200
    if not info: return '握手以外的消息'
    if not pair: return '换广播密钥' if asks else '广播密钥的回答'
    return ('第 3 条' if signed_ else '第 1 条') if asks else '第 4 条' if safe else '第 2 条'


def frame(a, size):
    kind, more = a & 0xffff, a >> 16
    if kind == 0x888e: return f'握手消息，{message(more)}（{size} 字节）'
    what = {0x800: 'IPv4', 0x806: '找 IPv4 邻居 (ARP)', 0x86dd: 'IPv6'}.get(kind, f'类型 {kind:#06x}')
    return what + {67: '，要地址 (DHCP)', 68: '，给地址 (DHCP)', 53: '，查域名'}.get(more, f'，UDP 到 {more} 端口' if more else '') + f'（{size} 字节）'


def tell(row):
    """One row in words, and whether it is worth reading without --full."""
    _, kind, extra, a, b, c = row
    if kind == 1:
        name, how = OID.get(a, hex(a)), {0: '查', 1: '设', 2: '查', 12: '办'}.get(extra & 255, str(extra & 255))
        good = b in (0, 0x40010018)
        value = f'，值 {c:#x}' if extra & 255 == 1 else ''
        took = f'，{extra >> 8} ms' if extra >> 8 >= 10 else ''
        return f'Windows {how} {name}{value}: ' + ('成功' if good else f'拒绝 {b:#010x} {STATUS.get(b, "")}'.rstrip()) + took, \
            not good and a in OID and extra & 255 == 1 or extra & 255 == 1 and any(s in name for s in SETTINGS)
    if kind == 4:
        name = STATUS.get(a, hex(a)).replace('DOT11_', '')
        text = f'告诉 Windows: {TOLD.get(name, name)}'
        if name in ('ASSOCIATION_COMPLETION', 'CONNECTION_COMPLETION', 'DISASSOCIATION'):
            why = ENDED.get(b, hex(b))
            text += '，' + ENDS.get(why, why)
        elif name == 'SCAN_CONFIRM': text += ('，成功' if not b else f'，{b:#010x} {STATUS.get(b, "")}') + f'；给它看 {c >> 8} 个，手里共 {c & 255} 个'
        elif name == 'LINK_STATE': text += {1: '：通', 2: '：断'}.get(b, f' {b}')
        elif name == 'PHY_STATE_CHANGED': text += '：开' if b else '：关'
        return text, True
    if kind == 6:
        return f'启动芯片: 到第 {a} 步（{STEP.get(a, "?")}），' + (f'结果 {b:#010x}' if a == 1 else result(b)) + (f'，固件状态 {signed(c)}' if c else ''), True
    if kind in (7, 8, 9): return {7: 'Windows 让驱动停下收发', 8: 'Windows 让驱动开始收发', 9: '驱动开始'}[kind], True
    if kind == 10: return '驱动结束' + ('（正在关机或设备已拔走）' if a else ''), True
    if kind == 11: return f'发出 {frame(a, b)}' + ('，还没放行，没发' if c == 3 else '' if not c else '，没发出: ' + result(c)), True
    if kind == 12: return f'收到 {frame(a, b)}{DROPPED.get(c, c)}', True
    if kind == 13: return f'最后的总线状态 {a:#010x}，命令参数 {b:#010x}', True
    if kind == 15:
        letters = struct.pack('>I', b).rstrip(b'\0').decode('ascii', 'replace')
        return f'固件命令 {COMMAND.get(a, a)}' + (f' {letters}…' if b else '') + f' 没成: {result(c)}', True
    if kind == 16:
        flags = a >> 16
        return f'固件事件: {EVENT.get(a & 0xffff, a & 0xffff)}' + (('（通）' if flags & 1 else '（断）') if a & 0xffff == 16 else '') + f'，状态 {signed(b)}，原因 {signed(c)}', True
    if kind == 17:
        why = '、'.join(text for bit, text in WRONG.items() if b & bit)
        rsn = f'；它的保护: 广播 {CIPHER.get(c & 255, c & 255)}，单播 {"/".join(CIPHER.get(i + 1, str(i + 1)) for i in range(8) if c >> 8 >> i & 1)}' if c else ''
        return f'挑网络: 手里 {a >> 8} 个，同名 {a & 255} 个，' + ('有合适的' if b & 0x100 else '没有合适的') + (f'（{why}）' if why else '') + rsn, True
    if kind == 18: return f'选中频道 {a} 上的，信号 {signed(b)} dBm，能力 {c:#06x}', True
    if kind == 19: return f'芯片出了故障: {result(a)}，总线状态 {b:#010x}，命令参数 {c:#010x}', True
    if kind == 20: return f'驱动自己按名字搜了一次: {result(a)}，见到 {b} 个，手里原有 {c} 个', True
    return f'{kind} {extra} {a:#x} {b:#x} {c:#x}', True


CONNECT, PAIR_KEY, GROUP_KEY = ('DOT11_CONNECT_REQUEST', 'DOT11_CIPHER_KEY_MAPPING_KEY', 'DOT11_CIPHER_DEFAULT_KEY')


def attempts(rows):
    """For every connection Windows asked for: how far it came."""
    told = {n: v for v, n in STATUS.items()}
    marks = [('Windows 要求连接', lambda k, e, a, b, c: k == 1 and OID.get(a) == CONNECT and not b),
             ('挑到了网络', lambda k, e, a, b, c: k == 18),
             ('固件报告连上', lambda k, e, a, b, c: k == 4 and a == told.get('DOT11_ASSOCIATION_COMPLETION') and not b),
             ('收到握手第 1 条', lambda k, e, a, b, c: k == 12 and a & 0xffff == 0x888e and message(a >> 16) == '第 1 条' and c < 2),
             ('发出第 2 条', lambda k, e, a, b, c: k == 11 and a & 0xffff == 0x888e and message(a >> 16) == '第 2 条' and not c),
             ('收到第 3 条（密码对）', lambda k, e, a, b, c: k == 12 and a & 0xffff == 0x888e and message(a >> 16) == '第 3 条' and c < 2),
             ('发出第 4 条', lambda k, e, a, b, c: k == 11 and a & 0xffff == 0x888e and message(a >> 16) == '第 4 条' and not c),
             ('装好单播密钥', lambda k, e, a, b, c: k == 1 and OID.get(a) == PAIR_KEY and not b),
             ('装好广播密钥', lambda k, e, a, b, c: k == 1 and OID.get(a) == GROUP_KEY and not b),
             ('要地址', lambda k, e, a, b, c: k == 11 and a == 67 << 16 | 0x800 and not c),
             ('拿到地址', lambda k, e, a, b, c: k == 12 and a == 68 << 16 | 0x800 and not c)]
    wanted = [i for i, row in enumerate(rows) if row[1] == 1 and OID.get(row[3]) == CONNECT]
    starts = [i for i in wanted if not rows[i][4]]                      # a refused request does not end the attempt before it
    for first in wanted:
        if first not in starts:
            yield rows[first][0], [], f'被驱动拒绝，{rows[first][4]:#010x} {STATUS.get(rows[first][4], "")}'.rstrip()
            continue
        part = rows[first:min([i for i in starts if i > first], default=len(rows))]
        done = [name for name, test in marks if any(test(*row[1:]) for row in part)]
        secured = any('条' in name for name in done) or any(row[1] == 17 and row[5] for row in part)
        names = [name for name, _ in marks if secured or '条' not in name and '密钥' not in name]
        last = names.index(done[-1])
        between = [name for name in names[:last] if name not in done]
        yield part[0][0], done, ('走完了' if last == len(names) - 1 else f'停在“{names[last + 1]}”之前') + ('；中间没有看到: ' + '、'.join(between) if between else '')


def show(blob, full=False):
    head, rows = parse(blob)
    clock = lambda ms: (head['zero'] + timedelta(milliseconds=ms)).strftime('%H:%M:%S.%f')[:-3]
    print(f"第 {head['run']} 次运行；最后写于平板时钟 {head['written']:%Y-%m-%d %H:%M:%S} UTC；{len(rows)} 行" + (f"，中间另有 {head['lost']} 行没留下" if head['lost'] else ''))
    print(f"数据帧: 发出 {head['sent']}，没发出 {head['unsent']}，交给 Windows {head['received']}，丢掉 {head['dropped']}")
    for row in rows:
        text, worth = tell(row)
        if worth or full: print(f'  {clock(row[0])} {text}')
    tries = list(attempts(rows))
    print('Windows 要求连接的次数:', len(tries))
    for ms, done, end in tries:
        print(f'  {clock(ms)} ' + (' → '.join(done) + '；' if done else '') + end)
    return head, rows, tries


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    where = ap.add_mutually_exclusive_group(required=True)
    where.add_argument('--device')
    where.add_argument('--copy', type=Path)
    where.add_argument('--record', type=Path)
    ap.add_argument('--run', type=int)
    ap.add_argument('--full', action='store_true')
    a = ap.parse_args()
    if a.record:
        show(a.record.read_bytes(), a.full)
        return
    spec = importlib.util.spec_from_file_location('mocha_card_logs', HERE.parent / 'wifi-card-1/logs.py')
    logs = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(logs)
    folder = a.copy or logs.copy(a.device)
    print('副本:', folder)
    found = {}
    for path, _, _, _, notes, _ in logs.devices(folder):
        for name, data in notes.items():
            if re.fullmatch(r'MochaTrail\d', name) and len(data) == 2 * SIZE:
                blob = bytes.fromhex(data)
                found[parse(blob)[0]['run']] = blob
        for line in logs.told({k: v for k, v in notes.items() if not k.startswith('MochaTrail')}):
            print(' ', path.split('\\')[1][-4:], line)
    if not found:
        raise SystemExit('卡上还没有这种记录：带记录的驱动没有运行过')
    print('留下的运行:', sorted(found))
    run = a.run or max(found)
    if run not in found:
        raise SystemExit(f'没有第 {run} 次运行的记录')
    show(found[run], a.full)


if __name__ == '__main__':
    main()
