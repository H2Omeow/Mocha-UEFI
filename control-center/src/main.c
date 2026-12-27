/* The window: its own title bar, finger, mouse and keys, and the picture that ui.c paints. */
#include "win.h"
#include "model.h"
#include "data.h"

H window;
static H memory_dc, bitmap;
static int ready, moving;
static const W class_name[] = L"MochaControlCenter";

void *memset(void *d, int c, UP n);

void present(int x0, int y0, int x1, int y1) {
	H dc = GetDC(window);
	BitBlt(dc, x0, y0, x1 - x0, y1 - y0, memory_dc, x0, y0, 0xcc0020);
	ReleaseDC(window, dc);
}
static void new_size(void) {
	RECT c;
	BMIH h = {.size = sizeof(h), .planes = 1, .bits = 32};
	H old = bitmap, b;
	void *bits = 0;
	GetClientRect(window, &c);
	if (c.right < 64 || c.bottom < 64 || (c.right == canvas.w && c.bottom == canvas.h && bitmap))
		return;
	h.w = c.right;
	h.h = -c.bottom;
	if (!memory_dc)
		memory_dc = CreateCompatibleDC(0);
	b = CreateDIBSection(memory_dc, &h, 0, &bits, 0, 0);
	if (!b)
		return;
	SelectObject(memory_dc, b);
	if (old)
		DeleteObject(old);
	bitmap = b;
	canvas.px = bits;
	canvas.w = c.right;
	canvas.h = c.bottom;
	maximised = IsZoomed(window);
	ui_size(c.right, c.bottom);
	ui_update(1);
}
static int dpi(void) {
	H dc = GetDC(0);
	int d = GetDeviceCaps(dc, 88);
	ReleaseDC(0, dc);
	return d > 0 ? d : 96;
}
static void work_area(RECT *all, RECT *work) {
	MONITOR i = {.size = sizeof(i)};
	GetMonitorInfoW(MonitorFromWindow(window, 2), &i);
	*all = i.all;
	*work = i.work;
}
static void stay_inside(H w) {                                  /* the screen may have become smaller than the window */
	RECT all, work, r;
	int x, y, wide, high;
	work_area(&all, &work);
	GetWindowRect(w, &r);
	wide = r.right - r.left < work.right - work.left ? r.right - r.left : work.right - work.left;
	high = r.bottom - r.top < work.bottom - work.top ? r.bottom - r.top : work.bottom - work.top;
	x = r.left < work.left ? work.left : r.left + wide > work.right ? work.right - wide : r.left;
	y = r.top < work.top ? work.top : r.top + high > work.bottom ? work.bottom - high : r.top;
	if (x != r.left || y != r.top || wide != r.right - r.left || high != r.bottom - r.top)
		SetWindowPos(w, 0, x, y, wide, high, 0x14);
}
static void fit_again(H w) {                                    /* a maximised window that did not follow the screen: Windows does this itself, as a rule */
	RECT all, work;
	if (!IsZoomed(w) || IsIconic(w))
		return;
	work_area(&all, &work);
	if (canvas.w != work.right - work.left || canvas.h != work.bottom - work.top)
		SetWindowPos(w, 0, work.left, work.top, work.right - work.left, work.bottom - work.top, 0x34);
}
static int client_x(LP lp) { return (short)lp; }
static int client_y(LP lp) { return (short)(lp >> 16); }

