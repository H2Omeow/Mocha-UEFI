"""The file list ("metadata") of an image in a WIM: read it, put files into it, write a small WIM that has only this list and the new files.
Everything else in such a WIM is found by its SHA-1 in another WIM, the reference. wimlib and Windows both know this ("delta WIM").

Format: the public description of the Windows Imaging File Format, and wimlib. Only what the images of this project have: no compression in
what is written, no WIMs in parts.
"""
import ctypes
import hashlib
import os
from pathlib import Path
import struct
import tempfile
import uuid

ENTRY = struct.Struct('<QIiQQQQQQ20sIQHHH')                             # a file or folder, before its name: 102 bytes
STREAM = struct.Struct('<QQ20sH')
NONE = bytes(20)


class Node:
    """fields: see ENTRY; streams: [(sha1, name)] besides the main one"""
    __slots__ = ('attributes', 'security', 'unused', 'times', 'sha1', 'tag', 'group', 'short', 'name', 'streams', 'extra', 'children')

    def copy(self):
        n = Node()
        for k in Node.__slots__:
            setattr(n, k, getattr(self, k))
        return n

    def child(self, name):
        return next((c for c in self.children or () if c.name.casefold() == name.casefold()), None)


class Metadata:
    """security: [descriptor]; root: Node"""

    def __init__(self, data):
        self.data = data
        total, n = struct.unpack_from('<II', data, 0)
        sizes = struct.unpack_from(f'<{n}Q', data, 8)
        at, self.security = 8 + 8 * n, []
        for size in sizes:
            self.security.append(bytes(data[at:at + size]))
            at += size
        assert (at + 7) // 8 * 8 == (total + 7) // 8 * 8
        self.root, offset, _ = self.entry((total + 7) // 8 * 8)
        self.read_children(self.root, offset)

    def entry(self, at):
        length = struct.unpack_from('<Q', self.data, at)[0]
        if length <= 8:
            return None, 0, at + 8
        f = ENTRY.unpack_from(self.data, at)
        n = Node()
        n.attributes, n.security, n.unused, n.times, n.sha1, n.tag, n.group = f[1], f[2], f[4:6], f[6:9], f[9], f[10], f[11]
        streams, short, name = f[12:15]
        p = at + 102
        n.name = self.data[p:p + name].decode('utf-16-le', 'surrogatepass')
        p += name + 2 if name else 0
        n.short = self.data[p:p + short].decode('utf-16-le', 'surrogatepass')
        p += short + 2 if short else 0
        p = (p - at + 7) // 8 * 8 + at
        n.extra = bytes(self.data[p:at + length])                       # tagged items such as the object id
        p, n.streams, n.children = at + (length + 7) // 8 * 8, [], None
        for _ in range(streams):
            size, _, sha1, k = STREAM.unpack_from(self.data, p)
            n.streams.append((sha1, self.data[p + 38:p + 38 + k].decode('utf-16-le', 'surrogatepass')))
            p += (size + 7) // 8 * 8
        return n, f[3], p

    def read_children(self, node, at):
        stack = [(node, at)]
        while stack:
            node, at = stack.pop()
            node.children = []
            while True:
                n, offset, at = self.entry(at)
                if n is None:
                    break
                node.children.append(n)
                if n.attributes & 0x10 and not n.attributes & 0x400:
                    n.children = []
                    if offset:
                        stack.append((n, offset))

    def find(self, path):
        n = self.root
        for part in path.strip('/').split('/') if path.strip('/') else []:
            n = n and n.child(part)
        return n

    def walk(self):
        stack = [('', self.root)]
        while stack:
            path, n = stack.pop()
            yield path or '/', n
            for c in n.children or ():
                stack.append((path + '/' + c.name, c))

    def rights(self, descriptor):
        if descriptor not in self.security:
            self.security.append(descriptor)
        return self.security.index(descriptor)

    def put(self, path, sha1, like, descriptor, time):
        """A new file, or a new content for one that is there. like: a Node whose attributes are taken; time: for new ones"""
        folder, name = path.rsplit('/', 1)
        parent = self.find(folder)
        assert parent is not None and parent.children is not None, folder + ' is missing'
        there = parent.child(name)
        if there:
            assert not there.streams and not there.group, path + ' has streams or links'
            there.sha1 = sha1
            return
        n = Node()
        n.attributes, n.unused, n.tag, n.group, n.short, n.streams, n.extra = like.attributes & ~0x400 & 0xffff, (0, 0), 0, 0, '', [], b''
        n.name, n.sha1, n.times, n.children, n.security = name, sha1, (time,) * 3, [] if sha1 is None else None, self.rights(descriptor)
        n.sha1 = n.sha1 or NONE
        at = next((i for i, c in enumerate(parent.children) if c.name.upper() > name.upper()), len(parent.children))
        parent.children.insert(at, n)

    def bytes(self):
        sizes = [len(s) for s in self.security]
        total = 8 + 8 * len(sizes) + sum(sizes)
        head = struct.pack(f'<II{len(sizes)}Q', total, len(sizes), *sizes) + b''.join(self.security)
        head += bytes(-len(head) % 8)
        out, size = [head], len(head)

        def packed(n, offset):
            name, short = n.name.encode('utf-16-le', 'surrogatepass'), n.short.encode('utf-16-le', 'surrogatepass')
            body = (name + b'\0\0' if name else b'') + (short + b'\0\0' if short else b'')
            body += bytes(-(102 + len(body)) % 8) + n.extra
            d = ENTRY.pack(102 + len(body), n.attributes, n.security, offset, *n.unused, *n.times, n.sha1, n.tag, n.group, len(n.streams), len(short), len(name)) + body
            d += bytes(-len(d) % 8)
            for sha1, k in n.streams:
                k = k.encode('utf-16-le', 'surrogatepass')
                s = STREAM.pack(38 + len(k) + (2 if k else 0), 0, sha1, len(k)) + (k + b'\0\0' if k else b'')
                s = struct.pack('<Q', (len(s) + 7) // 8 * 8) + s[8:]
                d += s + bytes(-len(s) % 8)
            return d
        # the root and the end of its list, then folder after folder, as Windows does it: first all places are worked out
        order, places, queue = [], {}, [self.root]
        size += len(packed(self.root, 0)) + 8
        while queue:
            folder = queue.pop(0) if len(queue) < 64 else queue.pop()
            places[id(folder)] = size                                       # an empty folder has an empty list of its own
            order.append(folder)
            for c in folder.children:
                size += len(packed(c, 0))
                if c.children is not None:
                    queue.append(c)
            size += 8
        out += [packed(self.root, places.get(id(self.root), 0)), bytes(8)]
        for folder in order:
            out += [packed(c, places.get(id(c), 0)) for c in folder.children] + [bytes(8)]
        data = b''.join(out)
        assert len(data) == size
        return data


def described(m):
    """Everything about every file, for comparing two lists: path -> facts"""
    return {p: (n.attributes, m.security[n.security] if n.security >= 0 else None, n.times, n.sha1, n.tag, n.short, tuple(n.streams), n.extra, n.group) for p, n in m.walk()}


def library(wimlib):
    """libwim of the project, see https://wimlib.net/apidoc"""
    lib = ctypes.CDLL(str(next(Path(wimlib).rglob('libwim.so.15'))))
    lib.wimlib_get_error_string.restype = ctypes.c_wchar_p if os.name == 'nt' else ctypes.c_char_p
    lib.wimlib_free.restype = None
    return lib


def metadata_of(wimlib, path, index):
    """The file list of an image, uncompressed. wimlib writes a WIM for it that has only the list."""
    lib, source, target = library(wimlib), ctypes.c_void_p(), ctypes.c_void_p()

    def ok(code, what):
        assert code == 0, f'{what}: {lib.wimlib_get_error_string(code)}'
    ok(lib.wimlib_open_wim(os.fsencode(str(path)), 0, ctypes.byref(source)), 'open')
    try:
        ok(lib.wimlib_create_new_wim(0, ctypes.byref(target)), 'create')
        ok(lib.wimlib_reference_resources(target, (ctypes.c_void_p * 1)(source), 1, 0), 'reference')
        ok(lib.wimlib_export_image(source, index, target, None, None, 0), 'export')
        with tempfile.TemporaryDirectory(dir='/dev/shm', prefix='mocha-wim-') as tmp:
            out = Path(tmp) / 'list.wim'
            ok(lib.wimlib_write(target, os.fsencode(str(out)), -1, 0x200, 1), 'write')      # WIMLIB_WRITE_FLAG_SKIP_EXTERNAL_WIMS
            with open(out, 'rb') as f:
                table = resources(f)
                assert len(table) == 1 and table[0]['flags'] & 2, f'{len(table)} resources, only the list was wanted'
                f.seek(table[0]['at'])
                return f.read(table[0]['size'])
    finally:
        for w in (target, source):
            if w:
                lib.wimlib_free(w)


def resources(f):
    """The lookup table of a WIM: [dict(at, packed, size, flags, sha1)]"""
    f.seek(0)
    head = f.read(208)
    assert head[:8] == b'MSWIM\0\0\0', 'not a WIM'
    size, at, _ = struct.unpack_from('<QQQ', head, 48)
    f.seek(at)
    data, out = f.read(size & (1 << 56) - 1), []
    for i in range(0, len(data), 50):
        packed, where, real, _, _, sha1 = struct.unpack_from('<QQQHI20s', data, i)
        out.append(dict(at=where, packed=packed & (1 << 56) - 1, size=real, flags=packed >> 56, sha1=sha1))
    return out


def layout(blobs, metadata, name, guid):
    """[(what, bytes)] of a WIM without compression, one after the other: what is None for the parts made here, or the SHA-1 of a blob.
    blobs: {sha1: bytes}; how often each is used is counted in the list."""
    m = Metadata(metadata)
    used, files, folders = {}, 0, 0
    for _, n in m.walk():
        folders, files = folders + (n.children is not None), files + (n.children is None)
        for s in (n.sha1, *(s for s, _ in n.streams)):
            used[s] = used.get(s, 0) + 1
    parts, table, at = [], [], 208
    for sha1, data in blobs.items():
        assert hashlib.sha1(data).digest() == sha1 and used.get(sha1), 'a blob that nothing uses'
        pad = bytes(-at % 8)
        parts += [(None, pad)] if pad else []
        at += len(pad)
        parts.append((sha1, data))
        table.append(struct.pack('<QQQHI20s', len(data), at, len(data), 1, used[sha1], sha1))
        at += len(data)
    pad = bytes(-at % 8)
    at += len(pad)
    parts += [(None, pad), (None, metadata)]
    table.append(struct.pack('<QQQHI20s', len(metadata) | 2 << 56, at, len(metadata), 1, 1, hashlib.sha1(metadata).digest()))
    at += len(metadata)
    pad, table = bytes(-at % 8), b''.join(table)
    at += len(pad)
    size = sum(len(d) for d in blobs.values())
    # wimlib and Windows want at least the counts; HIGHPART and LOWPART are the two halves of a time: 2017-02-10
    xml = '\ufeff' + (f'<WIM><TOTALBYTES>{at + len(table)}</TOTALBYTES><IMAGE INDEX="1"><DIRCOUNT>{folders}</DIRCOUNT><FILECOUNT>{files}</FILECOUNT><TOTALBYTES>{size}</TOTALBYTES>'
                      f'<HARDLINKBYTES>0</HARDLINKBYTES><CREATIONTIME><HIGHPART>0x01D28300</HIGHPART><LOWPART>0x00000000</LOWPART></CREATIONTIME>'
                      f'<LASTMODIFICATIONTIME><HIGHPART>0x01D28300</HIGHPART><LOWPART>0x00000000</LOWPART></LASTMODIFICATIONTIME><NAME>{name}</NAME></IMAGE></WIM>')
    xml = xml.encode('utf-16-le')
    head = struct.pack('<8sIIII16sHHI', b'MSWIM\0\0\0', 208, 0x10d00, 0, 0, uuid.UUID(guid).bytes_le, 1, 1, 1)
    head += struct.pack('<QQQ', len(table) | 2 << 56, at, len(table)) + struct.pack('<QQQ', len(xml) | 2 << 56, at + len(table), len(xml))
    head = head.ljust(208, b'\0')
    return [(None, head), *parts, (None, pad), (None, table), (None, xml)]


def about(path):
    """The descriptions of the images in a WIM: [dict] of name, architecture, version, edition, language"""
    import xml.etree.ElementTree as ET
    with open(path, 'rb') as f:
        head = f.read(208)
        assert head[:8] == b'MSWIM\0\0\0', 'not a WIM'
        size, at, _ = struct.unpack_from('<QQQ', head, 72)
        f.seek(at)
        root = ET.fromstring(f.read(size & (1 << 56) - 1).decode('utf-16'))
    text = lambda i, p: (i.findtext(p) or '').strip()
    return [dict(index=int(i.get('INDEX')), name=text(i, 'NAME'), arch=text(i, 'WINDOWS/ARCH'), edition=text(i, 'WINDOWS/EDITIONID'), language=text(i, 'WINDOWS/LANGUAGES/DEFAULT'),
                 version='.'.join(text(i, 'WINDOWS/VERSION/' + k) for k in ('MAJOR', 'MINOR', 'BUILD', 'SPBUILD'))) for i in root.findall('IMAGE')]
