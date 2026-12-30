#!/usr/bin/python3 -B
"""Does the driver do what it should, as far as this computer can tell? Host only: no tablet, no card, no virtual machine.

  board      up to the first copy ../hw stores the same as what ran on the tablet in nine steps (board.py)
  stock      the graphics unit's setup, a context and the page layouts are the same as NVIDIA's code for this tablet (stock.py)
  speeds     every change of the clock is the one that NVIDIA's code for this tablet makes, with the same voltages (speeds.py)
  model      a whole life of the driver against the GPU of ../model, with every kind of answer going wrong (host.py)
  memory     the same with the compiler's checks for addresses and undefined behaviour
  whole      the finished mochagpu.sys, instruction by instruction, with Windows and the GPU played: whole.py
  defects    the driver with one thing wrong, once for each of DEFECTS and WINDOWS_DEFECTS: "model" or "whole" has to notice it
  warnings   ../hw compiles without a warning, for this computer and for the tablet, also about conversions
  imports    both the installed Windows 15035 and its setup system have every function that the driver and the programs import

check.py [FOLDER]     the files in FOLDER (build.py --out), normally those of build.py --write; about eight minutes
check.py --write      stores the results in ../checks.json too
"""
import argparse
import contextlib
import io
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
TOP = HERE.parent
sys.path[:0] = [str(TOP), str(HERE), str(TOP.parent / 'qemu-halext-timer')]
import build                                                    # noqa: E402
import host                                                     # noqa: E402
import whole                                                    # noqa: E402

WINDOWS = {'installed': ('install.wim', '1'), 'setup': ('boot.wim', '2')}

