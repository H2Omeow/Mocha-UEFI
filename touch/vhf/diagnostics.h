#ifndef MOCHA_VHF_DIAGNOSTICS_H
#define MOCHA_VHF_DIAGNOSTICS_H

/* Public, read-only diagnostic interface of each source devnode. No pointers,
 * handles or native-sized fields cross the kernel/user boundary. */
#define MOCHA_DIAG_GUID {0xc659e5ba, 0x73d1, 0x4752, {0x85,0x49,0xe9,0xce,0x7e,0x33,0x46,0xe9}}
/* CTL_CODE(FILE_DEVICE_UNKNOWN, 0x810, METHOD_BUFFERED, FILE_READ_DATA) */
#define IOCTL_MOCHA_GET_STATS 0x00226040u
#define MOCHA_STATS_MAGIC 0x5356484du /* MHVS, little endian */
#define MOCHA_STATS_VERSION 1u
#define MOCHA_NO_DECODE 0xffffffffu

typedef struct {
    unsigned int magic, version, size, running, in_read;
    unsigned int polls, read_status, length, decode, valid, fresh, not_ready, errors;
    unsigned int source, sequence, x, y, tip, sample_down, sample_up, rejected;
    unsigned int submit_ok, submit_fail, submit_status, down, moves, up, cancel;
    unsigned int pending, gap_ms, max_gap_ms, read_ms;
} MochaVhfStats;

typedef char MochaStatsAbi[(sizeof(MochaVhfStats) == 128) ? 1 : -1];
#endif
