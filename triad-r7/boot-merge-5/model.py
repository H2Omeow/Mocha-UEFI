"""How the panel is taken down, run on the linked firmware: at the start, by the menu, and by Windows' ResetSystem.

The machine is that of ../boot-merge-4/screen.py: the real code on models of the chips, and a list of what the panel gets to
see. Added here: the display controller with its shadow registers (a picture, black, or nothing), when a link is idle and when a
command has gone out, the microsecond timer, and the end: the reset of the board or the power chip switching off.

judge() holds the list against the vendor's order (drivers/video/tegra/dc/dsi.c and panel-s-wqxga-7-9-x6.* of Xiaomi's kernel).
It knows nothing about the source.
"""
import struct

MS, FRAME = 1000, 16700
CMD, HEADER, STATE, WIN_OPT, OUT_OPT = 0x0c8, 0x108, 0x104, 0x1c00, 0x1008    # the display controller's registers, from its base
WIN_ON, TO_DSI, MODE = 1 << 30, 1 << 29, 3 << 5
TIMER, RTC_AT, CNTRL_AT, MAIN_RST = 0x60005010, 0x008, 0x400, 0x10
HOST, FIFO_RESET, HOST_TRIGGERS, IDLE = 1, 1 << 21, 2 << 12, 1 << 10
SLEEP = [[0x28], [0x10]]


def machine(screen):
    """The class; screen is ../boot-merge-4/screen.py."""
    class Machine(screen.Machine):
        def __init__(self, lay, left, idle_after=200, sent_after=30, read_us=10):
            """idle_after, sent_after: microseconds after which a link says so; None: never. read_us: how long a read of the timer takes."""
            self.idle_after, self.sent_after, self.read_us = idle_after, sent_after, read_us
            self.shadow, self.active = {}, {'windows': {4, 5, 6}, 'mode': 1, 'out': 1}       # the boot loader's picture is on
            self.quiet_since, self.sending, self.powered, self.also = [None, None], [None, None], [0, 0], {}
            self.over, self.seconds, self.stop = None, 0, lambda: None
            known = {screen.DC + CMD: 1 << 5, screen.DC + OUT_OPT: TO_DSI}
            super().__init__(lay, lambda at: known[at] if at in known else left(at))

        def end(self, how):
            self.event('end', how)
            self.over = how
            self.stop()

        def look(self):
            super().look()
            now = {}
            if not self.alive(screen.DISP1):
                self.active, self.shadow = {'windows': set(), 'mode': 0, 'out': 0}, {}
            stream = int(bool(self.active['mode'] and self.active['out']))
            now['stream'], now['content'] = stream, int(bool(stream and self.active['windows']))
            for k, base in enumerate(screen.DSI):
                on = self.alive((screen.DSIA, screen.DSIB)[k]) and self.value(base + self.lay.dsi_pwr) & self.lay.POWER
                now[f'link {k}'] = int(bool(on))
                video = on and self.value(base + self.lay.dsi_ctrl) & self.lay.VIDEO
                self.quiet_since[k] = None if video else self.quiet_since[k] if self.quiet_since[k] is not None else self.us
            for what, level in now.items():
                if self.also.get(what) != level:
                    if what.startswith('link') and level:
                        self.powered[int(what[5:])] = self.us
                    self.event(what, level)
            self.also = now

        def read(self, at):
            if at == TIMER:
                self.us += self.read_us
                return int(self.us) & 0xffffffff
            if at == screen.PMC + RTC_AT:
                self.us += self.read_us
                value = self.seconds + int(self.us) // 1000000 & 0xffffffff
                self.log.append((self.us, 'r', at, value))
                return value
            value = super().read(at)
            for k, base in enumerate(screen.DSI):
                if at == base + self.lay.dsi_status and self.idle_after is not None and self.quiet_since[k] is not None and \
                        self.us - self.quiet_since[k] >= self.idle_after:
                    value |= IDLE
                if at == base + self.lay.dsi_trigger and self.sending[k] is not None and \
                        (self.sent_after is None or self.us - self.sending[k] < self.sent_after):
                    value |= self.lay.GO
            return value

        def write(self, at, value):
            for k, base in enumerate(screen.DSI):
                if at == base + self.lay.dsi_host and value & FIFO_RESET:
                    self.fifo[k] = []
                if at == base + self.lay.dsi_trigger:
                    self.sending[k] = self.us if value & self.lay.GO else None
            super().write(at, value)
            if screen.DC <= at < screen.DC + 0x2000:
                self.controller(at - screen.DC, value)
            if at == screen.PMC + CNTRL_AT and value & MAIN_RST:
                self.end('reset')

        def controller(self, at, value):
            """The registers take effect in two steps: UPDATE copies what was written, ACT makes it count from the next frame on."""
            if at == WIN_OPT:
                for w in (4, 5, 6):
                    if self.value(screen.DC + HEADER) >> w & 1:
                        self.shadow[w] = [bool(value & WIN_ON), False]
            if at in (CMD, OUT_OPT):
                self.shadow[at] = [int(bool(value & (MODE if at == CMD else TO_DSI))), False]
            if at != STATE:
                return
            bits = {4: 1, 5: 2, 6: 3, CMD: 0, OUT_OPT: 0}
            for what, entry in list(self.shadow.items()):
                if value >> 8 + bits[what] & 1:
                    entry[1] = True
                if value >> bits[what] & 1 and entry[1]:
                    del self.shadow[what]
                    if what in (4, 5, 6):
                        (self.active['windows'].add if entry[0] else self.active['windows'].discard)(what)
                    else:
                        self.active['mode' if what == CMD else 'out'] = entry[0]
            self.look()

        def packet(self, link, base):
            lay = self.lay
            control, host = self.value(base + lay.dsi_ctrl), self.value(base + lay.dsi_host)
            if not control & HOST or control & lay.VIDEO or not host & HOST_TRIGGERS or self.us - self.powered[link] < 300:
                raise screen.Stopped(f'a command on link {link} that does not go out: control {control:#x}, host {host:#x}')
            super().packet(link, base)
    return Machine


