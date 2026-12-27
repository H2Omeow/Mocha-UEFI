"""Reader for package resource index files (.pri, "mrm_pri2" and older). Every length and marker is checked."""
import struct
from pathlib import Path

VALUE = {0: 'string', 1: 'path', 2: 'embedded', 3: 'ascii', 4: 'utf8', 5: 'asciipath', 6: 'utf8path'}
QUAL = {0: 'Language', 1: 'Contrast', 2: 'Scale', 3: 'HomeRegion', 4: 'TargetSize', 5: 'LayoutDirection', 6: 'Theme', 7: 'AlternateForm', 8: 'DXFeatureLevel', 9: 'Configuration', 10: 'DeviceFamily', 11: 'Custom'}


class Bad(ValueError): pass


class R:
    def __init__(self, d, o=0): self.d, self.o = d, o
    def get(self, f):
        v = struct.unpack_from('<' + f, self.d, self.o); self.o += struct.calcsize('<' + f)
        return v if len(v) > 1 else v[0]
    def raw(self, n):
        if self.o + n > len(self.d): raise Bad('short')
        v = self.d[self.o:self.o + n]; self.o += n; return v
    def wsz(self):
        e = self.o
        while self.d[e:e + 2] != b'\0\0':
            e += 2
            if e >= len(self.d): raise Bad('no end of string')
        v = self.d[self.o:e].decode('utf-16le'); self.o = e + 2; return v


