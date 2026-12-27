/* Reads the tablet. One thread asks Windows and our own drivers, so that nothing slow ever holds up the screen; the window takes
 * over a finished copy. Every number comes from an interface named next to it; what does not answer stays NONE. */
#include "data.h"
#include "../../triad-r7/gpu-windows-driver/include/mocha_gpu_abi.h"

static Model d;                                                 /* the thread's own */
static Model shared;                                            /* handed over under the lock */
static CRITICAL lock;
static H wake;
static volatile int asked, every_ms = 1000, asleep, fresh;
static const W home_key[] = L"Software\\MochaControlCenter";

/* ---- processor, memory, programs --------------------------------------------------------------------------------- */

static void push(float *hist, int *n, float v) {
	int i;
	for (i = 0; i < HIST - 1; ++i) hist[i] = hist[i + 1];
	hist[HIST - 1] = v < 0 ? 0 : v > 1 ? 1 : v;
	if (*n < HIST) ++*n;
}
static float share(i64 part, i64 whole) { return whole > 0 ? (float)part / (float)whole : 0; }
static void read_processor(void) {                              /* NtQuerySystemInformation(8), as the task manager does */
	static CPUTIME last[MAXCORES], now[MAXCORES];
	static int primed;
	CPUPOWER p[MAXCORES];
	i64 idle = 0, all = 0;
	u32 got = 0;
	int i, n;
	if (NtQuerySystemInformation(8, now, sizeof(now), &got) < 0)
		return;
	n = (int)(got / sizeof(CPUTIME));
	d.cores = n > MAXCORES ? MAXCORES : n;
	for (i = 0; i < d.cores; ++i) {
		i64 t = now[i].kernel - last[i].kernel + now[i].user - last[i].user, z = now[i].idle - last[i].idle;    /* kernel time includes idle time */
		if (primed) d.core[i] = share(t - z > 0 ? t - z : 0, t);
		idle += z;
		all += t;
		last[i] = now[i];
	}
	if (primed && all > 0) {
		d.use = share(all - idle > 0 ? all - idle : 0, all);
		push(d.cpu_hist, &d.cpu_n, d.use);
	}
	primed = 1;
	memset(p, 0, sizeof(p));
	if (d.cores && !CallNtPowerInformation(11, 0, 0, p, (u32)d.cores * sizeof(CPUPOWER)) && p[0].current)
		d.mhz = (int)p[0].current;
	else {
		H k = key_open(HKLM, L"HARDWARE\\DESCRIPTION\\System\\CentralProcessor\\0", 0);
		d.mhz = (int)key_number(k, L"~MHz", 0);
		if (k) RegCloseKey(k);
	}
}
static void read_memory(void) {
	MEMORY v = {.size = sizeof(v)};
	if (!GlobalMemoryStatusEx(&v))
		return;
	d.ram = v.total;
	d.ram_used = v.total - v.avail;
	d.commit_max = v.page_total;
	d.commit = v.page_total - v.page_avail;
	d.up_minutes = (u32)(GetTickCount64() / 60000);
}
/* The names Windows itself lives of; ending one of them ends the session or the system. Never offered. */
static int belongs_to_windows(const W *n, u32 pid, u32 mine) {
	static const W *const list[] = {L"System", L"Registry", L"smss.exe", L"csrss.exe", L"wininit.exe", L"winlogon.exe", L"services.exe", L"lsass.exe", L"svchost.exe",
		L"dwm.exe", L"fontdrvhost.exe", L"explorer.exe", L"sihost.exe", L"taskhostw.exe", L"ctfmon.exe", L"MsMpEng.exe", L"NisSrv.exe", L"WUDFHost.exe", L"audiodg.exe",
		L"spoolsv.exe", L"ShellExperienceHost.exe", L"SearchUI.exe", L"SearchIndexer.exe", L"RuntimeBroker.exe", L"Memory Compression", L"LogonUI.exe", L"TabTip.exe",
		L"TextInputHost.exe", L"dllhost.exe", L"conhost.exe", L"SecurityHealthService.exe", L"TrustedInstaller.exe", L"TiWorker.exe", L"ApplicationFrameHost.exe"};
	u32 session = 0, my = 0, i;
	if (pid <= 4 || pid == mine)
		return 1;
	for (i = 0; i < sizeof(list) / sizeof(*list); ++i)
		if (same(n, list[i])) return 1;
	ProcessIdToSessionId(mine, &my);
	return !ProcessIdToSessionId(pid, &session) || session != my;   /* services run in another session */
}
static void read_programs(void) {
	static struct { u32 pid; i64 time; } last[256];
	static int lasts;
	static i64 last_ms;
	static PROCENTRY e;
	struct { u32 pid; i64 time; } now[256];
	int nows = 0, i, j;
	i64 ms = now_ms(), span = (ms - last_ms) * 10000 * (d.cores ? d.cores : 1);
	H s = CreateToolhelp32Snapshot(2, 0);
	u32 mine = GetCurrentProcessId();
	if (s == INVALID)
		return;
	d.procs = d.running = 0;
	e.size = sizeof(e);
	for (i = Process32FirstW(s, &e); i; i = Process32NextW(s, &e)) {
		Proc p = {0};
		PROCMEM q = {.size = sizeof(q)};
		FILETIME a, b, k, u;
		H h;
		++d.running;
		if (!e.pid || !(h = OpenProcess(0x1000 /* limited information */, 0, e.pid)))
			continue;
		p.pid = e.pid;
		if (K32GetProcessMemoryInfo(h, &q, sizeof(q))) p.bytes = q.working;
		if (GetProcessTimes(h, &a, &b, &k, &u) && nows < 256) {
			i64 t = ((i64)k.hi << 32 | k.lo) + ((i64)u.hi << 32 | u.lo);
			for (j = 0; j < lasts; ++j)
				if (last[j].pid == e.pid && last_ms) p.use = share(t - last[j].time, span);
			now[nows].pid = e.pid;
			now[nows++].time = t;
		}
		CloseHandle(h);
		for (j = d.procs < MAXPROCS ? d.procs++ : MAXPROCS; j > 0 && d.proc[j - 1].bytes < p.bytes; --j)
			if (j < MAXPROCS) d.proc[j] = d.proc[j - 1];
		if (j < MAXPROCS) {
			copy_text(p.name, e.exe, 40);
			p.system = belongs_to_windows(e.exe, e.pid, mine);
			d.proc[j] = p;
		}
	}
	CloseHandle(s);
	for (j = 0; j < nows; ++j) {
		last[j].pid = now[j].pid;
		last[j].time = now[j].time;
	}
	lasts = nows;
	last_ms = ms;
}