# what is wrong, file, what stands there, what stands there instead
DEFECTS = [
    ('a channel is taken off and its state stays in the L2', 'fifo.c', 'return e ? e : gk_l2_flush(g, 1);', 'return e;'),
    ('new mappings and no flush of the TLB', 'fifo.c', 'if (c->maps != g->maps) {', 'if (c->maps > g->maps) {'),
    ('the L2 keeps the old page tables', 'mm.c', '\te = gk_l2_invalidate(g);\n\tif (e)', '\te = gk_fb_flush(g);\n\tif (e)'),
    ('the TLB of another address space is flushed', 'mm.c', '(u32)(root >> 12)', '(u32)(root >> 13)'),
    ('the rail stays on when switching on fails', 'power.c', '\te = up(g);\n\tif (e)\n\t\tpower_down(g, 1);', '\te = up(g);'),
    ('the reset is not lifted at switching off', 'power.c', '\tgk_soc_put(g, GK_CAR, CAR_RST_X_CLR, CAR_X_GPU);\n\thold(g, 0);\n\tgk_say',
     '\thold(g, 0);\n\tgk_say'),
    ('the queues of the power chip\'s bus are left full after an error', 'power.c', 'if (e)\t\t\t\t\t/* leave empty', 'if (0)\t\t\t\t\t/* leave empty'),
    ('an error of the graphics unit is taken for a finished job', 'gr.c', '\tif (bad) {\n\t\tif (v & gr_intr_fecs', '\tif (0) {\n\t\tif (v & gr_intr_fecs'),
    ('a fault of the MMU goes unnoticed', 'fifo.c', 'bad = (v & fatal) != 0;', 'bad = (v & fatal) == ~0u;'),
    ('the last line of a copy is missing', 'copy.c', 'count = (u32)bytes;\n\t\t\t\tn += lines(w + n, to, from, count, count, count, 1,',
     'count = (u32)bytes;\n\t\t\t\tn += lines(w + n, to, from, count, count, count - 1, 1,'),
    ('a fill that the engine cannot do is not noticed', 'start.c', '\t\tif (!wrong)\n\t\t\treturn GK_OK;\n\t\tgk_say(g, "FILN"',
     '\t\tif (wrong < WORDS)\n\t\t\treturn GK_OK;\n\t\tgk_say(g, "FILN"'),
    ('the interrupt line is not opened again', 'irq.c', 'if (!e && g->irq) {', 'if (!e && !g->irq) {'),
    ('the wish to stop is not looked at', 'common.c', 'if (g->os.stop(g->os.context))\n\t\t\treturn GK_STOPPED;\n\t\tgk_wait',
     'if (0)\n\t\t\treturn GK_STOPPED;\n\t\tgk_wait'),
    ('the power chip is spoken to without the lock', 'power.c', 'int bus = g->os.bus(g->os.context, 1);', 'int bus = 1;'),
    ('the lock of the bus is kept', 'power.c', '\te = power_up(g);\n\tg->os.bus(g->os.context, 0);', '\te = power_up(g);'),
    ('a part of a picture begins at the wrong place', 'blit.c', '(s64)src.left << 32) + dx * (x0 - b->dst.left)', '(s64)src.left << 32)'),
    ('a picture smaller than its window writes beside it', 'blit.c', 'y0 = y0 > 0 ? y0 : 0;\n\t\t\tx1 = x1 < (int)b->to.width ? x1 : (int)b->to.width;',
     'y0 = y0 > 0 ? y0 : 0;'),
    ('the size of the blocks is forgotten', 'blit.c', 'w[n++] = s->blocks;', 'w[n++] = 0;'),
    ('a scaled picture is not smooth', 'blit.c', '? SMOOTH : 0', '? 0 : 0'),
    ('programs may have pictures in the driver\'s memory', 'blit.c', 'bytes <= ((u64)GK_KERNEL_ENTRY << 27) - s->va', '1'),
    ('a quarter to the wrong side', 'blit.c', 'run[turn == 1 ? j : n - 1 - j]', 'run[turn == 3 ? j : n - 1 - j]'),
    ('turned upside down, but not left and right', 'blit.c', 's[j * wide + x] = s[j * wide + wide - 1 - x];', ';'),
    ('the squares of a turned picture are in the wrong order', 'blit.c', 'left = turn == 1 ? b->dst.bottom - y - h', 'left = turn == 1 ? y - b->dst.top'),
    ('what the channel had set before stays set', 'blit.c', '\t\tw[n++] = IMM(B_OPERATION, SRCCOPY);\n', ''),
    # the clock
    ('more speed than the voltage is enough for', 'clock.c', 'p->needs[i] + SPARE_MV <= SUPPLY_MV', 'p->needs[i] <= SUPPLY_MV + 200'),
    ('any chip is taken for the known one', 'clock.c', 'p->sku != SKU_OF_THE_TABLET || p->speedo < 1500 || p->speedo > 2600', 'p->speedo < 1500 || p->speedo > 2600'),
    ('the voltage for a cold chip is forgotten', 'clock.c', '\treturn a > b ? a : b;\n', '\treturn b ? a : b;\n'),
    ('the fuses are read without their clock', 'clock.c', '\tgk_soc_put(g, GK_CAR, CAR_ENB_H_SET, CAR_H_FUSE);\n', ''),
    ('the fuses stay visible', 'clock.c', '\t\tgk_soc_put(g, GK_CAR, CAR_MISC_ENB, seen);\n', '\t\tgk_wait(g, 0);\n'),
    ('the temperature is read without a look at its clock', 'clock.c', 'ok = (gk_soc(g, GK_CAR, CAR_ENB_U) & CAR_U_THERMAL) &&', 'ok = 1 ||'),
    ('a switch-off that is not armed is good enough', 'clock.c', 'ok = (v & THERM_TRIP_GPU) && ', 'ok = '),
    ('the coldest place counts', 'clock.c', 'else if (degrees(v) > most)', 'else if (degrees(v) < most || most < 0)'),
    ('the factor jumps', 'clock.c', 'trim_sys_gpcpll_ndiv_slowdown_slowdown_using_pll_yes_f());\n\tgk_wait', 'trim_sys_gpcpll_ndiv_slowdown_slowdown_using_pll_no_f());\n\tgk_wait'),
    ('nobody waits for the end of the slide', 'clock.c', '\te = until(g, trim_gpc_bcast_gpcpll_ndiv_slowdown_debug_r(), SLIDE_DONE, SLIDE_US);\n', '\te = GK_OK;\n'),
    ('the units run from the PLL while it is off', 'clock.c', '\tgk_mask(g, trim_sys_sel_vco_r(), trim_sys_sel_vco_gpc2clk_out_m(), trim_sys_sel_vco_gpc2clk_out_bypass_f());\n', ''),
    ('nobody waits until it is locked', 'clock.c', '\te = until(g, trim_sys_gpcpll_cfg_r(), trim_sys_gpcpll_cfg_pll_lock_true_f(), LOCK_US);\n', '\te = GK_OK;\n'),
    ('it is switched off at full speed', 'start.c', '\tgk_slow_down(g);', '\t;'),
    ('work does not make it faster', 'pace.c', 'to = p->wish && now < p->wish_until ? p->wish - 1 : p->want;', 'to = p->wish && now < p->wish_until ? p->wish - 1 : 0;'),
    ('it gets slower at once', 'pace.c', 'if (now - p->lower_since >= HOLD_US) {', 'if (1) {'),
    ('it never gets slower', 'pace.c', 'if (now - p->lower_since >= HOLD_US) {', 'if (0) {'),
    ('without work it stays fast', 'pace.c', '\treturn gk_set_level(g, 0);\n', '\treturn GK_OK;\n'),
    ('without a temperature it is fast', 'pace.c', '\t\tp->cool = 0;\n\t\treturn;', '\t\tp->cool = LAST;\n\t\treturn;'),
    ('the heat is looked at once', 'pace.c', 'if (!p->heat_at || now - p->heat_at >= HEAT_US)', 'if (!p->heat_at)'),
    ('after the heat it is fast again at once', 'pace.c', 'now - p->cool_at >= COOLER_US', '1'),
    ('it swings at the edge', 'pace.c', 'for_heat(t + CALM) > p->cool', 'for_heat(t - 3000) > p->cool'),
    ('a wish goes above the heat', 'pace.c', '\tif (to > top)\n\t\tto = top;\n', '\tif (to > top && !p->wish)\n\t\tto = top;\n'),
    ('a wish lasts for ever', 'pace.c', '\tif (now >= p->wish_until)\n\t\tp->wish = 0;\n\tif (to > top)', '\tif (p->wish)\n\t\tto = p->wish - 1;\n\tif (to > top)'),
    ('the setting for the most is not looked at', 'pace.c', 'if (p->most && gk_mhz(top) > p->most) {', 'if (0) {'),
    ('errors do not matter', 'pace.c', 'if (p->errors >= ERRORS) {', 'if (0) {'),
]

