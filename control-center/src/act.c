/* What a tap does. Only Windows' own settings interfaces; nothing here weakens a protection of Windows, and jobs that need an
 * administrator run in a second, short-lived start of this program after Windows has asked the user. */
#include "data.h"

extern H window;
const W class_run[] = L"Mocha Control Center";

/* ---- power plan and display time ------------------------------------------------------------------------------------ */

static const GUID plan[3] = {
	{0xa1841308, 0x3541, 0x4fab, {0xbc, 0x81, 0xf7, 0x15, 0x56, 0xf2, 0x0b, 0x4a}}, {0x381b4222, 0xf694, 0x41f0, {0x96, 0x85, 0xff, 0x5b, 0xb2, 0x60, 0xdf, 0x2e}},
	{0x8c5e7fda, 0xe8bf, 0x4a96, {0x9a, 0x85, 0xa6, 0xe2, 0x3a, 0x8c, 0x63, 0x5c}},
};
static const GUID video = {0x7516b95f, 0xf776, 0x4464, {0x8c, 0x53, 0x06, 0x16, 0x7f, 0x40, 0xcc, 0x99}};
static const GUID video_off = {0x3c0bc021, 0xc8a8, 0x4e07, {0xa9, 0x73, 0x6b, 0x14, 0xcb, 0xcb, 0x2b, 0x7e}};
static int same_guid(const GUID *a, const GUID *b) {
	const u32 *x = (const u32 *)a, *y = (const u32 *)b;
	return x[0] == y[0] && x[1] == y[1] && x[2] == y[2] && x[3] == y[3];
}
int read_plan(int *plans) {
	GUID *now = 0;
	int i, r = NONE;
	*plans = 0;
	for (i = 0; i < 3; ++i) {
		u8 name[512];
		u32 n = sizeof(name);
		if (!PowerReadFriendlyName(0, plan + i, 0, 0, name, &n)) *plans |= 1 << i;
	}
	if (PowerGetActiveScheme(0, &now) || !now)
		return NONE;
	for (i = 0; i < 3; ++i)
		if (same_guid(now, plan + i)) r = i;
	return r;                                               /* 16 bytes stay with the process heap; asked for a few times only */
}
int set_plan(int i) { return PowerSetActiveScheme(0, plan + i) == 0; }
int read_off(void) {                                            /* on battery and on the mains the program sets both; it shows the one in use */
	GUID *now = 0;
	u32 s = 0;
	if (PowerGetActiveScheme(0, &now) || !now || (m.mains ? PowerReadACValueIndex(0, now, &video, &video_off, &s) : PowerReadDCValueIndex(0, now, &video, &video_off, &s)))
		return NONE;
	return (int)((s + 59) / 60);
}
int set_off(int minutes) {
	GUID *now = 0;
	return !PowerGetActiveScheme(0, &now) && now && !PowerWriteACValueIndex(0, now, &video, &video_off, (u32)minutes * 60) &&
	       !PowerWriteDCValueIndex(0, now, &video, &video_off, (u32)minutes * 60) && !PowerSetActiveScheme(0, now);
}

/* ---- effects ----------------------------------------------------------------------------------------------------------- */

