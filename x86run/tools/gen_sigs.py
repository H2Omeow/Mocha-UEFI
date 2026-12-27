#!/usr/bin/env python3
"""生成 src/win/sigs.inc：系统函数和 COM 接口的调用约定表。

数据来源：本机安装的 Wine 的 i386 库（只读取参数个数和类型这类接口事实），
核对对象：Windows 10 ARM32 15035 系统库的导出表。

用法：gen_sigs.py [15035 系统库所在目录]      目录只用来核对和筛选，可以省略

表里每个签名是一个短串：
  首字母  S 被调方清栈，C 调用方清栈，V 可变参数
  参数    i 一个字；j 按 8 字节对齐的 64 位；f float；d double；R 接口编号指针；P 与 R 配对的返回指针；
          I## 传入接口指针；O## 返回接口指针（## 是两个高位为 1 的字节，接口下标）
  返回    > 之后：F float，D double，I## 接口指针；没有就是整数（64 位也一样，EDX 总是带回）
"""
import json
import re
import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
import wine_com  # noqa: E402
import wine_sigs  # noqa: E402

# 这些库一律用 x86 版（程序自带或 x86 目录里的），不需要签名
RUNTIME = re.compile(r'^(msvc|ucrtbase|vcruntime|mfc|atl\d|crtdll|concrt|vcomp|vccorlib|api-ms-win-crt)')
# Wine 没有写进描述表、但程序会用到的
EXTRA = {
    'DWriteCreateFactory': 'SiRP', 'DirectInput8Create': 'SiiRPi',
    'VerSetConditionMask': 'Sjii', 'wsprintfA': 'V', 'wsprintfW': 'V', 'ShellMessageBoxA': 'V', 'ShellMessageBoxW': 'V',
    'DbgPrint': 'V', 'DbgPrintEx': 'V', 'wvnsprintfA': 'Siiii', 'wvnsprintfW': 'Siiii', 'wnsprintfA': 'V', 'wnsprintfW': 'V',
    'RtlUnwind': 'Siiii', 'RtlRaiseException': 'Si', 'RtlCaptureContext': 'Si',
}
# Wine 没实现、公开文档里有定义的函数：参数占几个字
WORDS = {
    0: 'GetInputDesktop',
    1: 'BrandingFormatString Heap32Next GetDpiForShellUIComponent UnregisterScaleChangeEvent HlinkGoBack HlinkGoForward InstallApplication SHCreateProcessAsUserW '
       'AvRtDeleteThreadOrderingGroup AvRtJoinThreadOrderingGroup AvRtLeaveThreadOrderingGroup AvRtWaitOnThreadOrderingGroup',
    2: 'Heap32ListNext DwmQueryThumbnailSourceSize DwmSetDxFrameDuration IStream_ReadStr IStream_WriteStr RevokeScaleChangeNotifications '
       'InitPropVariantFromFileTime InitPropVariantFromStringAsVector ClearPropVariantArray ClearVariantArray SymEnumProcesses HlinkNavigateMoniker '
       'CredUIConfirmCredentialsA',
    3: 'HIMAGELIST_QueryInterface ImageList_WriteEx Heap32First EndTask DwmModifyPreviousDxFrameDuration IStream_Copy SymGetHomeDirectory SymGetHomeDirectoryW '
       'InitPropVariantFromBooleanVector InitPropVariantFromDoubleVector InitPropVariantFromFileTimeVector InitPropVariantFromInt16Vector '
       'InitPropVariantFromInt32Vector InitPropVariantFromInt64Vector InitPropVariantFromUInt16Vector InitPropVariantFromUInt32Vector '
       'InitPropVariantFromUInt64Vector InitPropVariantFromResource InitVariantFromBooleanArray InitVariantFromDoubleArray InitVariantFromFileTimeArray '
       'InitVariantFromInt16Array InitVariantFromInt32Array InitVariantFromInt64Array InitVariantFromStringArray InitVariantFromUInt16Array '
       'InitVariantFromUInt32Array InitVariantFromUInt64Array InitVariantFromResource',
    4: 'BrandingLoadString TaskDialogIndirect LoadIconMetric ImageList_CoCreateInstance ImageList_ReadEx AvRtCreateThreadOrderingGroup MonikerRelativePathTo GetMarkOfTheWeb URLOpenPullStreamA',
    5: 'LoadIconWithScaleDown AvRtCreateThreadOrderingGroupExA AvRtCreateThreadOrderingGroupExW SHCreateThreadWithHandle CredUIParseUserNameA XInputGetAudioDeviceIds '
       'WTSSetSessionInformationA WTSSetSessionInformationW',
    8: 'TaskDialog OleLoadPictureFileEx', 9: 'DrawShadowText', 10: 'CredUIPromptForCredentialsA', 11: 'OleCreateLinkEx OleCreateLinkFromDataEx OleCreateLinkToFileEx', 12: 'OleCreateEx',
}
EXTRA |= {n: 'S' + 'i' * k for k, v in WORDS.items() for n in v.split()}


def fnv(s):
    h = 0x811c9dc5
    for b in s.encode('latin1'):
        h = ((h ^ b) * 0x01000193) & 0xffffffff
    return h


