"""虚拟机测试用：读写 PE 临时副本里的注册表文件。只用于电脑上的虚拟机镜像。"""
import ctypes
import sys
from pathlib import Path

HIVE_USR = Path(__file__).resolve().parents[2] / '.deps/windows-tools/winpe-offline-tools/sysroot/usr'


def module():
    try:
        import hivex
    except ImportError:
        ctypes.CDLL(str(HIVE_USR / 'lib/x86_64-linux-gnu/libhivex.so.0'))
        sys.path.insert(0, str(HIVE_USR / 'lib/python3/dist-packages'))
        import hivex
    return hivex


def set_string(path, key, name, text):
    h = module().Hivex(str(path), write=True)
    n = h.root()
    for part in key.split('\\'):
        n = h.node_get_child(n, part)
        if not n:
            raise KeyError(part)
    old = {h.value_key(v): h.value_value(v) for v in h.node_values(n)}
    kind = old[name][0] if name in old else 1
    h.node_set_value(n, {'key': name, 't': kind, 'value': (text + '\0').encode('utf-16le')})
    h.commit(None)
    return old.get(name)


def dump(path, key):
    h = module().Hivex(str(path))
    n = h.root()
    for part in key.split('\\'):
        n = h.node_get_child(n, part)
    for v in h.node_values(n):
        t, d = h.value_value(v)
        print(' ', h.value_key(v), t, d.decode('utf-16le', 'replace').rstrip('\0') if t in (1, 2) else d[:16].hex())
    for c in h.node_children(n):
        print('  [', h.node_name(c), ']')
