#ifndef MOCHA_WIFI_WIRE_H
#define MOCHA_WIFI_WIRE_H

/* Fixed-size values shared by the Windows driver and offline transport tests. */
typedef unsigned char mw_u8;
typedef unsigned short mw_u16;
typedef unsigned int mw_u32;
typedef int mw_result;
#define MW_OK 0
#define MW_IO (-1)
#define MW_FORMAT (-2)
#define MW_RANGE (-3)
#define MW_MISMATCH (-4)
#define MW_EMPTY (-5)
#define MW_UNSUPPORTED (-6)
#define MW_TIMEOUT (-8)
#define MW_OFFLINE (-9)
#define MW_VENDOR 0x02d0u
#define MW_DEVICE 0x4354u
#define MW_CC_BASE 0x18000000u
#define MW_RAM_BASE 0x180000u
#define MW_SDPCM_HEADER 12u

struct mw_io {
    void *context;
    mw_result (*direct)(void *, unsigned function, int write, mw_u32 address, mw_u8 *value);
    mw_result (*extended)(void *, unsigned function, int write, int increment,
                          mw_u32 address, mw_u8 *data, unsigned size);
};
struct mw_cis { mw_u32 address; mw_u16 vendor, product; mw_u8 found; };
struct mw_sdpcm {
    unsigned length, channel, offset, sequence, next_length, flow_control, tx_window;
};
struct mw_firmware {
    const mw_u8 *code, *nvram;
    unsigned code_size, nvram_size;
};

/* Change only the selected IOEx bit. F2 startup also requires F1 ready. */
mw_result mw_cccr_enable(const struct mw_io *io, unsigned function, int enabled,
                         mw_u32 (*now_ms)(void *), void (*delay_us)(void *,unsigned));
mw_result mw_read_cis(const struct mw_io *io, unsigned function, struct mw_cis *cis);
mw_result mw_backplane(const struct mw_io *io, int write, mw_u32 address, mw_u8 *data, unsigned size);
mw_result mw_decode_sdpcm(const mw_u8 *data, unsigned available, struct mw_sdpcm *frame);
mw_result mw_encode_sdpcm(mw_u8 *data, unsigned size, unsigned payload, unsigned channel, unsigned sequence);
mw_result mw_f2_transfer(const struct mw_io *io, int write, mw_u8 *data, unsigned size);
/* Caller must hold the CR4 in passive mode, have measured TCM banks, and serialize F1/F2. */
mw_result mw_stage_firmware(const struct mw_io *io, mw_u32 chip_id, mw_u32 measured_tcm_size,
                            const struct mw_firmware *firmware);
#endif