def import_libs():
    """每个库的 {函数: 字节数或 None}，None 表示调用方清栈"""
    out = {}
    for lib in sorted(Path(wine_sigs.LIB).glob('*.a')):
        d = lib.read_bytes()
        t = out.setdefault(lib.name[3:-2].lower(), {})
        for m in re.finditer(rb'\0_([A-Za-z_?$][\w?$@]*?)(?:@(\d+))?(?=\0)', d):
            n = m.group(1).decode()
            if n.startswith(('_imp_', '__wine')):
                continue
            t.setdefault(n, int(m.group(2)) if m.group(2) else None)
    return out


def native_exports(folder):
    res = {}
    for p in Path(folder).rglob('*'):
        if p.is_file() and p.suffix.lower() in ('.dll', '.drv', '.ocx', '.cpl', '.acm'):
            try:
                res[p.name.lower()] = wine_sigs.Pe(str(p)).exports()
            except (KeyError, struct.error, ValueError):
                pass
    return res


def main():
    iid, vt, fn = wine_com.collect()
    relay, fwd = {}, {}
    for path in sorted(Path(wine_sigs.LIB).iterdir()):
        if path.suffix.lower() in ('.dll', '.drv', '.ocx', '.cpl', '.acm', '.ax'):
            s = wine_sigs.signatures(str(path))
            if s:
                relay[path.name.lower()] = s
            fwd[path.name.lower()] = wine_sigs.Pe(str(path)).forwards()
    for _ in range(4):                                     # 转发的导出跟着目标走，可能转好几次
        for d, t in fwd.items():
            for n, (d2, n2) in t.items():
                s = relay.get(d2, {}).get(n2)
                if s:
                    relay.setdefault(d, {}).setdefault(n, s)
    libs = import_libs()
    anylib = {}
    for t in libs.values():
        for n, b in t.items():
            if anylib.get(n) is None:
                anylib[n] = b if n not in anylib or b is not None else None
    native = native_exports(sys.argv[1]) if len(sys.argv) > 1 else {}

    # 接口编号：有 IID 的按 IID 排序在前，没有的在后
    ids = sorted((k for k in vt if k in iid), key=lambda k: bytes.fromhex(iid[k]))
    ids = [k for i, k in enumerate(ids) if not i or iid[k] != iid[ids[i - 1]]]
    named = len(ids)
    ids += sorted(k for k in vt if k not in iid)
    index = {k: i for i, k in enumerate(ids)}
    byiid = {iid[k]: index[k] for k in ids[:named]}
    for k in vt:
        if k not in index:
            index[k] = byiid[iid[k]]

    def enc(tok, ret=False):
        if tok[:2] in ('I:', 'O:'):
            i = index.get(tok[2:])
            if i is None:
                return '' if ret else 'i'
            return tok[0] + chr(0x80 | i >> 7) + chr(0x80 | i & 127)
        if ret:
            return tok if tok in 'FD' else ''
        if tok[0] in 'FD' and len(tok) == 2:
            return tok[0].lower() * int(tok[1])
        return tok

    def pack(text, conv):
        parts = text.split(' ')
        args, ret = parts[:-1], enc(parts[-1], True)
        args = [a for a in args if a]
        if 'V' in args:
            return 'V'
        return conv + ''.join(enc(a) for a in args) + ('>' + ret if ret else '')

    def nbytes(sig):
        n = k = 0
        body = sig[1:].split('>')[0]
        while k < len(body):
            c = body[k]
            n += 8 if c in 'jd' else 4
            k += 3 if c in 'IO' else 1
        return n

    alldwarf = {}
    for t in fn.values():
        for n, s in t.items():
            alldwarf.setdefault(n, []).append(s)
    allrelay = {}
    for t in relay.values():
        for n, s in t.items():
            if n[0] != '#':
                allrelay.setdefault(n, []).append(s)

    # 64 位整数的 j 只有在声明里也查不到时才值得人工看
    review, mismatch, zero = {}, [], {}

    def choose(dll, name):
        """一个函数的签名串；查不到返回 None"""
        r = relay.get(dll, {}).get(name)
        rs = [r] if r else allrelay.get(name, [])
        stem = dll.rsplit('.', 1)[0]
        lib = libs.get(stem, {})
        size = lib[name] if name in lib else anylib.get(name, -1)
        conv = 'C' if size is None else 'S'
        if rs:
            r = rs[0]
            body = ''.join({'s': 'i', 'w': 'i'}.get(c, c) for c in r[:-1])
            want = nbytes('S' + body)
        else:
            want = size if size not in (-1, None) else None
        for s in ([fn[dll][name]] if name in fn.get(dll, {}) else []) + alldwarf.get(name, []):
            p = pack(s, conv)
            if p == 'V' and size is None:
                return 'V'
            if p != 'V' and want is not None and nbytes(p) == want:
                if rs and re.sub('[^fd]', '', body) != re.sub('[^fd]', '', p.split('>')[0]):
                    continue
                return p
        if rs:
            if 'j' in body:
                review[name] = body
            return conv + body
        if want == 0:                                      # Wine 没实现的函数在导入库里也写 0，不能当真
            zero.setdefault(name, dll)
            return None
        if want is not None and want % 4 == 0:
            return 'S' + 'i' * (want // 4)
        return None

    # 有些库在 Wine 里没有调试描述（dwrite、ksuser 等），参数个数要靠导入库和头文件，不能整个跳过
    table, dlls = {}, sorted((set(relay) | set(fwd)) & (set(native) or set(relay)))
    stats = []
    per = {}
    for d in dlls:
        if RUNTIME.match(d):
            continue
        names = set(relay.get(d, ()))
        ords = {}
        if d in native:
            for n, o, _ in native[d]:
                if n:
                    names.add(n)
                else:
                    ords[o] = 1
        got = {}
        for n in names:
            s = EXTRA.get(n) or choose(d, n)
            if s:
                got[n] = s
        per[d] = got
        if d in native:
            real = [n for n, _, _ in native[d] if n]
            stats.append((d, len(real), sum(n in got for n in real), len(ords), sum(f'#{o}' in got for o in ords)))
    count = {}
    for d, got in per.items():
        for n, s in got.items():
            if n[0] != '#':
                count.setdefault(n, {}).setdefault(s, []).append(d)
    for n, v in count.items():
        table[n] = max(v, key=lambda s: (len(v[s]), 'kernel32.dll' in v[s] or 'user32.dll' in v[s] or 'ole32.dll' in v[s], s))
    for d, got in per.items():
        for n, s in got.items():
            if n[0] == '#' or table[n] != s:
                table[f'{d}!{n}'] = s
    for n, s in EXTRA.items():
        table.setdefault(n, s)

    sigs, order = {}, []

    def sid(s):
        if s not in sigs:
            sigs[s] = len(order)
            order.append(s)
        return sigs[s]

    meth, first, num = [], [], []
    for k in ids:
        first.append(len(meth))
        num.append(len(vt[k]))
        meth += [sid(pack('i ' + m.split(' ', 1)[1] if m[:2] == 'I:' else m, 'S')) for _, m in vt[k]]     # this 的类型不用记
    rows = sorted((fnv(n), sid(s), n) for n, s in table.items())
    dup = [(a, b) for a, b in zip(rows, rows[1:]) if a[0] == b[0]]
    if dup:
        raise SystemExit(f'哈希冲突：{dup[:5]}')
    if len(order) > 65535 or len(ids) > 16383:
        raise SystemExit('表太大')

    text, off = bytearray(), []
    for s in order:
        off.append(len(text))
        text += s.encode('latin1') + b'\0'
    names, noff = bytearray(), []
    for k in ids:
        noff.append(len(names))
        names += k.encode() + b'\0'

    def arr(kind, name, items, per_line, fmt):
        lines = [f'static const {kind} {name}[{len(items)}] = {{']
        for i in range(0, len(items), per_line):
            lines.append(','.join(fmt(x) for x in items[i:i + per_line]) + ',')
        return lines + ['};']

    out = ['/* 由 tools/gen_sigs.py 生成，不要手改。写法见生成脚本开头的说明。 */',
           f'enum {{ SIG_FUNCS = {len(rows)}, SIG_IFACES = {len(ids)}, SIG_IFACES_IID = {named} }};']
    out += arr('u8', 'sig_text', list(text), 40, str)
    out += arr('u32', 'sig_off', off, 20, str)
    out += arr('u32', 'fn_hash', [r[0] for r in rows], 12, hex)
    out += arr('u16', 'fn_sig', [r[1] for r in rows], 24, str)
    out += arr('u32', 'iface_iid', [x for k in ids[:named] for x in struct.unpack('<4I', bytes.fromhex(iid[k]))], 12, hex)
    out += arr('u32', 'iface_first', first, 20, str)
    out += arr('u16', 'iface_count', num, 30, str)
    out += arr('u16', 'iface_method_tab', meth, 24, str)
    out += arr('u8', 'iface_names', list(names), 40, str)
    out += arr('u32', 'iface_name_off', noff, 20, str)
    (ROOT / 'src/win/sigs.inc').write_text('\n'.join(out) + '\n')
    print(f'函数 {len(rows)}，接口 {len(ids)}，方法 {len(meth)}，不同的签名 {len(order)}，'
          f'大约 {(len(text) + 4 * len(off) + 6 * len(rows) + 16 * named + 6 * len(ids) + 2 * len(meth) + len(names)) // 1024} KB')
    print('只有描述串、含 64 位参数、要人工看的：', review)
    json.dump(zero, open(ROOT / 'build/zero-sigs.json', 'w'), indent=0)
    if stats:
        a, b, c, e = (sum(x[i] for x in stats) for i in (1, 2, 3, 4))
        print(f'15035：{len(stats)} 个库，按名导出 {a}，有签名 {b}；只有序号的 {c}，有签名 {e}')
        json.dump({d: [n for n, _, _ in native[d] if n and n not in per[d]] for d in per if d in native}, open(ROOT / 'build/missing-sigs.json', 'w'), indent=0)


if __name__ == '__main__':
    main()