def judge(events, begin=0, ends=True, picture=True, links=True):
    """The rules broken from the time begin on, in words. ends: the supplies and the board go off too; otherwise only until the panel is
    reset. picture: the controller is sending at the start; links: both links can. A block without a clock cannot be asked for anything."""
    now = [e for e in events if e[0] >= begin]
    bad = []

    def rule(good, text):
        if not good:
            bad.append(text)

    def first(what, level):
        return next((e[0] for e in now if e[1] == what and e[2] == level), None)

    def after(late, early, us, text):
        rule(late is not None and early is not None and late - early >= us * .99, text)
    light, black, still = first('backlight supply', 0), first('content', 0), first('stream', 0)
    held, vsn, vsp, end = first('reset line', 0), first('VSN', 0), first('VSP', 0), next((e[0] for e in now if e[1] == 'end'), None)
    commands = [e for e in now if e[1] == 'command' and (held is None or e[0] <= held)]
    if picture:
        after(black, light, 0, 'the backlight is on when the picture goes')
        after(still, black, 2 * FRAME, 'less than two frames of black')
    if links:
        for k in (0, 1):
            rule(not picture or (first(f'pictures {k}', 0) or 0) >= (still or 0) + 2 * FRAME * .99, f'link {k} stops before the controller has')
            mine = [e for e in commands if e[2] == k]
            rule([e[3] for e in mine] == SLEEP and all(e[4] == 'slow' for e in mine), f'link {k}: commands {[e[3] for e in mine]}')
            if [e[3] for e in mine] == SLEEP:
                after(mine[1][0], mine[0][0], 100 * MS, f'link {k}: less than 100 ms from "display off" to "sleep"')
                off = [e[0] for e in now if e[1:] == [f'link {k}', 0] and e[0] > mine[1][0]]
                after(off[0] if off else None, mine[1][0], 150 * MS, f'link {k}: less than 150 ms of falling asleep')
                after(held, off[0] if off else None, 0, f'link {k} is on when the panel is reset')
                after(held, mine[1][0], 150 * MS, f'link {k}: reset less than 150 ms after "sleep"')
    if ends:
        after(held, light, 0, 'the backlight is on when the panel is reset')
        after(vsn, held, 10 * MS, 'VSN goes off without 10 ms of reset before it')
        after(vsp, vsn, 10 * MS, 'VSP goes off less than 10 ms after VSN')
        after(end, vsp, 10 * MS, 'the end comes less than 10 ms after VSP')
        rule(not any(e[1] in ('reset line', 'VSN', 'VSP', 'backlight supply', 'stream', 'pictures 0', 'pictures 1') and e[2] for e in now), 'something is switched on again')
    return bad


def awake(events):
    """The events without the two commands that put the panel to sleep at the start: what ../boot-merge-4/screen.py judges."""
    down = next((e[0] for e in events if e[1:] == ['reset line', 0]), None)
    return [e for e in events if not (e[1] == 'command' and down is not None and e[0] <= down and e[3] in SLEEP)]


def story(events, begin):
    return [' '.join([f'{(e[0] - begin) / 1000:.1f}', str(e[1]), *(str(x) for x in e[2:])]) for e in events
            if e[0] >= begin and e[1] != 'backlight chip']