/* ---- battery: the interface every battery driver has ---------------------------------------------------------------- */

static const GUID battery_class = {0x72631e54, 0x78a4, 0x11d0, {0xbc, 0xf7, 0x00, 0xaa, 0x00, 0xb7, 0xb3, 0x2a}};
static H battery = INVALID;
static int ask(H h, u32 code, const void *in, u32 n, void *out, u32 room) {
	u32 got = 0;
	return DeviceIoControl(h, code, (void *)(UP)in, n, out, room, &got, 0) && got;
}
static void open_battery(void) {
	H s = SetupDiGetClassDevsW(&battery_class, 0, 0, 0x12 /* present, with interface */);
	DEVIFACE f = {.size = sizeof(f)};
	static DEVPATH p;
	u32 i;
	if (s == INVALID)
		return;
	for (i = 0; battery == INVALID && i < 8 && SetupDiEnumDeviceInterfaces(s, 0, &battery_class, i, &f); ++i) {
		p.size = sizeof(UP) == 8 ? 8 : 6;
		if (!SetupDiGetDeviceInterfaceDetailW(s, &f, &p, sizeof(p), 0, 0))
			continue;
		battery = CreateFileW(p.path, 0x80000000, 3, 0, 3, 0, 0);
		if (battery == INVALID) battery = CreateFileW(p.path, 0xc0000000, 3, 0, 3, 0, 0);
	}
	SetupDiDestroyDeviceInfoList(s);
}
static void read_battery(void) {
	u32 zero = 0;
	BAT_QUERY q = {0};
	BAT_INFO i = {0};
	BAT_WAIT w = {0};
	BAT_STATUS s = {0};
	u32 kelvin = 0;
	d.battery = 0;
	if (battery == INVALID)
		open_battery();
	if (battery == INVALID)
		return;
	if (!ask(battery, 0x294040, &zero, 4, &q.tag, 4) || !q.tag || !ask(battery, 0x294044, &q, sizeof(q), &i, sizeof(i))) {
		CloseHandle(battery);                           /* gone or changed: look for it again next time */
		battery = INVALID;
		return;
	}
	w.tag = q.tag;
	if (!ask(battery, 0x29404c, &w, sizeof(w), &s, sizeof(s)))
		return;
	d.battery = 1;
	d.design_mwh = (int)i.design;
	d.full_mwh = (int)i.full;
	d.percent = i.full && s.capacity != ~0u ? (int)((float)s.capacity * 100 / (float)i.full + 0.5f) : NONE;
	if (d.percent > 100) d.percent = 100;
	if (d.percent < 0) d.battery = 0;
	d.mv = s.mv == ~0u ? 0 : (int)s.mv;
	d.mw = s.rate == (int)0x80000000 ? NONE : s.rate;
	d.mains = s.state & 1;
	q.level = 2;                                            /* BatteryTemperature, tenths of a kelvin */
	d.kelvin10 = ask(battery, 0x294044, &q, sizeof(q), &kelvin, 4) && kelvin > 2000 && kelvin < 4000 ? (int)kelvin : NONE;
}

