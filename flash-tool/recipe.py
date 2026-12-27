"""Recipes: a file as a list of pieces. A piece is [source, offset, length]: source "0" is zeros, "o" is our own store, everything else a file that the
user has. So what we publish has none of Microsoft's or Broadcom's bytes in it, and what comes out is to the bit the file that was tested here.
"""
import hashlib

WINDOW = 32


class Sources:
    """name -> bytes, and where each window of 32 bytes stands (many files begin alike, so up to MANY places are kept). stride: only places that
    are multiples of it are known"""
    MANY = 400

    def __init__(self, files, stride=8):
        self.files, self.index = files, {}
        for name, data in files.items():
            step = stride if len(data) < 64 << 20 else 512
            for at in range(0, len(data) - WINDOW + 1, step):
                k = data[at:at + WINDOW]
                if k.count(k[:1]) < WINDOW:
                    places = self.index.setdefault(k, [])
                    if len(places) < self.MANY and (at == 0 or len(places) < 8):
                        places.append((name, at))


def same(a, i, b, j):
    """how many bytes are equal from a[i] and b[j] on"""
    n, step, most = 0, 64, min(len(a) - i, len(b) - j)
    while n < most:
        k = min(step, most - n)
        if a[i + n:i + n + k] == b[j + n:j + n + k]:
            n, step = n + k, min(step * 2, 1 << 20)
        elif k == 1:
            break
        else:
            step = max(k // 8, 1)
    return n


def same_before(a, i, b, j, most):
    n = 0
    while n < most and n < j and a[i - n - 1] == b[j - n - 1]:
        n += 1
    return n


def cover(data, sources, step=8, near=None):
    """[[source or None, offset, length]]: None is what stands in no source. near: a source in which the same place is looked at first (a changed hive)."""
    out, at, end, free = [], 0, len(data), 0

    def add(source, where, n):
        if n and out and out[-1][0] == source and (source == '0' or out[-1][1] + out[-1][2] == where):
            out[-1][2] += n
        elif n:
            out.append([source, 0 if source == '0' else where, n])
    base = sources.files.get(near)
    while at < end:
        n = 0
        if data[at:at + WINDOW].count(0) == min(WINDOW, end - at):
            n = WINDOW
            while data[at + n:at + n + 65536].count(0) == 65536:
                n += 65536
            while at + n < end and data[at + n] == 0:
                n += 1
            n, hit = min(n, end - at), ('0', 0)
            if at + n < end:                                            # what comes next may begin with zeros itself, and it is known by its beginning
                n -= (at + n) % step
        else:
            if base is not None and data[at:at + WINDOW] == base[at:at + WINDOW]:
                hits = [(near, at)]
            else:
                hits = sources.index.get(data[at:at + WINDOW], ())
            n, hit = max(((same(data, at, sources.files[name], where), (name, where)) for name, where in hits), default=(0, None), key=lambda x: x[0])
        if not hit or n < min(WINDOW, end - at):
            at += step
            continue
        back = 0 if hit[0] == '0' else same_before(data, at, sources.files[hit[0]], hit[1], at - free)
        add(None, free, at - back - free)
        add(hit[0], hit[1] - back, n + back)
        at += n
        free = at
        if at % step and at < end:                                      # go on at the next multiple; what is skipped is looked at from there backwards
            at += step - at % step
    add(None, free, end - free)
    return out


class Store:
    """Our own bytes, one after the other; what is there already is not taken twice."""

    def __init__(self):
        self.data, self.known = bytearray(), {}

    def add(self, piece):
        k = hashlib.sha256(piece).digest()
        if k not in self.known:
            if len(piece) >= 1 << 16:                                   # begins at a multiple of 8, or nothing would find it again (cover: step)
                self.data += bytes(-len(self.data) % 8)
            self.known[k] = len(self.data)
            self.data += piece
        return self.known[k]


def finish(data, pieces, store):
    return [['o', store.add(bytes(data[at_of:at_of + n])), n] if source is None else [source, where, n]
            for (source, where, n), at_of in zip(pieces, starts(pieces))]


def starts(pieces):
    at, out = 0, []
    for _, _, n in pieces:
        out.append(at)
        at += n
    return out


def make(pieces, files):
    """The other direction, for checks here; the tool has its own."""
    return b''.join(bytes(n) if s == '0' else files[s][at:at + n] for s, at, n in pieces)