static const W colours[] = L"Software\\Microsoft\\Windows\\CurrentVersion\\Themes\\Personalize";
typedef struct { u32 size; int on; } ANIMATION;
static int get(u32 what) { BOOL v = 0; return SystemParametersInfoW(what, 0, &v, 0) ? v != 0 : 0; }
static void put(u32 what, int on) { SystemParametersInfoW(what, 0, (void *)(LP)on, 3 /* keep it, and tell everybody */); }
void read_fx(int *on) {
	ANIMATION a = {sizeof(a), 0};
	H k = key_open(HKCU, colours, 0);
	SystemParametersInfoW(0x48, sizeof(a), &a, 0);
	on[FX_ANIMATION] = a.on && get(0x1042);
	on[FX_TRANSPARENT] = key_number(k, L"EnableTransparency", 1) != 0;
	on[FX_SHADOW] = get(0x1024);
	on[FX_DRAG] = get(0x26);
	if (k) RegCloseKey(k);
}
static void set_fx(int i, int on) {
	static const u32 moving[] = {0x1043 /* controls */, 0x1003 /* menus */, 0x1005 /* lists that drop down */, 0x1007 /* smooth scrolling */, 0x1013 /* menus fade */, 0x1015, 0x1017 /* hints */};
	ANIMATION a = {sizeof(a), on};
	u32 v = (u32)on, n;
	H k;
	if (on && i != FX_TRANSPARENT && !get(0x103e))
		put(0x103f, 1);                                 /* the main switch of all the effects: while it is off, the others count for nothing */
	if (i == FX_ANIMATION) {
		SystemParametersInfoW(0x49, sizeof(a), &a, 3);
		for (n = 0; n < sizeof(moving) / 4; ++n) put(moving[n], on);
		if ((k = key_open(HKCU, L"Software\\Microsoft\\Windows\\CurrentVersion\\Explorer\\Advanced", 1)) != 0) {
			RegSetValueExW(k, L"TaskbarAnimations", 0, 4, &v, 4);
			RegCloseKey(k);
		}
	} else if (i == FX_TRANSPARENT) {
		if ((k = key_open(HKCU, colours, 1)) != 0) {
			RegSetValueExW(k, L"EnableTransparency", 0, 4, &v, 4);
			RegCloseKey(k);
		}
		SendMessageTimeoutW((H)(LP)0xffff, 0x1a, 0, (LP)L"ImmersiveColorSet", 2, 300, 0);
	} else if (i == FX_SHADOW) {
		put(0x1025, on);
		put(0x101b, on);
	} else
		SystemParametersInfoW(0x25, (u32)on, 0, 3);
}

/* ---- the screen: turning and text size, as windows-desktop/screen-fit does it -------------------------------------------- */

static DEVMODE screen;
static DEVMODE before;
static int turning, sized;                                      /* seconds left to say yes; it is about the size, not the direction */
static int read_mode(void) {
	memset(&screen, 0, sizeof(screen));
	screen.size = sizeof(screen);
	return EnumDisplaySettingsExW(0, ~0u, &screen, 0);
}
static int set_mode(u32 to, u32 flags) {
	DEVMODE v;
	__builtin_memcpy(&v, &screen, sizeof(v));
	v.fields = 0x80 | 0x80000 | 0x100000;
	if ((to ^ screen.orientation) & 1) {
		v.width = screen.height;
		v.height = screen.width;
	}
	v.orientation = to;
	return ChangeDisplaySettingsExW(0, &v, 0, flags, 0);
}
static int main_path(PATH_SOURCE *out) {
	static PATH path[16];
	static MODE mode[48];
	u32 paths = 16, modes = 48, i;
	if (QueryDisplayConfig(2, &paths, path, &modes, mode, 0) || !paths)
		return 0;
	*out = path[0].source;
	for (i = 0; i < paths; ++i)
		if (path[i].source.mode < modes && !mode[path[i].source.mode].body[3] && !mode[path[i].source.mode].body[4]) *out = path[i].source;
	return 1;
}
int read_scale(int *min, int *cur, int *max) {
	DPI_GET g = {.h = {.type = -3, .size = sizeof(g)}};
	PATH_SOURCE s;
	if (!main_path(&s))
		return 0;
	g.h.adapter = s.adapter;
	g.h.id = s.id;
	if (DisplayConfigGetDeviceInfo(&g.h) || g.min > 0 || g.max < 0)
		return 0;
	*min = g.min;
	*cur = g.cur;
	*max = g.max;
	return 1;
}
static int change_scale(int by) {                               /* 1 done, 0 refused, -1 already at the end */
	DPI_SET v = {.h = {.type = -4, .size = sizeof(v)}};
	PATH_SOURCE s;
	int min, cur, max;
	if (!read_scale(&min, &cur, &max) || !main_path(&s))
		return 0;
	if (cur + by < min || cur + by > max)
		return -1;
	v.h.adapter = s.adapter;
	v.h.id = s.id;
	v.rel = cur + by;
	return DisplayConfigSetDeviceInfo(&v.h) == 0;
}
static void ask_turn(void) {
	W t[120];
	say(t, 120, sized ? L"看得清、四条边都在，就点“保留”。不点的话 %d 秒后自动换回原来的大小。" : L"看着顺手就点“保留”。不点的话 %d 秒后自动转回去。", turning);
	ui_ask(sized ? L"画面正常吗？" : L"方向对吗？", t, L"保留", A_TURN_KEEP, 0);
}
static void turn(int i) {
	int tall;
	u32 to;
	if (!read_mode())
		return;
	tall = (screen.height > screen.width) ^ (int)(screen.orientation & 1);
	to = (u32)((i & 1) ^ !tall) + 2 * (u32)(i >> 1);
	if (to == screen.orientation)
		return;
	before = screen;
	if (set_mode(to, 2) || set_mode(to, 0)) {               /* first only asks whether it can be done */
		ui_toast(L"这块屏幕不支持这个方向");
		return;
	}
	turning = 15;
	sized = 0;
	ask_turn();
}
/* Another resolution, straight from the display driver's list. Windows' own page shows only some of them; nothing is forced: what the driver
 * does not offer is refused, and until somebody says "keep" the old size stays the one that the next start uses. */