/* ---- graphics: our own driver answers through Windows' graphics kernel ------------------------------------------------ */

typedef int (*GFX)(void *);
static void read_graphics(void) {
	static GFX enumerate, query, escape, statistics, shut;
	static GFX_ADAPTER list[16];
	static i64 last_ms;
	static u64 last_busy;
	static MOCHA_GPU_STATE st;
	static u64 stat[256];
	static MOCHA_GPU_ADAPTER a;
	GFX_ENUM e = {16, list};
	u32 i, ours = 0;
	LUID luid = {0, 0};
	i64 ms = now_ms();
	if (!enumerate) {
		static const W gdi[] = L"gdi32.dll";
		enumerate = (GFX)entry(gdi, "D3DKMTEnumAdapters2");
		query = (GFX)entry(gdi, "D3DKMTQueryAdapterInfo");
		escape = (GFX)entry(gdi, "D3DKMTEscape");
		statistics = (GFX)entry(gdi, "D3DKMTQueryStatistics");
		shut = (GFX)entry(gdi, "D3DKMTCloseAdapter");
	}
	d.gpu = 0;
	if (!enumerate || !query || !shut || enumerate(&e) < 0)
		return;
	for (i = 0; i < e.count && i < 16; ++i) {
		GFX_QUERY q = {list[i].adapter, 0, &a, sizeof(a)};
		if (!ours) {
			memset(&a, 0, sizeof(a));
			if (query(&q) >= 0 && a.magic == MOCHA_GPU_MAGIC) {
				ours = list[i].adapter;
				luid = list[i].luid;
				continue;
			}
		}
		shut(&list[i].adapter);
	}
	if (!ours) {
		last_ms = 0;
		d.gpu_use = -1;
		return;
	}
	d.gpu = 1;
	d.gpu_khz = (int)a.clock_khz;
	d.gpu_ready = a.graphics_ready != 0;
	d.gpu_units = (int)a.tpcs;
	memset(&st, 0, sizeof(st));
	st.magic = MOCHA_GPU_STATE_MAGIC;
	st.abi = a.abi;
	st.bytes = sizeof(st);
	{
		GFX_ESCAPE x = {ours, 0, 0, 0, &st, sizeof(st), 0};
		d.gpu_restarts = escape && escape(&x) >= 0 ? (int)st.stops : 0;
	}
	/* D3DKMT_QUERYSTATISTICS of engine 0: how long it has been busy, in 100 ns. The number of the engine follows a union whose size
	 * depends on the version of Windows; it is 0, and so is everything behind the answer. */
	d.gpu_use = -1;
	if (statistics) {
		u32 *w = (u32 *)stat;
		memset(stat, 0, sizeof(stat));
		w[0] = 5;                                       /* D3DKMT_QUERYSTATISTICS_NODE */
		w[1] = luid.lo;
		w[2] = (u32)luid.hi;
		if (statistics(stat) >= 0) {
			u64 busy = stat[sizeof(UP) == 8 ? 3 : 2];
			if (last_ms && busy >= last_busy) {
				d.gpu_use = share((i64)(busy - last_busy), (ms - last_ms) * 10000);
				if (d.gpu_use > 1) d.gpu_use = 1;
				push(d.gpu_hist, &d.gpu_n, d.gpu_use);
			}
			last_busy = busy;
			last_ms = ms;
		}
	}
	shut(&ours);
}

