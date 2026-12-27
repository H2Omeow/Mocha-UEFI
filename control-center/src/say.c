#include "model.h"
static W *number(W *p, W *end, u32 n, int digits, u32 base) {
	W d[12];
	int i = 0;
	do d[i++] = (W)(n % base < 10 ? '0' + n % base : 'A' - 10 + n % base); while (n /= base);
	while (i < digits) d[i++] = '0';
	while (i && p < end) *p++ = d[--i];
	return p;
}
int say(W *out, int max, const W *f, ...) {
	__builtin_va_list v;
	W *p = out, *end = out + max - 1;
	__builtin_va_start(v, f);
	for (; *f && p < end; ++f) {
		int digits = 0, point = 0;
		if (*f != '%') { *p++ = *f; continue; }
		++f;
		if (*f == '0') { digits = f[1] - '0'; f += 2; }
		if (*f == '.') { point = f[1] - '0'; f += 2; }
		if (*f == 'd') {
			int n = __builtin_va_arg(v, int);
			if (n < 0 && p < end) { *p++ = '-'; n = -n; }
			p = number(p, end, (u32)n, digits, 10);
		} else if (*f == 'x')
			p = number(p, end, __builtin_va_arg(v, u32), digits, 16);
		else if (*f == 'f') {
			double x = __builtin_va_arg(v, double);
			u32 one = point == 0 ? 1 : point == 1 ? 10 : 100, n;
			if (x < 0) { if (p < end) *p++ = '-'; x = -x; }
			n = (u32)(x * (double)one + 0.5);
			p = number(p, end, n / one, 0, 10);
			if (point && p < end) { *p++ = '.'; p = number(p, end, n % one, point, 10); }
		} else if (*f == 's') {
			const W *s = __builtin_va_arg(v, const W *);
			while (s && *s && p < end) *p++ = *s++;
		} else
			*p++ = *f;
	}
	__builtin_va_end(v);
	*p = 0;
	return (int)(p - out);
}