static int back(void) {
	before.fields = 0x80 | 0x80000 | 0x100000;
	return ChangeDisplaySettingsExW(0, &before, 0, 1, 0) && ChangeDisplaySettingsExW(0, 0, 0, 0, 0);        /* else what is written down */
}
static void resize(int i) {
	static DEVMODE v;
	W t[80];
	u32 k, small, large;
	int r = -2;
	if (i < 0 || i >= m.sizes || !read_mode())
		return;
	small = (u32)m.size[i].small;
	large = (u32)m.size[i].large;
	for (k = 0; k < 1000; ++k) {
		memset(&v, 0, sizeof(v));
		v.size = sizeof(v);
		if (!EnumDisplaySettingsExW(0, k, &v, 2))
			break;
		if (v.bpp == screen.bpp && ((v.width == small && v.height == large) || (v.width == large && v.height == small)) && (v.width > v.height) == (screen.width > screen.height)) {
			if (v.width == screen.width && v.height == screen.height)
				return;
			v.orientation = screen.orientation;
			v.fields = 0x80 | 0x80000 | 0x100000;
			r = ChangeDisplaySettingsExW(0, &v, 0, 2, 0);   /* 2: only asks */
			break;
		}
	}
	before = screen;
	if (!r) r = ChangeDisplaySettingsExW(0, &v, 0, 0, 0);
	if (r) {
		say(t, 80, L"屏幕驱动不接受这个大小（代码 %d）", r);
		ui_toast(t);
		data_ask(ASK_SLOW);
		return;
	}
	if (!read_mode() || screen.width != v.width || screen.height != v.height) {
		back();
		ui_toast(L"屏幕没有换过去，还是原来的大小");
		data_ask(ASK_SLOW);
		return;
	}
	turning = 15;
	sized = 1;
	ask_turn();
}
static void turned(int keep) {
	turning = 0;
	if (keep) {
		read_mode();
		set_mode(screen.orientation, 1);                /* 1: also after the next start */
	} else if (back())
		ui_toast(L"没能换回去，请重启 Windows");
	data_ask(ASK_SLOW);
}

/* ---- jobs that take a while ------------------------------------------------------------------------------------------------ */

enum { JOB_RESTART, JOB_RESCAN, JOB_END };
static struct { int what, arg; u32 pid; W name[64]; } job;
static volatile int busy;