/* ---- our drivers, as the device manager sees them -------------------------------------------------------------------- */

static const struct { const W *id, *service; } device[DRIVERS] = {
	[D_TOUCH] = {L"ACPI\\MCHA0001", L"MochaTouchVhf"}, [D_SD] = {L"ACPI\\MOCH0003", L"mochasd3"}, [D_WIFI] = {L"ACPI\\MOCH0001", L"mochawifi"},
	[D_WLAN] = {L"SD\\VID_02D0&PID_4354&FN_1", L"MochaWlan"}, [D_SDIO] = {L"SD\\VID_02D0&PID_4354&FN_2", L"MochaSdio"}, [D_GPU] = {L"ACPI\\MOCH0016", L"mochagpu"},
	[D_SOUND] = {L"ACPI\\MOCH0002", L"MochaAud"}, [D_EMMC] = {L"ACPI\\EMMC0001", L"SdhciEmmc"},
};
static void read_drivers(void) {
	static const PROPKEY date = {{0xa8b865dd, 0x2e3d, 0x4094, {0xad, 0x97, 0xe5, 0x93, 0xa7, 0x0c, 0x75, 0xd6}}, 2};
	static const PROPKEY version = {{0xa8b865dd, 0x2e3d, 0x4094, {0xad, 0x97, 0xe5, 0x93, 0xa7, 0x0c, 0x75, 0xd6}}, 3};
	H s = SetupDiGetClassDevsW(0, 0, 0, 6 /* present, all classes */);
	DEVINFO v = {.size = sizeof(v)};
	static W ids[512], service[64];
	u32 i, k;
	if (s == INVALID)
		return;
	for (k = 0; k < DRIVERS; ++k) memset(d.driver + k, 0, sizeof(*d.driver));
	for (i = 0; SetupDiEnumDeviceInfo(s, i, &v); ++i) {
		u32 type, got, status = 0, problem = 0;
		memset(ids, 0, sizeof(ids));
		memset(service, 0, sizeof(service));
		if (!SetupDiGetDeviceRegistryPropertyW(s, &v, 1 /* hardware IDs */, 0, ids, sizeof(ids) - 4, 0))
			continue;
		SetupDiGetDeviceRegistryPropertyW(s, &v, 4 /* service */, 0, service, sizeof(service) - 2, 0);
		for (k = 0; k < DRIVERS; ++k) {
			const W *p;
			int hit = service[0] && same(service, device[k].service);
			for (p = ids; *p && !hit; p += len(p) + 1) hit = same(p, device[k].id);
			if (hit) break;
		}
		if (k == DRIVERS || d.driver[k].state == S_OK)
			continue;
		{
			Driver *r = d.driver + k;
			FILETIME t = {0, 0};
			SetupDiGetDeviceInstanceIdW(s, &v, r->id, 96, 0);
			SetupDiGetDevicePropertyW(s, &v, &version, &type, r->version, sizeof(r->version) - 2, &got, 0);
			if (SetupDiGetDevicePropertyW(s, &v, &date, &type, &t, sizeof(t), &got, 0) && got == 8) {
				/* days since 1601 to a date (Howard Hinnant's civil_from_days) */
				i64 days = ((i64)t.hi << 32 | t.lo) / 864000000000ll - 134774;
				int z = (int)days + 719468, era = z / 146097, doe = z - era * 146097, yoe = (doe - doe / 1460 + doe / 36524 - doe / 146096) / 365;
				int doy = doe - (365 * yoe + yoe / 4 - yoe / 100), mp = (5 * doy + 2) / 153, mo = mp < 10 ? mp + 3 : mp - 9;
				say(r->date, 16, L"%d-%02d-%02d", yoe + era * 400 + (mo <= 2), mo, doy - (153 * mp + 2) / 5 + 1);
			}
			if (CM_Get_DevNode_Status(&status, &problem, v.inst, 0))
				status = problem = 0;
			r->problem = problem;
			r->state = status & 0x400 /* has a problem */ ? problem == 22 ? S_OFF : S_BAD : status & 8 /* started */ ? S_OK : S_BAD;
		}
	}
	SetupDiDestroyDeviceInfoList(s);
}
int find_driver(int i, W *id, int max) {
	read_drivers();
	return copy_text(id, d.driver[i].id, max)[0] != 0;
}

