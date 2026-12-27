/* The few Win32 declarations screenfit.c needs, written out by hand for ARM32 (no SDK on this computer).
 * Layouts are checked below. DPI_GET / DPI_SET are the two requests the Settings app's scale list uses; they are not
 * in the public headers. Their numbers and sizes were read from 15035's own win32kbase.sys (see README.md). */
typedef unsigned short W;
typedef unsigned U;
typedef unsigned char B;
typedef void *H;
typedef struct { U lo; int hi; } LUID;
typedef struct { int x, y; } POINT;
typedef struct { int left, top, right, bottom; } RECT;
typedef struct {
	W name[32], spec, driver, size, extra;
	U fields;
	POINT pos;
	U orientation, fixed_output;
	short color, duplex, yres, tt, collate;
	W form[32], logpixels;
	U bpp, width, height, flags, hz, icm[8];
} DEVMODE;
typedef struct { LUID adapter; U id, mode, status; } PATH_SOURCE;
typedef struct { LUID adapter; U id, mode, tech, rotation, scaling, hz_num, hz_den, scan; int available; U status; } PATH_TARGET;
typedef struct { PATH_SOURCE source; PATH_TARGET target; U flags; } PATH;
typedef struct { U type, id; LUID adapter; U body[12]; } MODE;
typedef struct { int type; U size; LUID adapter; U id; } INFO;
typedef struct { INFO h; int min, cur, max; } DPI_GET;
typedef struct { INFO h; int rel; } DPI_SET;
typedef struct { H hwnd; U msg, wp; int lp; U time; POINT pt; } MSG;
typedef int (*WNDPROC)(H, U, U, int);
typedef struct { U size, style; WNDPROC proc; int cls, wnd; H inst, icon, cursor, brush; const W *menu, *name; H small; } WNDCLASS;
typedef struct { H dc; int erase; RECT paint; int restore, inc; B reserved[32]; } PAINT;
#define SAME(e) _Static_assert(e, #e)
SAME(sizeof(DEVMODE) == 220 && __builtin_offsetof(DEVMODE, orientation) == 84 && __builtin_offsetof(DEVMODE, bpp) == 168);
SAME(sizeof(PATH) == 72 && sizeof(MODE) == 64 && sizeof(DPI_GET) == 0x20 && sizeof(DPI_SET) == 0x18);
SAME(sizeof(MSG) == 28 && sizeof(WNDCLASS) == 48 && sizeof(PAINT) == 64);
#define API(ret, name, ...) __declspec(dllimport) ret name(__VA_ARGS__)
/* kernel32 */
API(W *, GetCommandLineW, void);
API(H, GetStdHandle, U);
API(int, WriteFile, H, const void *, U, U *, void *);
API(int, AttachConsole, U);
API(void, ExitProcess, U) __attribute__((noreturn));
API(H, GetModuleHandleW, const W *);
/* user32 */
API(int, EnumDisplaySettingsExW, const W *, U, DEVMODE *, U);
API(int, ChangeDisplaySettingsExW, const W *, DEVMODE *, H, U, void *);
API(int, QueryDisplayConfig, U, U *, PATH *, U *, MODE *, U *);
API(int, DisplayConfigGetDeviceInfo, INFO *);
API(int, DisplayConfigSetDeviceInfo, INFO *);
API(int, SetProcessDpiAwarenessContext, H);
API(W, RegisterClassExW, const WNDCLASS *);
API(H, CreateWindowExW, U, const W *, const W *, U, int, int, int, int, H, H, H, void *);
API(int, DefWindowProcW, H, U, U, int);
API(int, GetMessageW, MSG *, H, U, U);
API(int, DispatchMessageW, const MSG *);
API(int, TranslateMessage, const MSG *);
API(void, PostQuitMessage, int);
API(int, ShowWindow, H, int);
API(int, SetWindowPos, H, H, int, int, int, int, U);
API(int, InvalidateRect, H, const RECT *, int);
API(int, GetClientRect, H, RECT *);
API(H, BeginPaint, H, PAINT *);
API(int, EndPaint, H, const PAINT *);
API(int, DrawTextW, H, const W *, int, RECT *, U);
API(U, SetTimer, H, U, U, void *);
API(int, KillTimer, H, U);
API(H, LoadCursorW, H, const W *);
API(int, SystemParametersInfoW, U, U, void *, U);
API(int, SetForegroundWindow, H);
API(int, DestroyWindow, H);
/* gdi32 */
API(H, CreateFontW, int, int, int, int, int, U, U, U, U, U, U, U, U, const W *);
API(H, CreateSolidBrush, U);
API(H, SelectObject, H, H);
API(int, DeleteObject, H);
API(U, SetTextColor, H, U);
API(int, SetBkMode, H, int);
API(int, RoundRect, H, int, int, int, int, int, int);
API(H, GetStockObject, int);
API(H, CreateCompatibleDC, H);
API(H, CreateCompatibleBitmap, H, int, int);
API(int, PatBlt, H, int, int, int, int, U);
API(int, BitBlt, H, int, int, int, int, H, int, int, U);
API(int, DeleteDC, H);