# the same for the Windows side: "whole" has to notice it, in the scene named last; without a name in the one without the screen
WINDOWS_DEFECTS = [
    ('the memory of a program is read without a look', 'present.c', '(ULONG_PTR)parts < (ULONG_PTR)MmSystemRangeStart', '0'),
    ('the second buffer of a picture begins at the front again', 'present.c', 'p->MultipassOffset = first + j->Count;', ''),
    ('a picture is taken that nobody knows the layout of', 'present.c', 'if (!info->layout && !info->pitch)', 'if (0)'),
    ('the words of a present are run as a program', 'submit.c', 'w->Bytes = flagged ? 0 : p->DmaBufferSize;', 'w->Bytes = p->DmaBufferSize;'),
    ('the rectangles are not copied before Windows uses their place again', 'submit.c',
     'RtlCopyMemory(w->Present, picture, PRESENT_BYTES(picture->Count));', 'w->Present = (PRESENT_JOB *)picture;'),
    ('lines of 64 bytes instead of 128', 'object.c', '(width * bpp + 127) & ~127u', '(width * bpp + 63) & ~63u'),
    ('the lock of the bus is not given back', 'gk20a.c', '\t\t\tKeSetEvent(Bus, IO_NO_INCREMENT, FALSE);\n', '\t\t\t;\n'),
    ('the clock stays fine', 'gk20a.c', '\tCoarse(x);\n\tLock(x);\n\tMakeBus();', '\tLock(x);\n\tMakeBus();'),
    ('the lock of the GPU is not given back when a picture is too late', 'gk20a.c',
     '\tbegan = Time(a);\n\tif (!e)\n\t\te = !x->G.graphics', '\tLock(x);\n\tbegan = Time(a);\n\tif (!e)\n\t\te = !x->G.graphics'),
    ('Windows never learns that this adapter stands beside another', 'query.c', 'c.HybridDiscrete = ', 'c.PresentationCaps.NoScreenToScreenBlt = '),
    # with the screen
    ('nobody turns the pictures of programs that do not do it', 'present.c', 'turn = a->Screen->Turn;', 'turn = 0;', 'desktop'),
    ('the visible parts of a window are not turned with it', 'present.c', 'i < j->Count && !placed; ++i', '0; ++i', 'desktop'),
    ('a place on the panel is taken for one on the desktop', 'present.c', '\t\tplaced = Placed(&j->Blit, turn);', '\t\tplaced = FALSE;', 'desktop'),
    ('Windows turns the picture and nobody listens', 'vidpn.c', '\tif (NT_SUCCESS(status))\n\t\tMgpScreenTurn((ADAPTER *)context, turn);', '', 'desktop'),
    ('left and right are exchanged', 'vidpn.c', '*turn = t->Rotation - D3DKMDT_VPPR_IDENTITY;', '*turn = 5 - t->Rotation;', 'desktop'),
    ('a picture for the whole screen that nobody turned is not shown', 'screen.c', '\t\tturn = s->Turn;', '\t\tturn = 0;', 'desktop'),
    ('a picture that could not be drawn gets no answer', 'screen.c', 's->Ready = TRUE;', 's->Ready = NT_SUCCESS(status);', 'desktop'),
    ('a picture is reported before it is on the panel', 'screen.c', '\t\tif (!MgpPanelPending())\n\t\t\tbreak;', '\t\tbreak;', 'desktop'),
    ('it is drawn into the picture that the panel shows', 'screen.c', 'to = s->Buffers == 2 ? !s->Front : s->Front;', 'to = s->Front;', 'desktop'),
    ('the blocks of a picture are read as lines', 'screen.c', 'PTE_KIND(b.from.pitch ? 0 : BLOCKS_KIND)', 'PTE_KIND(0)', 'desktop'),
    ('the old picture is seen in the new size', 'screen.c', '\t\tif (mode != s->Mode || !s->Active)\n\t\t\tBlack(s);', '', 'desktop'),
    ('what the processor draws is never seen', 'screen.c', 'if (s->Record.plain && Now()', 'if (0 && Now()', 'desktop'),
    ('what GDI draws is never seen', 'submit.c', '\t\t\tMgpScreenDirty(a, w->Present->Target);', '\t\t\t;', 'desktop'),
    ('a dead GPU leaves the desktop black', 'screen.c', 'return a->Dead && !turn ? DrawByCpu(a, s, w, &b, to) : status;', 'return status;', 'desktop'),
    ('no frames while nothing changes', 'screen.c', 'if (handed || s->Vsync) {', 'if (handed) {', 'desktop'),
    ('the next system finds another picture than the firmware\'s', 'screen.c', '\tAsBefore(s, TRUE);\n\ts->Mode = 0;', '\ts->Mode = 0;', 'desktop'),
    ('the panel is not left alone when Windows ends', 'driver.c', '\t\tMgpScreenPower(a, FALSE);', '\t\t;', 'desktop'),
    ('the panel\'s description has a wrong sum', 'screen.c', 'e[127] = (UCHAR)-sum;', 'e[127] = sum;', 'desktop'),
    ('pictures for the screen may lie anywhere', 'object.c', 'a->Screen && (physical || (info.flags & MOCHA_GPU_ALLOC_SCREEN))', '0 && physical', 'desktop'),
    ('without a second picture nothing is drawn', 'screen.c', 's->Buffers == 2 ? !s->Front : s->Front', '!s->Front', 'one picture'),
    ('every shutdown looks like a crash', 'screen.c', '\t\t\tMgpDesktopOver(s->Record.flips != 0);', '\t\t\t;', 'starts'),
    ('a desktop that never works is tried for ever', 'record.c', 'latch.Open < (latch.Shown ? 2u : 1u)', 'latch.Open < 9', 'starts'),
    ('one that has worked gets no second try', 'record.c', 'latch.Open < (latch.Shown ? 2u : 1u)', 'latch.Open < 1u', 'starts'),
    ('a start that fails does not count', 'driver.c', '\t\t\tMgpDesktopFailed();\n\t\t\tgoto submit;', '\t\t\tgoto submit;', 'starts that fail'),
    ('the other driver is told the opposite', 'driver.c', 'ULONG value = !ours;', 'ULONG value = ours;', 'starts'),
    ('a panel of another size is taken', 'screen.c', '\tMgpRecord(a, L"panel found", status);\n\tif (!NT_SUCCESS(status))\n\t\treturn status;',
     '\tMgpRecord(a, L"panel found", status);', 'starts that fail'),
    ('Windows finds no place for a graphics card with a screen', 'driver.c', '\t\tstatus = MakeVideoKey();', '\t\tstatus = STATUS_SUCCESS;', 'desktop'),
    ('the place for it is missing and the screen is taken all the same', 'driver.c',
     '\t\tMgpRecord(NULL, L"video key", status);\n\t\tif (!NT_SUCCESS(status))\n\t\t\tMgpDesktop = FALSE;', '\t\tMgpRecord(NULL, L"video key", status);',
     'starts that fail'),
    ('a picture that Windows hands over without a buffer is refused', 'present.c', 'if (!p->pDmaBuffer) {', 'if (0) {', 'desktop'),
    ('a picture for the whole screen is refused while the GPU is off', 'present.c', 'if (a->Screen && p->Flags.Flip) {', 'if (a->Screen && !a->Dead && p->Flags.Flip) {', 'desktop'),
    ('a picture that Windows does not name is not shown', 'screen.c', '} else if (p->ContextCount) {', '} else if (0) {', 'desktop'),
    ('nobody can say later what was refused', 'present.c', '\tif (a->Screen) {\n\t\t++a->Screen->Record.refused;', '\tif (0) {\n\t\t++a->Screen->Record.refused;', 'desktop'),
    ('a screen that is switched off by force leaves no record', 'screen.c', 'if (Now() - s->Since >= s->Due) {', 'if (0) {', 'desktop'),
    ('a stage of the start overwrites another record', 'screen.c', 'L"screen taken"', 'L"screen"', 'desktop'),
    # a desktop that does not come
    ('the panel is unplugged although the desktop is there', 'screen.c', '\tif (s->Record.flips) {\n\t\tif (!s->Record.first_ms)',
     '\tif (0) {\n\t\tif (!s->Record.first_ms)', 'helps'),
    ('the plug is never put in again', 'screen.c', '\t\t\tPlug(a, s, TRUE);\n', '', 'helps'),
    ('Windows hears that the panel is there while it is unplugged', 'driver.c', '!((const ADAPTER *)context)->Screen->Away', 'TRUE', 'helps'),
    ('nobody waits for the desktop program', 'screen.c', '\ts->Deadline = min(s->Deadline, Now() + AWAITED_US);\n', '', 'helps'),
    ('any program is taken for the desktop program', 'history.c', 'now && !strncmp(now, name, 15)', 'now != NULL', 'helps'),
    ('the plug is pulled for ever', 'screen.c', 'if (s->Record.replugs < s->Tries) {', 'if (1) {', 'does not help'),
    ('after a black start the next one is black, too', 'screen.c', '\t\tMgpDesktopMissing(TRUE);\n', '', 'does not help'),
    ('a desktop that comes late does not count', 'screen.c', '\t\t\tMgpDesktopMissing(FALSE);\n', '', 'does not help'),
    ('a start that stayed black counts as a good one', 'screen.c', 'return s->Record.flips || Now() - s->Since < AT_LATEST_US;', 'return TRUE;', 'black to the end'),
    ('the setting "never" is not looked at', 'screen.c', 's->Ending || s->Asleep || !s->Tries)', 's->Ending || s->Asleep)', 'never'),
    ('without a desktop program nobody looks', 'screen.c', 's->Deadline = s->Since + AT_LATEST_US;', 's->Deadline = ~0ull;', 'no desktop program'),
    # a desktop that lies sideways when Windows begins, or when the user signs out
    ('a start begins as the desktop lay last', 'driver.c', '\t\tMgpUprightFirst = MgpUpright(&MgpUprightAnswer);\n', '', 'starts sideways'),
    ('it is changed although the other driver has the screen', 'driver.c', '\tif (MgpDesktop) {\t\t\t\t/* before the first', '\tif (1) {\t\t\t\t/* before the first', 'starts sideways'),
    ('the setting "as it was" is not looked at', 'upright.c', 'if (!MgpSetting(L"Upright", 1))', 'if (0)', 'starts sideways'),
    ('other monitors are turned, too', 'upright.c', '\t\tif (first) {', '\t\tif (0) {', 'starts sideways'),
    ('only the kernel\'s place is made upright', 'upright.c', 'NULL, 2, OfPrograms', 'NULL, 1, OfPrograms', 'starts sideways'),
    ('the size stays as wide as it was', 'upright.c', '&& w > h) {', '&& w == h) {', 'starts sideways'),
    ('a desktop upside down gets the wrong size', 'upright.c', '&& w > h) {', ') {', 'starts sideways'),
    ('the first thing that Windows refuses is not written down', 'upright.c', '\t\t\tall = status;\t\t\t\t/* the others', '\t\t\t;\t\t\t\t/* the others', 'starts sideways'),
    ('a key stays open', 'upright.c', '\t\t\tZwClose(key);\n', '', 'starts sideways'),
    ('nobody sees that the picture was dropped', 'screen.c', 'if (s->Empty >= EMPTY_LOOKS &&', 'if (0 &&', 'signed out while sideways'),
    ('a picture that waits is taken for a dropped one', 'screen.c', 's->Hoping && s->Pictures <= 0', 's->Hoping', 'signed out while sideways'),
    ('the end of the desktop program is taken for one', 'screen.c', '\tInterlockedExchange(&s->Hoping, 0);\n\tInterlockedExchange(&s->Rescues, 0);', '\tInterlockedExchange(&s->Rescues, 0);', 'signed out while sideways'),
    ('a good desktop does not count', 'screen.c', '\tInterlockedExchange(&s->Rescues, 0);\n', '', 'signed out while sideways'),
    ('the picture of any program counts', 'screen.c', '!= MOCHA_GPU_ALLOC_SCREEN || !MgpCaller("dwm.exe"))', '!= MOCHA_GPU_ALLOC_SCREEN)', 'signed out while sideways'),
    ('what Windows notes while the panel is away stays', 'screen.c', '\t\t\tStraighten();', '\t\t\t;', 'signed out while sideways'),
    ('it is helped for ever', 'screen.c', 'if (s->Rescues >= (LONG)min(s->Tries, 100))', 'if (0)', 'sideways again and again'),
    ('the help does not count for the end of the tries', 'screen.c', '\t++s->Record.rescues;\n\t++s->Record.replugs;', '\t++s->Record.rescues;', 'sideways again and again'),
    ('the plug is pulled although it was upright', 'screen.c', '\tif (!places)\n\t\treturn FALSE;\n', '', 'dropped while upright'),
    ('every picture says that it lies upright', 'object.c', '\tp->PrivateDriverFormatAttribute = 0;\n', '\tp->PrivateDriverFormatAttribute = 0;\n\tp->Rotation = D3DDDI_ROTATION_IDENTITY;\n', 'another size while sideways'),
    ('the history is only written at the end', 'history.c', '\t\tif (!h->Held)\n', '\t\tif (!h->Held && quit)\n', 'history of starts'),
    ('the history goes on when Windows has ended the file systems', 'history.c', '\t\tif (!h->Held)\n', '', 'desktop'),
    ('the last lines before the shutdown are missing', 'history.c', 'if (hold && !h->Held)', 'if (0)', 'black to the end'),
    ('every start writes over the history of the last one', 'history.c', '\t\t\tlast = max(last, page->Start);', '\t\t\t;', 'history of starts'),
    ('without the file for the history nothing goes on', 'history.c', 'if (done == h->Stored || !h->File)', 'if (done == h->Stored)', 'history of starts'),
    ('a long history does not say how long it is', 'history.c', '(first && !NT_SUCCESS(Transfer(h, TRUE, h->Place, h->Part, PAGE_SIZE)))', '0', 'desktop'),
    ('what comes again and again fills the history', 'history.c', 'number <= Most(kind) ?', '1 ?', 'desktop'),
    # the clock
    ('without the screen it is fast, too', 'record.c', '\tif (MgpDesktop)\n\t\tCount(TRUE, FALSE);', '\tCount(TRUE, FALSE);'),
    ('after a session that stood still it is as fast again', 'record.c', 'latch.Fast < (latch.Swift ? 2u : 1u)', '1', 'starts with a fast clock'),
    ('one that has been fast and ended well has no second try', 'record.c', 'latch.Fast < (latch.Swift ? 2u : 1u)', 'latch.Fast < 1u', 'starts with a fast clock'),
    ('an orderly end does not count', 'record.c', '\t\t\tlatch.Fast = 0;\n', '\t\t\t;\n', 'starts with a fast clock'),
    ('a session that was never fast counts as a good one', 'record.c', 'Clock == MAY_RISE && Raised', 'TRUE', 'starts with a fast clock'),
    ('while Windows ends it is as fast as before', 'record.c', '\tMgpClockHome = TRUE;\n\tif (Clock != NOT_ASKED)', '\tif (Clock != NOT_ASKED)', 'fast'),
    ('when Windows goes on after all it stays slow', 'screen.c', '\t\tMgpClockAgain();\n', '', 'fast'),
    ('no program can ask for a speed', 'gk20a.c', '\tif (wish)\n\t\tgk_wish(&x->G, wish, WISH_US);\n', '', 'fast'),
    ('the temperature is read while others may come in between', 'gk20a.c', 'KeRaiseIrql(HIGH_LEVEL, &x->Irql);', 'KeRaiseIrql(DISPATCH_LEVEL, &x->Irql);', 'fast'),
    ('a program\'s own mistake counts against the clock', 'gk20a.c', 'x->G.pace.level && !gk_page_fault(&x->G, &va, &write)', 'x->G.pace.level', 'fast'),
    ('without work nobody makes it slow', 'gk20a.c', '\te = gk_pace_idle(&x->G);\n', '\te = 0;\n', 'fast'),
    ('the settings for the clock are not read', 'gk20a.c', 'MgpSetting(L"ClockMax", 0)', '0', 'slow and fast'),
    ('pictures are drawn at any speed', 'gk20a.c', '\te = Pace(a, x);\n\tbegan = Time(a);\n\tif (!e)\n\t\te = !x->G.graphics', '\te = 0;\n\tbegan = Time(a);\n\tif (!e)\n\t\te = !x->G.graphics', 'fast'),
]