/* ---- disks, screen, network, names ------------------------------------------------------------------------------------ */

static void read_disks(void) {
	u32 bits = GetLogicalDrives(), i;
	d.disks = 0;
	for (i = 2; i < 26 && d.disks < MAXDISKS; ++i) {
		W root[4] = {(W)('A' + i), ':', '\\', 0};
		Disk k = {0};
		u64 mine;
		if (!(bits >> i & 1) || (GetDriveTypeW(root) != 3 && GetDriveTypeW(root) != 2) || !GetDiskFreeSpaceExW(root, &mine, &k.total, &k.free) || !k.total)
			continue;
		copy_text(k.letter, root, 3);
		GetVolumeInformationW(root, k.name, 24, 0, 0, 0, k.fs, 12);
		d.disk[d.disks++] = k;
	}
}
static void read_sizes(void) {                                  /* largest first; short side and long side, however the screen is turned */
	static DEVMODE v;
	u32 i;
	int k, n = 0;
	for (i = 0; i < 1000; ++i) {
		int a, b;
		memset(&v, 0, sizeof(v));
		v.size = sizeof(v);
		if (!EnumDisplaySettingsExW(0, i, &v, 2 /* unfiltered */))
			break;
		a = (int)(v.width < v.height ? v.width : v.height);
		b = (int)(v.width < v.height ? v.height : v.width);
		if (v.bpp != 32 || a < 480)
			continue;
		for (k = 0; k < n && (d.size[k].large > b || (d.size[k].large == b && d.size[k].small > a)); ++k) {}
		if (k == MAXSIZES || (k < n && d.size[k].large == b && d.size[k].small == a))
			continue;
		if (n < MAXSIZES) ++n;
		{
			int j;
			for (j = n - 1; j > k; --j) d.size[j] = d.size[j - 1];
		}
		d.size[k].small = a;
		d.size[k].large = b;
	}
	d.sizes = n;
}
static void read_screen(void) {
	static const short step[] = {100, 125, 150, 175, 200, 225, 250, 300, 350, 400, 450, 500};
	static DEVMODE v;
	int min, cur, max;
	memset(&v, 0, sizeof(v));
	v.size = sizeof(v);
	if (EnumDisplaySettingsExW(0, ~0u, &v, 0)) {
		d.wide = (int)v.width;
		d.high = (int)v.height;
		d.hz = (int)v.hz;
		/* 0 upright, 1 on its side, + 2 upside down, whichever way the panel is built */
		d.turned = (d.wide > d.high) + 2 * ((v.orientation & 2) != 0);
	}
	read_sizes();
	d.scale = 0;
	if (read_scale(&min, &cur, &max) && cur - min < 12) d.scale = step[cur - min];
}
static void read_network(void) {                                /* no names, no addresses: only whether, how well, how fast */
	static const W lib[] = L"wlanapi.dll";
	static u32 (*open)(u32, void *, u32 *, H *), (*list)(H, void *, WLAN_LIST **), (*query)(H, const GUID *, u32, void *, u32 *, void **, u32 *), (*shut)(H, void *);
	static void (*free)(void *);
	WLAN_LIST *l = 0;
	H h = 0;
	u32 v = 0, i;
	if (!open) {
		open = (u32(*)(u32, void *, u32 *, H *))entry(lib, "WlanOpenHandle");
		list = (u32(*)(H, void *, WLAN_LIST **))entry(lib, "WlanEnumInterfaces");
		query = (u32(*)(H, const GUID *, u32, void *, u32 *, void **, u32 *))entry(lib, "WlanQueryInterface");
		shut = (u32(*)(H, void *))entry(lib, "WlanCloseHandle");
		free = (void (*)(void *))entry(lib, "WlanFreeMemory");
	}
	d.wifi = 0;
	if (!open || !list || !query || !shut || !free || open(2, 0, &v, &h))
		return;
	if (!list(h, 0, &l) && l) {
		for (i = 0; i < l->count; ++i) {
			u8 *c = 0;
			u32 n = 0;
			if (!d.wifi) d.wifi = 1;
			if (l->i[i].state != 1 || query(h, &l->i[i].id, 7 /* current connection */, 0, &n, (void **)&c, 0) || !c)
				continue;
			/* WLAN_CONNECTION_ATTRIBUTES: state, mode, profile name (256 letters), then the association: network name (36 bytes), type (4),
			 * address (6, + 2), radio type (4), index (4), signal quality, receive rate, transmit rate */
			if (n >= 8 + 512 + 68) {
				const u32 *q = (const u32 *)(c + 8 + 512 + 36 + 4 + 8 + 4 + 4);
				d.wifi = 2;
				d.wifi_signal = (int)q[0];
				d.wifi_mbit = (int)(q[2] / 1000);
			}
			free(c);
		}
		free(l);
	}
	shut(h, 0);
}
static void read_names(void) {
	W a[48], b[16];
	H k = key_open(HKLM, L"SOFTWARE\\Microsoft\\Windows NT\\CurrentVersion", 0);
	const W *p;
	if (key_text(k, L"ProductName", a, 48)) {
		p = starts(a, L"Windows ") ? a + 8 : a;
		key_text(k, L"CurrentBuildNumber", b, 16);
		say(d.os, 48, L"%s（%s）· %s", p, b, sizeof(UP) == 8 ? L"64 位" : L"ARM 32 位");
	}
	if (k) RegCloseKey(k);
	k = key_open(HKLM, L"HARDWARE\\DESCRIPTION\\System\\BIOS", 0);
	key_text(k, L"BIOSVersion", d.firmware, 48);
	key_text(k, L"BIOSReleaseDate", d.firmware_date, 16);
	if (k) RegCloseKey(k);
}