static LP proc(H w, u32 msg, UP wp, LP lp) {
	static int letting_go;
	RECT all, work, r;
	POINT p;
	PAINT s;
	switch (msg) {
	case 0x83:                                              /* WM_NCCALCSIZE: the whole window is ours */
		if (!wp)
			break;
		if (IsZoomed(w)) {                              /* a maximised window hangs over the edges of the screen */
			window = w;
			work_area(&all, &work);
			*(RECT *)lp = work;
		}
		return 0;
	case 0x24: {                                            /* WM_GETMINMAXINFO */
		MINMAX *m1 = (MINMAX *)lp;
		int d = dpi();
		work_area(&all, &work);                         /* never larger than a small screen has room for */
		m1->min_track.x = 480 * d / 96 < work.right - work.left ? 480 * d / 96 : work.right - work.left;
		m1->min_track.y = 360 * d / 96 < work.bottom - work.top ? 360 * d / 96 : work.bottom - work.top;
		return 0;
	}
	case 0x84: {                                            /* WM_NCHITTEST */
		int e = 7 * dpi() / 96, x = client_x(lp), y = client_y(lp), side;
		GetWindowRect(w, &r);
		if (!IsZoomed(w)) {                             /* the borders resize it */
			side = (x < r.left + e ? 1 : x >= r.right - e ? 2 : 0) + (y < r.top + e ? 3 : y >= r.bottom - e ? 6 : 0);
			if (side)
				return 9 + side;                /* HTLEFT .. HTBOTTOMRIGHT, in that order */
		}
		p.x = x;
		p.y = y;
		ScreenToClient(w, &p);
		return ui_place(p.x, p.y) == 1 ? 2 : 1;         /* HTCAPTION, HTCLIENT */
	}
	case 0x86:                                              /* WM_NCACTIVATE: no old-style border */
		return DefWindowProcW(w, msg, wp, -1);
	case 0x14: return 1;
	case 0x0f:
		BeginPaint(w, &s);
		BitBlt(s.dc, s.paint.left, s.paint.top, s.paint.right - s.paint.left, s.paint.bottom - s.paint.top, memory_dc, s.paint.left, s.paint.top, 0xcc0020);
		EndPaint(w, &s);
		return 0;
	case 0x05:
		if (ready && wp != 1) {
			maximised = wp == 2;
			new_size();
			ui_update(0);
		}
		data_pace(wp == 1);
		return 0;
	case 0x7e: case 0x2e0:                                  /* the screen turned, or its size or its scale changed */
		data_ask(ASK_SLOW);
		if (msg == 0x2e0 && !IsZoomed(w)) {
			const RECT *q = (const RECT *)lp;
			SetWindowPos(w, 0, q->left, q->top, q->right - q->left, q->bottom - q->top, 0x14);
		}
		if (ready && !IsZoomed(w) && !IsIconic(w)) stay_inside(w);
		return 0;
	case 0x219: data_ask(ASK_DRIVERS); return 1;            /* a device came or went */
	case 0x200:
		if (!moving) {
			TRACK t = {sizeof(t), 2, w, 0};
			moving = TrackMouseEvent(&t);
		}
		ui_pointer(P_MOVE, client_x(lp), client_y(lp));
		return 0;
	case 0x2a3:
		moving = 0;
		ui_pointer(P_LEAVE, 0, 0);
		return 0;
	case 0x201: case 0x203:
		SetCapture(w);
		ui_pointer(P_DOWN, client_x(lp), client_y(lp));
		return 0;
	case 0x202:
		letting_go = 1;                                 /* 0x215 comes from inside ReleaseCapture: it is no interruption */
		ReleaseCapture();
		letting_go = 0;
		ui_pointer(P_UP, client_x(lp), client_y(lp));
		return 0;
	case 0x215:
		if (!letting_go) ui_pointer(P_LEAVE, 0, 0);
		return 0;
	case 0x245: case 0x246: case 0x247:                     /* a finger: WM_POINTERUPDATE, DOWN, UP; handled here, so no mouse messages follow */
		if (!(wp >> 16 & 0x2000))                       /* only the first finger */
			return 0;
		p.x = client_x(lp);
		p.y = client_y(lp);
		ScreenToClient(w, &p);
		if (msg != 0x245 || (wp >> 16 & 4 /* in contact */))
			ui_pointer(msg == 0x245 ? P_MOVE : msg == 0x246 ? P_DOWN : P_UP, p.x, p.y);
		if (msg == 0x247)
			ui_pointer(P_LEAVE, 0, 0);
		return 0;
	case 0x24a: case 0x24c: ui_pointer(P_LEAVE, 0, 0); return 0;    /* the finger left the screen's edge, or was taken away */
	case 0x20a: ui_wheel((short)(wp >> 16) * dpi() / 96); return 0;
	case 0x100:
		switch (wp) {
		case 0x1b: case 0x08: case 0xa6: ui_key(K_BACK); return 0;      /* Esc, Backspace, the tablet's back key */
		case 0x26: ui_key(K_UP); return 0;
		case 0x28: ui_key(K_DOWN); return 0;
		case 0x21: ui_wheel(400); return 0;
		case 0x22: ui_wheel(-400); return 0;
		case 0x74: data_ask(ASK_ALL); return 0;
		}
		if (wp >= '1' && wp <= '6') ui_key((int)wp - '0');
		return 0;
	case 0x319:                                             /* WM_APPCOMMAND: the back key, when Windows sends it this way */
		if ((lp >> 16 & 0xfff) == 1) {
			ui_key(K_BACK);
			return 1;
		}
		break;
	case 0x113:
		if (wp == 1) {
			fit_again(w);
			ui_tick();
			act_tick();
		}
		return 0;
	case WM_NEWS:                                           /* data.c has read something */
		if (data_take())
			ui_update(0);
		return 0;
	case WM_DONE: act_done((int)wp, (int)lp); return 0;     /* act.c: something that took a while is over */
	case 0x10: act_leave(); DestroyWindow(w); return 0;
	case 0x02: PostQuitMessage(0); return 0;
	}
	return DefWindowProcW(w, msg, wp, lp);
}

