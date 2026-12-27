#!/usr/bin/python3
"""生成 src/cpu/fpu_tables.h：超越函数用的系数表。全部用整数定点现算，不依赖外部库。"""
from fractions import Fraction as Fr
from pathlib import Path

B = 420                                     # 计算精度（位）
ONE = 1 << B


def fx(v):                                  # 分数 -> 定点
    v = Fr(v)
    return (v.numerator << B) // v.denominator


def atanh_series(x):                        # x 为分数，|x| 较小
    t, s, k, x2 = fx(x), 0, 1, Fr(x) ** 2
    while t:
        s += t // k
        t = t * x2.numerator // x2.denominator
        k += 2
    return s


def ln(v):                                  # v 为正分数，约化到 [1, 2)
    v, k = Fr(v), 0
    while v >= 2:
        v /= 2
        k += 1
    while v < 1:
        v *= 2
        k -= 1
    return 2 * atanh_series((v - 1) / (v + 1)) + k * LN2


LN2 = 2 * atanh_series(Fr(1, 3))


def atan(x):                                # 欧拉级数，0 <= x <= 1 时每项至少减半
    x = Fr(x)
    r = x * x / (1 + x * x)
    t, s, n = fx(x / (1 + x * x)), 0, 0
    while t:
        s += t
        n += 1
        t = t * r.numerator * 2 * n // (r.denominator * (2 * n + 1))
    return s


def exp(a):                                 # a 为定点数
    if a < 0:
        return ONE * ONE // exp(-a)
    t, s, n = ONE, 0, 0
    while t:
        s += t
        n += 1
        t = (t * a >> B) // n
    return s


PI = 4 * (4 * atan(Fr(1, 5)) - atan(Fr(1, 239)))
assert str(PI * 10 ** 30 >> B) == '3141592653589793238462643383279'
assert str(LN2 * 10 ** 30 >> B) == '693147180559945309417232121458'


def q64(v):                                 # v 为定点数，输出 Q0.64
    n = (v + (1 << B - 65)) >> B - 64
    assert 0 <= n < 1 << 64
    return f'0x{n:016x}ull'


def q128(v, frac):
    n = (v + (1 << B - frac - 1)) >> B - frac if B > frac else v << frac - B
    assert 0 <= n < 1 << 128
    return f'{{ 0x{n >> 64:016x}ull, 0x{n & (1 << 64) - 1:016x}ull }}'


def fact(n):
    return 1 if n < 2 else n * fact(n - 1)


out = ['/* 由 tools/gen_fpu_tables.py 生成，不要手改。 */',
       'typedef struct { u64 hi, lo; } q128;', '']


def table(name, items, kind='u64', note=''):
    out.append(f'/* {note} */')
    out.append(f'static const {kind} {name}[{len(items)}] = {{')
    out.extend('    ' + x + ',' for x in items)
    out.extend(['};', ''])


ln2pow = [ONE]
for _ in range(20):
    ln2pow.append(ln2pow[-1] * LN2 >> B)
table('sin_c', [q64(fx(Fr(1, fact(2 * k + 3)))) for k in range(10)], note='1/3!, 1/5!, ...（Q0.64）')
table('cos_c', [q64(fx(Fr(1, fact(2 * k + 2)))) for k in range(10)], note='1/2!, 1/4!, ...（Q0.64）')
table('odd_c', [q64(fx(Fr(1, 2 * k + 3))) for k in range(16)], note='1/3, 1/5, ...（Q0.64），atan 和 atanh 共用')
table('atan_t', [q128(atan(Fr(k, 32)), 126) for k in range(33)], 'q128', 'atan(k/32)，Q2.126')
table('exp_c', [q64(ln2pow[k + 1] // fact(k + 1)) for k in range(14)], note='ln2^(k+1)/(k+1)!（Q0.64）')
table('exp_t', [q128(exp(k * LN2 // 16), 126) for k in range(-16, 17)], 'q128', '2^(k/16)，k = -16..16，Q2.126')
table('log_t', [q128(abs(ln(1 + Fr(j, 32))) * ONE // LN2, 112) for j in range(-8, 17)], 'q128', '|log2(1+j/32)|，j = -8..16，Q16.112')
out.append(f'static const q128 pi_q126 = {q128(PI, 126)}, pi2_q126 = {q128(PI // 2, 126)};')
out.append(f'static const q128 two_over_ln2 = {q128(2 * ONE * ONE // LN2 // 4, 128)}, ln2_q128 = {q128(LN2, 128)};   /* 2/ln2 / 4 和 ln2，Q0.128 */')
out.append('/* 常数：64 位尾数的截断值、指数，以及四舍五入时是否进一 */')
L10 = ln(10)
for name, v in (('L2T', L10 * ONE // LN2), ('L2E', ONE * ONE // LN2), ('PI', PI), ('LG2', LN2 * ONE // L10), ('LN2', LN2)):
    e = v.bit_length() - 1 - B
    t = v >> B + e - 63
    out.append(f'#define FC_{name} 0x{t:016x}ull, {16383 + e}, {v >> B + e - 64 & 1}')
Path(__file__).resolve().parents[1].joinpath('src/cpu/fpu_tables.h').write_text('\n'.join(out) + '\n')
print('写好了', len(out), '行')