/* ---- the check behind "运行正常" ----------------------------------------------------------------------------------------- */

static Check *result(int ok, const W *what) {
	Check *c = d.check + d.checks++;
	c->ok = ok;
	copy_text(c->what, what, 16);
	return c;
}
static void run_checks(void) {
	TIME t;
	Check *c;
	int i, there = 0, bad = 0, which = 0, c10 = d.battery && d.kelvin10 != NONE ? d.kelvin10 - 2732 : NONE;
	u32 mb;
	d.checks = 0;
	for (i = 0; i < DRIVERS; ++i) {
		there += d.driver[i].state != S_NONE;
		if (d.driver[i].state == S_BAD || d.driver[i].state == S_OFF) {
			which = i;
			++bad;
		}
	}
	c = result(!there ? -1 : !bad, L"驱动");
	if (!there) say(c->result, 64, L"没有找到这台平板的驱动");
	else if (!bad) say(c->result, 64, L"找到 %d 个，都正常", there);
	else say(c->result, 64, bad > 1 ? L"%s等 %d 个不正常" : L"%s不正常", driver_name[which], bad);
	c = result(!d.battery ? -1 : d.percent > 15 || d.mw > 0, L"电量");
	if (!d.battery) say(c->result, 64, L"没有数据");
	else say(c->result, 64, d.percent > 15 || d.mw > 0 ? L"%d%%，%.2f V" : L"只剩 %d%%，该充电了（%.2f V）", d.percent, (double)d.mv / 1000);
	c = result(c10 == NONE ? -1 : c10 > 0 && c10 < 450, L"电池温度");
	if (c10 == NONE) say(c->result, 64, L"没有数据");
	else say(c->result, 64, c10 >= 450 ? L"%.1f ℃，太热了，先放一放" : c10 <= 0 ? L"%.1f ℃，太冷了" : L"%.1f ℃", (double)c10 / 10);
	for (i = 0; i < d.disks && d.disk[i].letter[0] != 'C'; ++i) {}
	mb = i < d.disks ? (u32)(d.disk[i].free >> 20) : 0;
	c = result(i == d.disks ? -1 : mb > 1024, L"系统盘空间");
	if (i == d.disks) say(c->result, 64, L"没有数据");
	else say(c->result, 64, mb > 1024 ? L"C: 还剩 %.1f GB" : L"C: 只剩 %.1f GB", (double)mb / 1024);
	i = d.ram ? (int)(share((i64)(d.ram_used >> 20), (i64)(d.ram >> 20)) * 100 + 0.5f) : 0;
	c = result(!d.ram ? -1 : i < 92, L"内存");
	say(c->result, 64, i < 92 ? L"用了 %d%%" : L"用了 %d%%，关掉几个程序会快一些", i);
	c = result(d.cpu_temp == NONE ? -1 : d.cpu_temp < 850, L"处理器温度");
	if (d.cpu_temp == NONE) say(c->result, 64, L"没有数据：还没有读传感器的驱动");
	else say(c->result, 64, L"%d ℃", d.cpu_temp / 10);
	GetLocalTime(&t);
	d.hour = t.hour;
	d.minute = t.minute;
}

