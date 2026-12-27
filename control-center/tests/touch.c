/* A finger for the running program: touch.exe X Y [X2 Y2] taps at, or drags between, places of its window in pixels (Wine has no touch screen).
 * Sends what Windows sends: WM_POINTERDOWN, WM_POINTERUPDATE, WM_POINTERUP. */
#include "../src/win.h"
static int value(const W **s) { int n = 0; while (**s == ' ') ++*s; while (**s >= '0' && **s <= '9') n = n * 10 + *(*s)++ - '0'; return n; }
static void send(H w, u32 msg, int x, int y, u32 flags) {
	POINT p = {x, y}, zero = {0, 0};
	ScreenToClient(w, &zero);
	p.x -= zero.x;
	p.y -= zero.y;
	PostMessageW(w, msg, (UP)(7 | (flags | 0x2000) << 16), (LP)((p.y & 0xffff) << 16 | (p.x & 0xffff)));
}
void start(void) {
	const W *a = GetCommandLineW();
	H w = FindWindowW(L"MochaControlCenter", 0);
	int x, y, x2, y2, i;
	if (*a == '"') { for (++a; *a && *a != '"'; ++a) {} if (*a) ++a; } else while (*a && *a != ' ') ++a;
	x = value(&a); y = value(&a); x2 = value(&a); y2 = value(&a);
	if (!w) ExitProcess(1);
	send(w, 0x246, x, y, 0x17);
	for (i = 1; x2 && i <= 8; ++i) { Sleep(20); send(w, 0x245, x + (x2 - x) * i / 8, y + (y2 - y) * i / 8, 0x16); }
	Sleep(40);
	send(w, 0x247, x2 ? x2 : x, x2 ? y2 : y, 0);
	ExitProcess(0);
}