static int restart(int which) {                                 /* as administrator: 0 works again */
	W id[96];
	u32 inst, status = 0, problem = 0;
	int i;
	if (which != D_WLAN && which != D_SOUND)
		return 9;
	if (!find_driver(which, id, 96) || CM_Locate_DevNodeW(&inst, id, 0))
		return 2;
	if (CM_Get_DevNode_Status(&status, &problem, inst, 0))
		return 2;
	if (!(status & 0x400 && problem == 22) && CM_Disable_DevNode(inst, 4 /* ask the drivers, show nothing */))
		return 3;
	Sleep(1500);
	if (CM_Enable_DevNode(inst, 0))
		return 4;
	for (i = 0; i < 60; ++i) {                              /* the WiFi chip gets its firmware anew: that takes seconds */
		if (!CM_Get_DevNode_Status(&status, &problem, inst, 0) && status & 8 && !(status & 0x400))
			return 0;
		Sleep(250);
	}
	return 5;
}
static int rescan(void) {
	u32 root;
	return CM_Locate_DevNodeW(&root, 0, 0) || CM_Reenumerate_DevNode(root, 0) ? 1 : 0;
}
int act_command(const W *line) {
	const W *p = find_text(line, L" --restart ");
	if (p) return restart(p[11] - '0');
	if (find_text(line, L" --rescan")) return rescan();
	if ((p = find_text(line, L" --report ")) != 0) {        /* for a look from outside: writes the report and leaves */
		settings_load();
		data_once();
		return report_write(p + 10) ? 0 : 1;
	}
	return -1;
}
static int elevated(const W *params) {
	static W self[300];
	EXECUTE e = {.size = sizeof(e), .mask = 0x40 /* leave me the process */, .verb = L"runas", .file = self, .params = params, .hwnd = window};
	u32 code = 1;
	GetModuleFileNameW(0, self, 300);
	if (!ShellExecuteExW(&e))
		return GetLastError() == 1223 ? -2 : -1;        /* the user said no */
	if (!e.process)
		return -1;
	WaitForSingleObject(e.process, 60000);
	GetExitCodeProcess(e.process, &code);
	CloseHandle(e.process);
	return (int)code;
}
static int closed_any;
static BOOL close_one(H w, LP pid) {
	u32 p = 0;
	GetWindowThreadProcessId(w, &p);
	if (p == (u32)pid && IsWindowVisible(w)) {
		PostMessageW(w, 0x10, 0, 0);
		closed_any = 1;
	}
	return 1;
}
static int end_program(u32 pid) {                               /* politely first */
	H h = OpenProcess(0x100001 /* wait, end */, 0, pid);
	int ok;
	if (!h)
		return GetLastError() == 87 ? 0 : 1;            /* 87: it is gone already */
	closed_any = 0;
	EnumWindows(close_one, (LP)pid);
	ok = closed_any && WaitForSingleObject(h, 2500) == 0;
	if (!ok) ok = TerminateProcess(h, 1) && WaitForSingleObject(h, 3000) == 0;
	CloseHandle(h);
	return !ok;
}
static u32 worker(void *unused) {
	int code = 1;
	W t[32];
	(void)unused;
	if (job.what == JOB_RESTART) {
		say(t, 32, L"--restart %d", job.arg);
		code = elevated(t);
	} else if (job.what == JOB_RESCAN)
		code = elevated(L"--rescan");
	else
		code = end_program(job.pid);
	PostMessageW(window, WM_DONE, (UP)job.what, code);
	return 0;
}
static void run_job(int what, int arg) {
	H t;
	if (busy) {
		ui_toast(L"上一件事还没做完，请稍等");
		return;
	}
	busy = 1;
	job.what = what;
	job.arg = arg;
	t = CreateThread(0, 0, worker, 0, 0, 0);
	if (t) CloseHandle(t);
	else busy = 0;
}
void act_done(int what, int code) {
	W t[96];
	busy = 0;
	if (what == JOB_END)
		say(t, 96, code ? L"没能结束 %s" : L"已经结束 %s", job.name);
	else if (code == -2)
		say(t, 96, L"没有管理员许可，什么都没做");
	else if (what == JOB_RESCAN)
		say(t, 96, code ? L"重新查找没有成功" : L"找过了，列表已经更新");
	else if (code == 0)
		say(t, 96, L"%s已经重启，工作正常", driver_name[job.arg]);
	else if (code == 3)
		say(t, 96, L"Windows 不让停它，可能正在使用");
	else
		say(t, 96, L"%s没有重新启动好（代码 %d）", driver_name[job.arg], code);
	data_ask(ASK_ALL);
	ui_toast(t);
}