class PRI:
    def __init__(self, d):
        self.d = d; r = R(d); self.magic = r.raw(8)
        if not self.magic.startswith(b'mrm_pri'): raise Bad('magic')
        a, b, total, toc, start, n, ffff, zero = r.get('HHIIIHHI')
        if total != len(d) or d[-8:] != self.magic or struct.unpack_from('<II', d, len(d) - 16) != (0xDEFFFADE, total): raise Bad('size or end mark')
        self.head = (a, b, ffff, zero, toc, start); self.sections = []
        for i in range(n):
            t = R(d, toc + 32 * i); name = t.raw(16); fl, sfl, q, off, ln = t.get('HHIII'); s = R(d, start + off)
            if s.raw(16) != name: raise Bad('section name')
            q2, f2, sf2, ln2, z = s.get('IHHII')
            if (q2, f2, sf2, ln2, z) != (q, fl, sfl, ln, 0) or struct.unpack_from('<II', d, start + off + ln - 8) != (0xDEF5FADE, ln): raise Bad('section frame')
            self.sections.append(dict(name=name.rstrip(b' \0').decode(), id=name, flags=fl, sflags=sfl, qual=q, off=start + off, len=ln, body=d[start + off + 32:start + off + ln - 8]))
        self.desc = self.schemas = None
        for s in self.sections:
            if s['name'] == '[mrm_pridescex]':
                r = R(s['body']); fl, inc, z, nh, nd, nm, prim, nr, ni, z2 = r.get('10H'); take = lambda k: [r.get('H') for _ in range(k)]
                self.desc = dict(flags=fl, filelist=inc, primary=prim, schema=take(nh), decision=take(nd), map=take(nm), files=take(nr), data=take(ni))
        if not self.desc: raise Bad('no descriptor')

    def schema(self, i):
        s = self.sections[i]; r = R(s['body'])
        if not s['body']: return None
        ex = s['name'] == '[mrm_hschemaex]'; one, ul, nl, z = r.get('4H'); kind = r.raw(16) if ex else b'[def_hnames]'
        ver = r.get('HHIIII'); uniq, name = r.wsz(), r.wsz()
        if len(uniq) != ul - 1 or len(name) != nl - 1: raise Bad('schema name')
        z1, maxpath, z2, total, scopes, items, ulen, unk = r.get('HHHIIIII')
        if kind.startswith(b'[def_hnamesx]'): r.get('I')
        if total != scopes + items or (scopes, items) != ver[4:]: raise Bad('schema counts')
        ent = [r.get('HHHBBHH') for _ in range(total)]; sx = [r.get('HHHH') for _ in range(scopes)]; props = [r.get('H') for _ in range(items)]
        ub = r.o; ab = ub + 2 * ulen; self_names, d = [], s['body']
        for parent, plen, first, nlen, fl, noff, idx in ent:
            o = noff | (fl & 0xf) << 16
            self_names.append(d[ab + o:ab + o + nlen].decode('ascii') if fl & 0x20 else d[ub + 2 * o:ub + 2 * o + 2 * nlen].decode('utf-16le'))
        parents, lengths = [e[0] for e in ent], []

        def path(k):
            out = []; seen = 0; start = k
            while True:
                out.append(self_names[k])
                p = parents[k]
                if p == 0xffff or p == k: break
                if not ent[p][4] & 0x10: raise Bad('parent is no scope')
                k = p; seen += 1
                if seen > 64: raise Bad('loop')
            s = '/'.join(x for x in reversed(out) if x)
            if len(s) != ent[start][1]: lengths.append((s, ent[start][1]))
            return s
        items_ = {e[6]: path(k) for k, e in enumerate(ent) if not e[4] & 0x10}
        return dict(lengths=lengths, major=ver[0], minor=ver[1], z=ver[2], checksum=ver[3], scopes=scopes, items=items_, unique=uniq, name=name, count=items)

    def decisions(self, i):
        r = R(self.sections[i]['body']); ndq, nq, nqs, nd, nidx, dl = r.get('6H')
        dec = [r.get('HH') for _ in range(nd)]; qs = [r.get('HH') for _ in range(nqs)]; q = [r.get('HHHH') for _ in range(nq)]; dq = [r.get('HHHHI') for _ in range(ndq)]
        idx = [r.get('H') for _ in range(nidx)]; o = r.o; b = self.sections[i]['body']
        val = lambda v: R(b, o + 2 * v).wsz()
        quals = [(QUAL.get(dq[a][1], dq[a][1]), val(dq[a][4]), p, f) for a, p, f, _ in q]
        sets = [[quals[idx[a + k]] for k in range(n)] for a, n in qs]
        return [[sets[idx[a + k]] for k in range(n)] for a, n in dec]

    def map(self, i):
        s = self.sections[i]; b = s['body']; r = R(b); el, en, sch, rl, dcs, nt, n1, n2, n3, nc, dl, lt = r.get('8H4I'); r.raw(el); ref = r.raw(rl); out = {}
        info = None
        if ref:
            q = R(ref); v = q.get('HHIIII'); sl, z, u1, u2 = q.get('HHII'); info = dict(major=v[0], minor=v[1], checksum=v[3], scopes=v[4], items=v[5], u=(u1, u2), unique=q.wsz())
        types = [r.get('II') for _ in range(nt)]; g1 = [r.get('HH') for _ in range(n1)]; g2 = [r.get('HH') for _ in range(n2)]; it = [r.get('HH') for _ in range(n3)]; big = r.raw(lt)
        if big:
            q = R(big); a, c, e = q.get('III'); g1 += [q.get('II') for _ in range(a)]; g2 += [q.get('II') for _ in range(c)]; it += [q.get('II') for _ in range(e)]
        cand = []
        for _ in range(nc):
            t = b[r.o]
            if t == 1: _, vt, src, di, ds = r.get('BBHHH'); cand.append((1, types[vt][1], src, di, ds))
            elif t == 0: _, vt, ln, so = r.get('BBHI'); cand.append((0, types[vt][1], ln, so, None))
            else: raise Bad('candidate type')
        base = r.o; dec = self.decisions(dcs)
        for first, g in g1:
            size, fi = g2[g] if g < len(g2) else (1, g - len(g2))
            for k in range(size):
                d, c = it[fi + k]; out[first + k] = [(qs, *cand[c + j]) for j, qs in enumerate(dec[d])]
        return dict(ref=info, schema=sch, decision=dcs, items=out, inline=b[base:], types=types, large=len(big), section=i)

    def data(self, i):
        r = R(self.sections[i]['body']); z, ns, nb, tl = r.get('IHHI'); st = [r.get('HH') for _ in range(ns)]; bl = [r.get('II') for _ in range(nb)]; o = r.o; b = self.sections[i]['body']
        return [b[o + a:o + a + n] for a, n in st] + [b[o + a:o + a + n] for a, n in bl]

    def values(self, m):
        """{item index: [(qualifiers, type, text or bytes)]}"""
        cache = {}; out = {}
        for k, cs in m['items'].items():
            row = []
            for qs, t, vt, a, b, c in cs:
                if t == 1:
                    if a: row.append((qs, VALUE.get(vt, vt), ('file', a))); continue
                    raw = cache.setdefault(c, self.data(c) if c not in cache else None)[b]
                else: raw = m['inline'][b:b + a]
                v = VALUE.get(vt, vt)
                row.append((qs, v, raw.decode('utf-16le').rstrip('\0') if v in ('string', 'path') else raw.decode('utf-8').rstrip('\0') if v in ('utf8', 'utf8path', 'ascii', 'asciipath') else raw))
            out[k] = row
        return out
