/* Under Wine: writes the outlines of the letters named on its command line, as Windows' own font code gives them, for host.c:
 * letters.exe FILE LETTERS. Each: u16 font (1 regular, 2 bold), u16 letter, u32 width, u32 bytes, the outline. */
#include "../src/win.h"
void start(void) {
	static u32 room[16384];
	static const MAT2 one = {{{0, 1}, {0, 0}, {0, 0}, {0, 1}}};
	const W *a = GetCommandLineW(), *c;
	W name[260];
	u32 head[3], done, font, i = 0;
	H f, dc = CreateCompatibleDC(0);
	if (*a == '"') { for (++a; *a && *a != '"'; ++a) {} if (*a) ++a; } else while (*a && *a != ' ') ++a;
	while (*a == ' ') ++a;
	while (*a && *a != ' ' && i < 259) name[i++] = *a++;
	name[i] = 0;
	if (*a) ++a;
	f = CreateFileW(name, 0x40000000, 0, 0, 2, 0, 0);
	for (font = 1; font < 3; ++font) {
		SelectObject(dc, CreateFontW(-2048, 0, 0, 0, font == 2 ? 700 : 400, 0, 0, 0, 1, 7, 0, 4, 0, L"Microsoft YaHei UI"));
		for (c = a - 1; c == a - 1 || *c; ++c) {        /* the space before the letters counts as one of them */
			METRICS g = {0};
			head[0] = font | (u32)*c << 16;
			head[2] = GetGlyphOutlineW(dc, *c, 0x102, &g, sizeof(room), room, &one);
			if (head[2] == 0 || head[2] == ~0u) head[2] = GetGlyphOutlineW(dc, *c, 0x102, &g, 0, 0, &one);
			head[1] = (u32)g.dx;
			WriteFile(f, head, 12, &done, 0);
			if (head[2] && head[2] != ~0u) WriteFile(f, room, head[2], &done, 0);
		}
	}
	CloseHandle(f);
	ExitProcess(0);
}
