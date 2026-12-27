#!/usr/bin/env python3
"""检查“给放声音的线程提优先级”：把 over.c 里那一段原样取出来，配上假的时钟、线程和窗口，编成 i386 Linux 程序跑。
只能检查规则本身；到底还卡不卡，要在平板上听。用法：python3 -B tests/host/audio.py"""
import pathlib, subprocess, sys
ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
import build as B
s = (ROOT / 'src/win/over.c').read_text()
real = s[s.index('enum { AUDIO_NO,'):s.index('/* 系统的 RtlQueueWorkItem 会查回调')]
fix = s[s.index('over_fn com_fix('):s.index('#define E(name, sig)')]
mock = r'''
#include "linux32.h"
#include "cpu.h"
#define ARRAY_SIZE(a) (sizeof(a) / sizeof *(a))
#define LOG(...) ((void)0)
#define O(name) static u64 o_##name(struct thread *t, u32 *a)
#define P(k) ((void *)a[k])
#define P2(v) ((void *)(v))
#define CURRENT_THREAD ((HANDLE)-2)
typedef void *HANDLE; typedef u32 BOOL; typedef u16 wchar;
struct thread { struct cpu c; struct thread *next; u32 tid, audio, audio_last, audio_from, audio_used, audio_gap; s32 prio; };
typedef u64 (*over_fn)(struct thread *, u32 *);
static struct { u32 smp; } g_launch;
static struct thread T[4], *g_threads;                     /* 句柄 = 0x1000 + 序号，线程号 = 100 + 序号 */
static s32 real_prio[4]; static u32 used_ms[4], window[4], cur, now = 1000, watchers, slept = ~0u, opened;
static u32 (*watch_fn)(void *);
static u32 idx(HANDLE h) { return h == CURRENT_THREAD ? cur : (u32)h - 0x1000; }
static u32 GetTickCount(void) { return now; }
static BOOL GetThreadTimes(HANDLE h, u64 *a, u64 *b, u64 *k, u64 *u) { *k = 0; *u = (u64)used_ms[idx(h)] * 10000; return 1; }
static HANDLE OpenThread(u32 acc, BOOL i, u32 tid) { opened++; return (HANDLE)(0x1000 + tid - 100); }
static BOOL CloseHandle(HANDLE h) { if ((u32)h >= 0x1000 && (u32)h < 0x1004) opened--; return 1; }
static BOOL SetThreadPriority(HANDLE h, s32 p) { real_prio[idx(h)] = p; return 1; }
static s32 GetThreadPriority(HANDLE h) { return real_prio[idx(h)]; }
static u32 GetThreadId(HANDLE h) { return 100 + idx(h); }
static u32 GetCurrentThreadId(void) { return 100 + cur; }
static BOOL SwitchToThread(void) { slept = 9999; return 1; }
static HANDLE CreateThread(void *a, u32 s, u32 (*f)(void *), void *p, u32 fl, u32 *id) { watchers++; watch_fn = f; return (HANDLE)0x5000; }
static void each_thread(void (*f)(struct thread *)) { for (struct thread *t = g_threads; t; t = t->next) f(t); }
static BOOL vis(HANDLE w) { return (u32)w == 2; }
static BOOL each_win(u32 tid, BOOL (*f)(HANDLE, u32 *), u32 *p) { if (f((HANDLE)1, p) && window[tid - 100]) f((HANDLE)2, p); return 1; }
static u32 wave(u32 a, u32 b, u32 c) { return a + b + c; }
static HANDLE GetModuleHandleW(const void *n) { return (HANDLE)1; }
static HANDLE LoadLibraryExW(const void *n, u32 a, u32 b) { return (HANDLE)2; }
static int scmp(const char *a, const char *b) { while (*a && *a == *b) a++, b++; return *a - *b; }
static void *GetProcAddress(HANDLE m, const char *n) { return !scmp(n, "EnumThreadWindows") ? (void *)each_win : !scmp(n, "IsWindowVisible") ? (void *)vis : (void *)wave; }
static u32 steps; static void (*script)(u32);
static void Sleep(u32 ms) { slept = ms; if (ms == 500) { now += 500; if (script) script(steps++); } }
#define L_(x) x
O(d3d9_adapter_id) { return 0; } O(d3d8_adapter_id) { return 0; } O(d3d9_present_stats) { return 0; }
'''
test = r'''
static u32 seen[8];
static u32 ds(u32 a, u32 b, u32 c, u32 d, u32 e, u32 f, u32 g, u32 h) { u32 v[8] = { a, b, c, d, e, f, g, h }; memcpy(seen, v, 32); return 77; }
static int bad;
#define CHECK(c, what) do { if (!(c)) { print("没通过：%s（优先级 %d，状态 %u，时间 %u）\n", what, real_prio[1], T[1].audio, now); bad++; } } while (0)
static u32 lock(u32 k) { u32 a[8] = { 1, 2, 3, 4, 5, 6, 7, 8 }; over_fn f = com_fix("IDirectSoundBuffer", 11); cur = k; T[k].c.eip = (u32)ds; return f ? (u32)f(&T[k], a) : 0; }
static void play(u32 n) { if (n < 40) { lock(1); used_ms[1] += 100; } }      /* 占 20%，20 秒后停 */
static void hog(u32 n) { if (n < 60) { lock(1); used_ms[1] += real_prio[1] == 15 ? 480 : 100; } if (n == 8) CHECK(real_prio[1] == -1 && T[1].audio == AUDIO_REST, "占用太多就放回去"); if (n == 17) CHECK(real_prio[1] == 15, "几秒后再试"); }
int main(int argc, char **argv) {
    for (u32 k = 0; k < 4; k++) { T[k].tid = 100 + k; T[k].next = g_threads; g_threads = &T[k]; }
    u32 a[2] = { 0x1001, 0 };
    CHECK(((u32)ds & 1) == 0 || 1, "");
    CHECK(o_GetThreadPriority(&T[1], a) == 0 && !watchers, "没有放声音时照旧");
    window[0] = 1; lock(0); CHECK(real_prio[0] == 0 && !T[0].audio && !watchers, "有可见窗口的线程不提");
    CHECK(lock(1) == 77 && seen[0] == 1 && seen[7] == 8, "参数和返回值原样传");
    CHECK(real_prio[1] == 15 && T[1].audio == AUDIO_UP && watchers == 1, "写数据的线程提到最高");
    lock(1); CHECK(watchers == 1, "监视线程只有一个");
    cur = 1; CHECK(o_GetThreadPriority(&T[1], a) == 0, "程序看到的还是自己的优先级");
    a[1] = (u32)-1; cur = 0; CHECK(o_SetThreadPriority(&T[0], a) == 1 && real_prio[1] == 15 && (s32)o_GetThreadPriority(&T[0], a) == -1, "程序改优先级只记下来");
    a[0] = 0x1002; a[1] = 2; o_SetThreadPriority(&T[0], a); CHECK(real_prio[2] == 2, "别的线程照常改");
    a[0] = 0; cur = 1; o_Sleep(&T[1], a); CHECK(slept == 1, "提过的线程让出时真的睡 1 毫秒");
    o_SwitchToThread(&T[1], a); CHECK(slept == 1, "SwitchToThread 也一样");
    o_Sleep(&T[2], a); CHECK(slept == 0, "别的线程 Sleep(0) 不变"); a[0] = 15; o_Sleep(&T[1], a); CHECK(slept == 15, "有时间的睡眠不变");
    script = play; steps = 0; watch_fn(0);
    CHECK(real_prio[1] == -1 && T[1].audio == AUDIO_NO && !audio_watching, "停了以后放回程序设的优先级，监视线程自己结束");
    CHECK(steps > 40 && steps < 75, "监视线程没有提前走，也没有赖着");
    lock(1); CHECK(real_prio[1] == 15 && watchers == 2, "再放时重新开始");
    script = hog; steps = 0; watch_fn(0); CHECK(real_prio[1] == -1, "结束后放回");
    real_prio[3] = 15; lock(3); CHECK(!T[3].audio && real_prio[3] == 15, "程序自己设到最高的不管");
    u32 w[3] = { 1, 2, 3 }; real_prio[2] = 0; cur = 2; CHECK(o_waveOutWrite(&T[2], w) == 6 && real_prio[2] == 15, "waveOutWrite 也算");
    g_launch.smp = 1; real_prio[1] = 0; T[1].audio = 0; lock(1); CHECK(real_prio[1] == 0, "--smp 时不提");
    CHECK(com_fix("IAudioRenderClient", 3) && !com_fix("IDirectSoundBuffer", 4) && opened == 0, "接口表和句柄都对");
    print(bad ? "== 有 %u 项没通过\n" : "== 全部通过\n", bad);
    return bad != 0;
}
'''
d = B.OUT / 'host/audio'
d.mkdir(parents=True, exist_ok=True)
(d / 'audio.c').write_text((mock + real + fix + test).replace('| 1))(a[0]', '))(a[0]'))      # 电脑上的函数地址没有 Thumb 标志位
flags, emul = B.HOST['i386']
base = [f for f in B.BASE if f not in ('-Wall', '-Wextra')]
objs = []
for f in (str(d / 'audio.c'), 'src/host/linux32.c'):
    o = d / (pathlib.Path(f).stem + '.o')
    B.run([B.CLANG, *flags, *base, '-w', '-Isrc', '-Isrc/cpu', '-Isrc/host', '-c', f, '-o', o])
    objs.append(str(o))
B.run([B.LLVM / 'ld.lld', '-m', emul, '-static', '-o', d / 'audio', *objs])
sys.exit(subprocess.run([d / 'audio']).returncode)