/* ---- the thread ----------------------------------------------------------------------------------------------------------- */

static void quick(void) {
	read_processor();
	read_memory();
	read_battery();
	read_graphics();
}
static void hand_over(void) {
	EnterCriticalSection(&lock);
	shared = d;
	fresh = 1;
	LeaveCriticalSection(&lock);
	PostMessageW(window, WM_NEWS, 0, 0);
}
static u32 reader(void *unused) {
	i64 slow = 0, checked = 0;
	(void)unused;
	SetThreadPriority((H)(LP)-2, -1);                       /* the screen comes first */
	for (;;) {
		int want = asked;
		i64 ms = now_ms();
		asked = 0;
		if (!checked) want = ASK_ALL;                   /* the first time round */
		quick();
		if (page == SPEED) read_programs();
		if (want & ASK_SLOW || ms - slow > 15000) {
			read_disks();
			read_screen();
			read_network();
			slow = ms;
		}
		if (want & (ASK_DRIVERS | ASK_CHECK) || ms - checked > 60000) {
			read_drivers();
			run_checks();
			checked = ms ? ms : 1;
		}
		hand_over();
		WaitForSingleObject(wake, asleep ? 30000 : (u32)every_ms);
	}
	return 0;
}
void data_first(void) {
	int i;
	InitializeCriticalSection(&lock);
	wake = CreateEventW(0, 0, 0, 0);
	d.use = d.gpu_use = -1;
	d.mw = d.kelvin10 = d.cpu_temp = d.gpu_temp = NONE;
	d.hour = -1;
	read_processor();
	read_memory();
	read_battery();
	read_names();
	read_screen();
	for (i = 0; i < DRIVERS; ++i) d.driver[i].state = S_NONE;
	d.every = m.every;
	d.autostart = m.autostart;
	d.start_full = m.start_full;
	d.plan = read_plan(&d.plans);
	d.off_minutes = read_off();
	read_fx(d.fx);
	m = d;
}
void data_once(void) {
	data_first();
	Sleep(400);
	quick();
	read_disks();
	read_network();
	read_drivers();
	run_checks();
	m = d;
}
void data_start(void) { CreateThread(0, 0, reader, 0, 0, 0); }
void data_ask(int what) {
	asked |= what;
	if (wake) SetEvent(wake);
}
void data_pace(int sleep) {
	if (asleep && !sleep && wake) SetEvent(wake);
	asleep = sleep;
}
void data_every(int s) { every_ms = 1000 * s; }
int data_take(void) {
	Model keep = m;
	if (!fresh)
		return 0;
	EnterCriticalSection(&lock);
	m = shared;
	fresh = 0;
	LeaveCriticalSection(&lock);
	/* what the window itself sets stays as it set it */
	m.every = keep.every;
	m.autostart = keep.autostart;
	m.start_full = keep.start_full;
	m.plan = keep.plan;
	m.plans = keep.plans;
	m.off_minutes = keep.off_minutes;
	__builtin_memcpy(m.fx, keep.fx, sizeof(m.fx));
	return 1;
}

void settings_load(void) {
	H k = key_open(HKCU, home_key, 0), r = key_open(HKCU, L"Software\\Microsoft\\Windows\\CurrentVersion\\Run", 0);
	W path[300];
	m.every = (int)key_number(k, L"Every", 1);
	if (m.every != 1 && m.every != 2 && m.every != 5) m.every = 1;
	m.start_full = (int)key_number(k, L"StartFull", 0);
	m.autostart = key_text(r, class_run, path, 300);
	data_every(m.every);
	if (k) RegCloseKey(k);
	if (r) RegCloseKey(r);
}
void settings_save(const W *name, u32 value) {
	H k = key_open(HKCU, home_key, 1);
	if (k) {
		RegSetValueExW(k, name, 0, 4, &value, 4);
		RegCloseKey(k);
	}
}