def program(name, *args):
    done = subprocess.run([sys.executable, '-B', str(HERE / name), *args, '--json'], capture_output=True, text=True, timeout=400)
    if done.returncode:
        raise SystemExit(f'FAIL: {name}: {(done.stdout + done.stderr)[-3000:]}')
    return json.JSONDecoder().raw_decode(done.stdout)[0]       # an "OK" may stand behind it


def model(*args):
    parts = program('host.py', *args)
    return dict(checks=sum(p['checks'] for p in parts), not_true=sum(p['not_true'] for p in parts),
                parts={p['part']: [p['checks'], *p['lines']] for p in parts})


def defect(item):
    what, name, old, new = item
    with tempfile.TemporaryDirectory(dir='/var/tmp', prefix='mocha-gpu-defect-') as tmp:
        tree = Path(tmp) / 'tree'
        for folder in ('hw', 'model', 'test', 'reference'):
            shutil.copytree(TOP / folder, tree / folder)
        text = (tree / 'hw' / name).read_text()
        if text.count(old) != 1:
            raise SystemExit(f'FAIL: "{what}": the place in {name} is there {text.count(old)} times')
        (tree / 'hw' / name).write_text(text.replace(old, new))
        exe = host.compile_to(Path(tmp), tree)
        for part in ((['p'], ['b']) if name == 'blit.c' else (['k'], ['w'], ['s']) if name in ('clock.c', 'pace.c') else (['w'], ['o'], ['b'], ['s'], ['2'], ['k'])):
            try:
                r = host.run(exe, part, timeout=60)
            except subprocess.TimeoutExpired:
                return dict(noticed_by=part[0], how='it never ends')
            if not host.good(r):
                return dict(noticed_by=part[0], how=f'{r["not_true"]} of {r["checks"]} checks not true' if r['not_true'] > 0 else
                            f'{r["unexpected"]} unexpected' if r['unexpected'] > 0 else 'it does not come to the end')
    raise SystemExit(f'FAIL: nobody notices: {what}')


