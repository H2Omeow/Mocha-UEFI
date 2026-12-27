/* Made-up numbers for looking at the pages on this computer: 0 as in the picture, 1 as on the tablet, 2 with problems, 3 without data. */
static void numbers(int state) {
	static const float wave[42] = {.02f, .03f, .05f, .06f, .06f, .05f, .05f, .06f, .08f, .10f, .115f, .12f, .11f, .09f, .06f, .04f, .04f, .05f, .07f, .09f, .11f, .125f, .13f, .12f,
		.10f, .09f, .10f, .115f, .12f, .11f, .10f, .14f, .20f, .22f, .20f, .175f, .17f, .20f, .27f, .30f, .24f, .27f};
	static const W *const v[DRIVERS] = {L"0.2.1.0", L"0.2.0.0", L"0.1.0.0", L"0.2.0.5", L"0.2.0.2", L"0.1.0.0", L"0.2.0.0", L""};
	static const W *const dt[DRIVERS] = {L"2024-06-02", L"2026-11-25", L"2026-11-28", L"2017-03-01", L"2017-03-01", L"2026-12-26", L"2017-03-02", L""};
	int i;
	m.cores = 4; m.mhz = 1200; m.use = .12f;
	for (i = 0; i < 4; ++i) m.core[i] = .08f + .05f * (float)i;
	for (i = 0; i < 42; ++i) m.cpu_hist[HIST - 42 + i] = m.gpu_hist[HIST - 42 + i] = wave[i];
	m.cpu_n = m.gpu_n = 42;
	m.gpu = 1; m.gpu_khz = 324000; m.gpu_use = .08f; m.gpu_ready = 1; m.gpu_units = 1;
	m.ram = 1986ull << 20; m.ram_used = 1351ull << 20; m.commit = 1700ull << 20; m.commit_max = 3500ull << 20;
	m.battery = 1; m.percent = 87; m.mv = 3730; m.mw = state ? -3200 : NONE; m.kelvin10 = 3052; m.full_mwh = 24800; m.design_mwh = 24800;
	m.cpu_temp = state ? NONE : 380; m.gpu_temp = state ? NONE : 370;
	m.up_minutes = 137;
	for (i = 0; i < DRIVERS; ++i) { m.driver[i].state = i == D_EMMC ? S_NONE : S_OK; copy_text(m.driver[i].version, v[i], 24); copy_text(m.driver[i].date, dt[i], 16); copy_text(m.driver[i].id, L"ACPI\\MOCH0003\\0", 96); }
	m.disks = 2;
	copy_text(m.disk[0].letter, L"C:", 4); copy_text(m.disk[0].name, L"Windows", 24); m.disk[0].total = 16000ull << 20; m.disk[0].free = 9900ull << 20;
	copy_text(m.disk[1].letter, L"D:", 4); copy_text(m.disk[1].name, L"Mocha", 24); m.disk[1].total = 46000ull << 20; m.disk[1].free = 45100ull << 20;
	m.hour = 22; m.minute = 48; m.checks = 6;
	{ static const W *const a[6] = {L"驱动", L"电量", L"电池温度", L"系统盘空间", L"内存", L"处理器温度"}, *const b[6] = {L"找到 7 个，都正常", L"87%，3.73 V", L"32.0 ℃", L"C: 还剩 9.7 GB", L"用了 68%", L"没有数据"};
	  for (i = 0; i < 6; ++i) { copy_text(m.check[i].what, a[i], 16); copy_text(m.check[i].result, b[i], 64); m.check[i].ok = i == 5 ? -1 : 1; } }
	m.wifi = 2; m.wifi_signal = 78; m.wifi_mbit = 72;
	copy_text(m.os, L"10 Pro（15035）· ARM 32 位", 48); copy_text(m.firmware, L"Mocha UEFI", 48);
	m.wide = 1536; m.high = 2048; m.hz = 60; m.scale = 200; m.turned = 0;
	{ static const short a[6][2] = {{1536, 2048}, {1200, 1600}, {1080, 1440}, {960, 1280}, {768, 1024}, {600, 800}};
	  m.sizes = state == 2 ? 1 : 6; for (i = 0; i < m.sizes; ++i) { m.size[i].small = a[i][0]; m.size[i].large = a[i][1]; } }
	{ static const W *const n[6] = {L"explorer.exe", L"MsMpEng.exe", L"SearchUI.exe", L"svchost.exe", L"dwm.exe", L"Mocha Control Center.exe"};
	  static const int mb[6] = {92, 88, 61, 44, 38, 19};
	  for (i = 0; i < 6; ++i) { copy_text(m.proc[i].name, n[i], 40); m.proc[i].bytes = (u64)mb[i] << 20; m.proc[i].use = .03f; m.proc[i].system = i == 1 || i == 3 || i == 4; } m.procs = 6; m.running = 61; }
	m.plan = 1; m.plans = 7; for (i = 0; i < 4; ++i) m.fx[i] = i != 1; m.off_minutes = 5; m.every = 1; m.start_full = 1;
	if (state == 2) { m.driver[D_SOUND].state = S_BAD; m.driver[D_SOUND].problem = 10; m.driver[D_WLAN].state = S_NONE; m.check[0].ok = 0; copy_text(m.check[0].result, L"扬声器有问题（代码 10）", 64); m.gpu = 0; m.gpu_use = -1; m.gpu_n = 0; m.battery = 1; m.percent = 9; m.wifi = 0; }
	if (state == 3) { m.battery = 0; m.hour = -1; m.checks = 0; m.use = -1; m.cpu_n = 0; m.disks = 0; m.gpu = 0; m.gpu_n = 0; }
}