void start(void) {
	WNDCLASS c = {.size = sizeof(c)};
	MARGINS edge = {0, 0, 0, 1};
	RECT a = {0, 0, 1280, 720};
	MSG q;
	BOOL (*aware)(H) = (BOOL(*)(H))entry(L"user32.dll", "SetProcessDpiAwarenessContext");
	int width_px, height_px, d, full, code;
	if (aware) aware((H)(LP)-2);                            /* pixels are pixels */
	if ((code = act_command(GetCommandLineW())) >= 0)       /* started by ourselves as administrator for one job */
		ExitProcess((u32)code);
	CreateMutexW(0, 0, class_name);
	if (GetLastError() == 183) {                            /* it is open already: bring it to the front */
		H other = FindWindowW(class_name, 0);
		if (other) {
			ShowWindow(other, IsIconic(other) ? 9 : 5);
			SetForegroundWindow(other);
			ExitProcess(0);
		}
	}
	c.style = 0;
	c.proc = proc;
	c.inst = GetModuleHandleW(0);
	c.cursor = LoadCursorW(0, (const W *)32512);
	c.icon = LoadImageW(c.inst, (const W *)1, 1, GetSystemMetrics(11), GetSystemMetrics(12), 0);
	c.small = LoadImageW(c.inst, (const W *)1, 1, GetSystemMetrics(49), GetSystemMetrics(50), 0);
	c.name = class_name;
	RegisterClassExW(&c);
	SystemParametersInfoW(0x30, 0, &a, 0);
	d = dpi();
	width_px = 1280 * d / 96;
	height_px = 720 * d / 96;
	settings_load();
	full = m.start_full || width_px > a.right - a.left || height_px > a.bottom - a.top;
	if (width_px > (a.right - a.left) * 9 / 10) width_px = (a.right - a.left) * 9 / 10;
	if (height_px > (a.bottom - a.top) * 9 / 10) height_px = (a.bottom - a.top) * 9 / 10;
	window = CreateWindowExW(0, class_name, L"Mocha Control Center", 0x00cf0000, (a.left + a.right - width_px) / 2, (a.top + a.bottom - height_px) / 2, width_px,
				 height_px, 0, 0, c.inst, 0);
	if (!window)
		ExitProcess(1);
	{
		int (*extend)(H, const MARGINS *) = (int(*)(H, const MARGINS *))entry(L"dwmapi.dll", "DwmExtendFrameIntoClientArea");
		if (extend) extend(window, &edge);              /* keeps the shadow around a window without a frame */
	}
	SetWindowPos(window, 0, 0, 0, 0, 0, 0x37);              /* asks WM_NCCALCSIZE again */
	data_first();
	ready = 1;
	ShowWindow(window, full ? 3 : 5);
	new_size();
	SetForegroundWindow(window);
	SetTimer(window, 1, 1000, 0);
	data_start();
	while (GetMessageW(&q, 0, 0, 0) > 0) {
		TranslateMessage(&q);
		DispatchMessageW(&q);
	}
	ExitProcess(0);
}