def timed(what, item):
    began = time.monotonic()
    return what(item), time.monotonic() - began


def windows_defect(item):
    what, name, old, new, scene = (*item, False)[:5]
    with tempfile.TemporaryDirectory(dir='/var/tmp', prefix='mocha-gpu-defect-') as tmp:
        place = Path(tmp) / 'triad-r7'
        tree = place / TOP.name
        for folder in ('km', 'hw', 'model', 'test', 'reference', 'include'):
            shutil.copytree(TOP / folder, tree / folder)
        for h in build.HEADERS:                                 # the stock headers lie in the folders beside this one
            if h.startswith('..'):
                (place / Path(h).parts[1]).symlink_to(TOP.parent / Path(h).parts[1])
        text = (tree / 'km' / name).read_text()
        if text.count(old) != 1:
            raise SystemExit(f'FAIL: "{what}": the place in {name} is there {text.count(old)} times')
        (tree / 'km' / name).write_text(text.replace(old, new))
        code = (f'import sys; sys.path[:0] = [{str(HERE)!r}, {str(TOP)!r}]; import json; from pathlib import Path; import build, whole; whole.IMPATIENT = True; '
                f'build.HERE = Path({str(tree)!r}); w = Path({tmp!r}); build.driver(w, w, "mochagpu"); whole.compile_all(w); '
                f'd = w / "mochagpu.sys"; print(json.dumps(whole.starts(w, d, {scene!r}) if {scene!r} in whole.STORIES else whole.run(w, d, {scene!r})))')
        try:
            done = subprocess.run([sys.executable, '-B', '-c', code], capture_output=True, text=True, timeout=400)
        except subprocess.TimeoutExpired:
            return dict(noticed_by='whole', how='it never ends')
        if done.returncode:
            raise SystemExit(f'FAIL: "{what}": {done.stderr[-2000:]}')
        r = json.loads(done.stdout)
        if whole.good(r):
            raise SystemExit(f'FAIL: nobody notices: {what}')
        return dict(noticed_by=f'whole, {scene}' if scene else 'whole', how=(r['failed'] or [r['problem'] or r['trouble']])[0][:160])