/* ---- the report ------------------------------------------------------------------------------------------------------------ */

static W *text_at, *text_end;
#define SAY(...) (text_at += say(text_at, (int)(text_end - text_at), __VA_ARGS__))
int report_write(const W *file) {                               /* no names of networks or accounts, no addresses, no serial numbers */
	enum { ROOM = 12000 };
	W *buffer = grab(ROOM * 2);
	u8 *out = grab(ROOM * 3 + 3);
	static const W *const state[] = {L"没有", L"正常", L"有问题", L"已停用"};
	u32 n = 0, wr = 0;
	int i, ok = 0;
	TIME t;
	H h;
	const W *p;
	if (!buffer || !out)
		return 0;
	text_at = buffer;
	text_end = buffer + ROOM;
	GetLocalTime(&t);
	SAY(L"Mocha Control Center %s 设备报告\r\n%d-%02d-%02d %02d:%02d\r\n\r\n", version_text, t.year, t.month, t.day, t.hour, t.minute);
	SAY(L"Windows  %s\r\n固件     %s %s\r\n已开机   %d 分钟\r\n", m.os, m.firmware, m.firmware_date, (int)m.up_minutes);
	SAY(L"屏幕     %d x %d，%d Hz，方向 %d，缩放 %d%%\r\n可选大小", m.wide, m.high, m.hz, m.turned, m.scale);
	for (i = 0; i < m.sizes; ++i) SAY(L" %dx%d", m.size[i].small, m.size[i].large);
	SAY(L"\r\n\r\n[处理器]\r\n%d 个核心，%d MHz，使用率 ", m.cores, m.mhz);
	if (m.use >= 0) SAY(L"%.1f%%", (double)m.use * 100);
	else SAY(L"没有数据");
	for (i = 0; i < m.cores; ++i) SAY(L"  %d:%d%%", i + 1, (int)(m.core[i] * 100));
	SAY(L"\r\n\r\n[显卡]\r\n");
	if (m.gpu) {
		SAY(L"%d kHz，3D 引擎 %s，着色单元 %d，出错后重启 %d 次，使用率 ", m.gpu_khz, m.gpu_ready ? L"已启动" : L"没有启动", m.gpu_units, m.gpu_restarts);
		if (m.gpu_use >= 0) SAY(L"%.1f%%\r\n", (double)m.gpu_use * 100);
		else SAY(L"没有数据\r\n");
	} else
		SAY(L"驱动没有回答\r\n");
	SAY(L"\r\n[内存]\r\n%d MB，用了 %d MB；提交 %d / %d MB\r\n", (int)(m.ram >> 20), (int)(m.ram_used >> 20), (int)(m.commit >> 20), (int)(m.commit_max >> 20));
	SAY(L"\r\n[电池]\r\n");
	if (m.battery) {
		SAY(L"%d%%，%d mV，", m.percent, m.mv);
		if (m.mw != NONE) SAY(L"%d mW（负数是放电），", m.mw);
		if (m.kelvin10 != NONE) SAY(L"%.1f ℃，", (double)(m.kelvin10 - 2732) / 10);
		SAY(L"%s，充满 %d mWh，设计 %d mWh\r\n", m.mains ? L"接着电源" : L"没接电源", m.full_mwh, m.design_mwh);
	} else
		SAY(L"没有数据\r\n");
	SAY(L"\r\n[存储]\r\n");
	for (i = 0; i < m.disks; ++i) SAY(L"%s %s，%d MB，剩 %d MB\r\n", m.disk[i].letter, m.disk[i].fs, (int)(m.disk[i].total >> 20), (int)(m.disk[i].free >> 20));
	SAY(L"\r\n[WiFi]\r\n%s", m.wifi == 2 ? L"已连接" : m.wifi ? L"没有连接" : L"没有网卡");
	if (m.wifi == 2) SAY(L"，信号 %d%%，%d Mbit/s", m.wifi_signal, m.wifi_mbit);
	SAY(L"\r\n\r\n[驱动]\r\n");
	for (i = 0; i < DRIVERS; ++i) {
		const Driver *v = m.driver + i;
		SAY(L"%s：%s", driver_name[i], state[v->state]);
		if (v->state != S_NONE) SAY(L"，代码 %d，版本 %s，%s，%s", (int)v->problem, v->version, v->date, v->id);
		SAY(L"\r\n");
	}
	SAY(L"\r\n[检查]\r\n");
	for (i = 0; i < m.checks; ++i) SAY(L"%s  %s：%s\r\n", m.check[i].ok > 0 ? L"好" : m.check[i].ok ? L"？" : L"看", m.check[i].what, m.check[i].result);
	SAY(L"\r\n[设置]\r\n电源方案 %d，关屏幕 %d 分钟，效果 %d%d%d%d\r\n", m.plan == NONE ? 9 : m.plan, m.off_minutes == NONE ? 9999 : m.off_minutes, m.fx[0], m.fx[1], m.fx[2], m.fx[3]);
	out[n++] = 0xef;
	out[n++] = 0xbb;
	out[n++] = 0xbf;
	for (p = buffer; *p; ++p) {                             /* UTF-8 */
		u32 c = *p;
		if (c < 0x80) out[n++] = (u8)c;
		else if (c < 0x800) {
			out[n++] = (u8)(0xc0 | c >> 6);
			out[n++] = (u8)(0x80 | (c & 63));
		} else {
			out[n++] = (u8)(0xe0 | c >> 12);
			out[n++] = (u8)(0x80 | (c >> 6 & 63));
			out[n++] = (u8)(0x80 | (c & 63));
		}
	}
	h = CreateFileW(file, 0x40000000, 0, 0, 2, 0x80, 0);
	if (h != INVALID) {
		ok = WriteFile(h, out, n, &wr, 0) && wr == n;
		CloseHandle(h);
	}
	drop(buffer);
	drop(out);
	return ok;
}
static void report(void) {
	W path[400], t[96];
	TIME n;
	int l;
	if (SHGetFolderPathW(0, 0x10, 0, 0, path)) {
		ui_toast(L"找不到桌面文件夹");
		return;
	}
	GetLocalTime(&n);
	l = len(path);
	say(path + l, 400 - l, L"\\Mocha 设备报告 %d-%02d-%02d %02d%02d.txt", n.year, n.month, n.day, n.hour, n.minute);
	if (report_write(path)) say(t, 96, L"已经放到桌面：%s", path + l + 1);
	else say(t, 96, L"没能写到桌面（代码 %d）", (int)GetLastError());
	ui_toast(t);
}

