/* 64-bit division and conversions between 64-bit numbers and floating point: ARM Windows programs bring their own. */
#include "draw.h"
#ifndef _WIN64
u64 rt_udivmod64(u64 n, u64 v, u64 *rest) {
	u64 q = 0, r = 0;
	int i;
	if (!(n >> 32) && !(v >> 32) && v) {
		*rest = (u32)n % (u32)v;
		return (u32)n / (u32)v;
	}
	for (i = v ? 63 : -1; i >= 0; --i) {
		r = r << 1 | (n >> i & 1);
		if (r >= v) {
			r -= v;
			q |= 1ull << i;
		}
	}
	*rest = r;
	return q;
}
i64 rt_sdivmod64(i64 n, i64 v, i64 *rest) {
	u64 r, q = rt_udivmod64(n < 0 ? -(u64)n : (u64)n, v < 0 ? -(u64)v : (u64)v, &r);
	*rest = n < 0 ? -(i64)r : (i64)r;
	return (n < 0) != (v < 0) ? -(i64)q : (i64)q;
}
double __u64tod(u64 v) { return (double)(u32)(v >> 32) * 4294967296.0 + (double)(u32)v; }
double __i64tod(i64 v) { return (double)(int)(v >> 32) * 4294967296.0 + (double)(u32)v; }
float __u64tos(u64 v) { return (float)__u64tod(v); }
float __i64tos(i64 v) { return (float)__i64tod(v); }
u64 __dtou64(double v) {
	u32 h = (u32)(v / 4294967296.0);
	return (u64)h << 32 | (u32)(v - (double)h * 4294967296.0);
}
i64 __dtoi64(double v) { return v < 0 ? -(i64)__dtou64(-v) : (i64)__dtou64(v); }
u64 __stou64(float v) { return __dtou64((double)v); }
i64 __stoi64(float v) { return __dtoi64((double)v); }
#endif