def warnings():
    base = ['-std=gnu11', '-O1', '-Wall', '-Wextra', '-Wconversion', '-Wno-sign-conversion', '-Wno-unused-function', '-Werror',
            *('-I' + h for h in build.HEADERS)]
    files = sorted((TOP / 'hw').glob('*.c'))
    with tempfile.TemporaryDirectory(dir='/var/tmp', prefix='mocha-gpu-warnings-') as tmp:
        for flags in ([], ['--target=thumbv7-pc-windows-msvc']):
            for f in files:
                build.tool('clang-18', *base, *flags, '-c', f.relative_to(TOP), '-o', Path(tmp) / 'x.obj', cwd=TOP)
    return dict(files=len(files), compiled_for=['this computer', 'ARM'])


def the_whole(folder):
    """The finished driver, and whether ../test/record.py can read what it leaves in the registry."""
    import record
    runs = program('whole.py', str(folder))
    if not all(map(whole.good, runs)):
        raise SystemExit('FAIL: whole.py')
    for r in (r for r in runs if r['what'] in ('desktop', 'fast', False)):  # with the screen, with a fast clock, without both
        kept = {n: bytes.fromhex(v) if isinstance(v, str) else v for n, v in r['record'].items()}
        kept['Stage'] = kept['Stage'].decode('utf-16le').rstrip('\0')
        said = io.StringIO()
        with contextlib.redirect_stdout(said):
            record.show(kept)
            if r['history']:
                record.show_history(bytes.fromhex(r['history']))
        for words in ('pictures copied to windows', 'line 189 / 190', 'the older controller', 'present', 'last stage', 'the desktop:', 'clock: 252 MHz',
                      *(['THE SPEED: up to 540 MHz', 'NOBODY MEASURES', '50 degrees', '95.0 at most', 'counted 852.0', '2 errors at a raised speed', 'the clock: has been fast'] if r['what'] == 'fast' else []),
                      *(['came to the panel', 'flip', 'without a buffer', 'got no', 'has made no device', 'history of start 1', 'the screen is ours', 'NETWORK: 600x800', 'NOT VISIBLE', 'hands over picture',
                        'a picture is refused', 'RESET OF THE GPU', 'WINDOWS ENDS', 'the description of the panel'] if r['what'] == 'desktop' else [])):
            if words not in said.getvalue():
                raise SystemExit(f'FAIL: record.py does not say "{words}"')
    return dict(checks=sum(r['checks'] for r in runs), runs=[{k: v for k, v in r.items() if k not in ('record', 'history', 'screen')} for r in runs])


