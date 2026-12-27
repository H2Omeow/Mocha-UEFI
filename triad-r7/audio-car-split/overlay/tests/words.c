/* Native test of the staged header and car.c. The stubs only observe pointer
 * values. The high array is below the low array, with an unrelated gap. */
#include "mocha_speaker.h"
#include <assert.h>
#include <stdio.h>
#include <string.h>

static struct { ULONG high[0x2c8/4], gap[128], low[0x280/4]; } storage;
static MOCHA_BOARD board;
static unsigned nread, nwrite;
static uintptr_t expected;
static ULONG last, sentinel = 0xaabbccddu;

ULONG HostRead(PULONG p) {
    assert(expected && (uintptr_t)p == expected && !nread && !nwrite);
    ++nread;
    return sentinel;
}
void HostWrite(PULONG p, ULONG v) {
    assert(expected && (uintptr_t)p == expected && !nwrite);
    ++nwrite;
    last = v;
}
static void probe(ULONG off, unsigned rights) {
    /* A value of zero for expected makes *any* MMIO call assert immediately. */
    uintptr_t addr = rights ? (off < 0x280 ? (uintptr_t)storage.low + off :
                             (uintptr_t)storage.high + (off-0x298)) : 0;
    ULONG value, mask = 0x00fff000u;
    expected = (rights & 1) ? addr : 0; nread = nwrite = 0;
    value = Reg(&board, Car, off);
    assert(value == (expected ? sentinel : 0u) && nread == !!expected && !nwrite);
    expected = (rights & 2) ? addr : 0; nread = nwrite = 0; last = 0;
    Put(&board, Car, off, 0x12345678);
    assert(!nread && nwrite == !!expected && last == (expected ? 0x12345678u : 0u));
    expected = rights == 3 ? addr : 0; nread = nwrite = 0; last = 0;
    Bits(&board, Car, off, mask, 0x12345678);
    assert(nread == !!expected && nwrite == !!expected &&
           last == (expected ? ((sentinel & ~mask) | (0x12345678 & mask)) : 0));
}
int main(void) {
    unsigned rights[0x560] = {0}, off, rw, end;
    /* The test generator supplies rights extracted from the pinned callers. */
    while (scanf("%x %u", &off, &rw) == 2) {
        assert(off < 0x560 && !rights[off] && rw >= 1 && rw <= 3); rights[off] = rw;
    }
    board.regs[Car] = (PUCHAR)storage.low; board.carHigh = (PUCHAR)storage.high;
    for (end=0x500; end<=0x560; end+=0x60) {
        board.carBytes = end; board.carHighBytes = end-0x298;
        for (off=0; off<0x564; ++off) probe(off, off+4<=end ? rights[off] : 0);
        probe(0xfffffffcu,0); probe(0xffffffffu,0);
    }
    /* Partial, inconsistent, unaligned and arithmetically wrapped maps. */
    board.carBytes = 0x500; probe(0x050,0); probe(0x55c,0);
    board.carHighBytes = 0x268; board.carHigh = NULL; probe(0x050,0); probe(0x300,0);
    board.carHigh = (PUCHAR)storage.high + 1; probe(0x300,0);
    board.carHigh = (PUCHAR)(UINTPTR_MAX - 3); probe(0x358,0); probe(0x300,0);
    board.carHigh = (PUCHAR)storage.high; board.regs[Car] = NULL; probe(0x050,0); probe(0x300,0);
    board.regs[Car] = (PUCHAR)storage.low + 1; probe(0x050,0);
    board.regs[Car] = (PUCHAR)(UINTPTR_MAX - 3); probe(0x050,0);
    return 0;
}