/* ---- taps --------------------------------------------------------------------------------------------------------------------- */

static void open_link(int i) {
	static const W *const target[8] = {L"ms-settings:network-wifi", L"ms-settings:display", L"mmsys.cpl", L"ms-settings:powersleep", L"ms-settings:appsfeatures",
					   L"devmgmt.msc", L"taskmgr.exe", L"diskmgmt.msc"};
	EXECUTE e = {.size = sizeof(e), .mask = 0x400 /* no message boxes */, .file = target[i], .show = 1, .hwnd = window};
	W t[64];
	if (!ShellExecuteExW(&e) && GetLastError() != 1223) {
		say(t, 64, L"打不开“%s”（代码 %d）", link_name[i], (int)GetLastError());
		ui_toast(t);
	}
}
void act(int what, int arg) {
	W t[200];
	int r, i;
	switch (what) {
	case A_NAV:
		if (arg == SPEED) {
			m.plan = read_plan(&m.plans);
			m.off_minutes = read_off();
			read_fx(m.fx);
		}
		data_ask(0);
		return;
	case A_MIN: ShowWindow(window, 6); return;
	case A_MAX: ShowWindow(window, IsZoomed(window) ? 9 : 3); return;
	case A_CLOSE: PostMessageW(window, 0x10, 0, 0); return;
	case A_CHECK_AGAIN:
		m.hour = -1;
		data_ask(ASK_ALL);
		return;
	case A_PLAN:
		r = set_plan(arg);
		m.plan = read_plan(&m.plans);
		m.off_minutes = read_off();                     /* every plan has its own */
		ui_toast(r && m.plan == arg ? arg == 0 ? L"已经换成省电" : arg == 1 ? L"已经换成平衡" : L"已经换成高性能" : L"Windows 没有接受");
		return;
	case A_OFF:
		r = set_off(off_choice[arg]);
		m.off_minutes = read_off();
		if (!r || m.off_minutes != off_choice[arg]) ui_toast(L"Windows 没有接受");
		return;
	case A_FX:
		r = !m.fx[arg];
		set_fx(arg, r);
		read_fx(m.fx);
		if (m.fx[arg] != r) ui_toast(L"Windows 没有接受");
		return;
	case A_FX_FAST: case A_FX_ALL:
		for (r = 0; r < EFFECTS; ++r) set_fx(r, what == A_FX_ALL);
		read_fx(m.fx);
		for (r = i = 0; i < EFFECTS; ++i) r += m.fx[i] == (what == A_FX_ALL);
		if (r < EFFECTS) {
			say(t, 200, L"Windows 只接受了 %d 项，一共 %d 项", r, (int)EFFECTS);
			ui_toast(t);
		} else
			ui_toast(what == A_FX_ALL ? L"效果都打开了" : L"效果都关了，窗口会快一些");
		return;
	case A_END:
		job.pid = m.proc[arg].pid;
		copy_text(job.name, m.proc[arg].name, 64);
		say(t, 200, L"没有保存的内容会丢失。先请它自己关闭，两秒多没关就强行结束。");
		{
			W q[64];
			say(q, 64, L"结束 %s？", job.name);
			ui_ask(q, t, L"结束", A_END_NOW, 0);
		}
		return;
	case A_END_NOW: run_job(JOB_END, 0); return;
	case A_RESTART:
		{
			W q[64];
			say(q, 64, L"重启%s？", driver_name[arg]);
			ui_ask(q, arg == D_WLAN ? L"WiFi 会断开几秒，然后自己连回去。这一步还没在平板上试过，请先保存手头的东西。Windows 会先问一次管理员许可。" : L"声音会断一两秒。这一步还没在平板上试过，请先保存手头的东西。Windows 会先问一次管理员许可。", L"重启", A_RESTART_NOW, arg);
		}
		return;
	case A_RESTART_NOW: run_job(JOB_RESTART, arg); return;
	case A_RESCAN: run_job(JOB_RESCAN, 0); return;
	case A_REPORT: report(); return;
	case A_EVERY:
		m.every = arg == 0 ? 1 : arg == 1 ? 2 : 5;
		settings_save(L"Every", (u32)m.every);
		data_every(m.every);
		data_ask(0);
		return;
	case A_START_FULL:
		m.start_full = !m.start_full;
		settings_save(L"StartFull", (u32)m.start_full);
		return;
	case A_AUTOSTART: {
		H k = key_open(HKCU, L"Software\\Microsoft\\Windows\\CurrentVersion\\Run", 1);
		static W path[320];
		if (!k)
			return;
		if (m.autostart) RegDeleteValueW(k, class_run);
		else {
			path[0] = '"';
			GetModuleFileNameW(0, path + 1, 300);
			r = len(path);
			path[r] = '"';
			path[r + 1] = 0;
			RegSetValueExW(k, class_run, 0, 1, path, (u32)(r + 2) * 2);
		}
		RegCloseKey(k);
		settings_load();
		return;
	}
	case A_TURN: turn(arg); return;
	case A_SIZE: resize(arg); return;
	case A_TURN_KEEP: turned(1); return;
	case A_TURN_BACK: turned(0); return;
	case A_SMALLER: case A_LARGER:
		r = change_scale(what == A_LARGER ? 1 : -1);
		if (r <= 0) ui_toast(r ? L"已经到头了" : L"Windows 不让改缩放");
		data_ask(ASK_SLOW);
		return;
	case A_LINK: open_link(arg); return;
	}
}
void act_tick(void) {
	if (turning) {
		if (--turning) ask_turn();
		else ui_key(K_BACK);                            /* the same as "no" */
	}
}
void act_leave(void) { if (turning) turned(0); }                /* closing the window is not "keep" */