def imports(folder):
    import pefile
    import run as lab
    wanted = {f.name: build.imports_of(f) for f in sorted([*folder.glob('*.sys'), *folder.glob('*.exe')])}
    if not {'mochagpu.sys', 'gputest.exe'} <= wanted.keys():
        raise SystemExit(f'FAIL: no driver in {folder}')
    names = sorted({d for w in wanted.values() for d in w})
    result = {}
    for windows, (image, index) in WINDOWS.items():
        for name in names:
            data = lab.run('wimlib-imagex', 'extract', lab.MEDIA / 'sources' / image, index, f'/Windows/System32/{name}',
                           '--to-stdout').stdout
            pe = pefile.PE(data=data, fast_load=True)
            pe.parse_data_directories(directories=[0])
            have = {e.name.decode() for e in pe.DIRECTORY_ENTRY_EXPORT.symbols if e.name}
            for f, w in wanted.items():
                missing = [x for x in w.get(name, []) if x not in have]
                if missing:
                    raise SystemExit(f'FAIL: {f}: {windows} has no {name}!{missing}')
        result[windows] = {f: sum(map(len, w.values())) for f, w in wanted.items()}
    return result


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('folder', type=Path, nargs='?', default=build.OUT)
    ap.add_argument('--write', action='store_true')
    ap.add_argument('--jobs', type=int, default=6, help='how many at a time')
    args = ap.parse_args()
    began = time.monotonic()
    results = {}
    with ThreadPoolExecutor(args.jobs) as pool:
        todo = {'whole': pool.submit(the_whole, args.folder.resolve()), 'board': pool.submit(program, 'board.py'), 'stock': pool.submit(program, 'stock.py'), 'speeds': pool.submit(program, 'speeds.py'), 'model': pool.submit(model),
                'memory': pool.submit(model, '--sanitize'), 'warnings': pool.submit(warnings),
                'imports': pool.submit(imports, args.folder.resolve())}
        defects = {d[0]: pool.submit(timed, defect, d) for d in DEFECTS}
        defects.update({d[0]: pool.submit(timed, windows_defect, d) for d in WINDOWS_DEFECTS})
        results['defects'], unnoticed = {}, []
        for name, job in todo.items():
            try:
                results[name] = job.result()
            except (Exception, SystemExit) as e:                # the others are worth knowing, too
                unnoticed.append(name)
                print(f'{name}: {type(e).__name__} {e}', flush=True)
                continue
            print(f'{name}: OK', results[name].get('checks', ''), flush=True)
        for what, job in defects.items():
            try:
                r, took = job.result()
            except (Exception, SystemExit) as e:                # all of them are worth knowing
                unnoticed.append(what)
                print(e, flush=True)
                continue
            results['defects'][what] = r
            print(f'defect "{what}": noticed, part {r["noticed_by"]}, {r["how"]} ({took:.0f} s)', flush=True)
    if unnoticed:
        raise SystemExit(f'FAIL: {len(unnoticed)} parts: ' + ', '.join(unnoticed))
    if args.write:
        (TOP / 'checks.json').write_text(json.dumps(dict(
            label='离线', what='checks on the computer; nothing of this is about the real chip', driver=build.sha(
                (args.folder / 'mochagpu.sys').read_bytes()), latch=f'{build.number():#010x}', results=results,
            scripts_sha256={f.name: build.sha(f.read_bytes()) for f in sorted(HERE.iterdir()) if f.is_file()}), indent=1,
            ensure_ascii=False) + '\n')
    print(f'OK, {time.monotonic() - began:.0f} s')


if __name__ == '__main__':
    main()
