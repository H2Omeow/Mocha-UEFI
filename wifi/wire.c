#include "wire.h"

static unsigned le16(const mw_u8 *p) { return p[0] | ((unsigned)p[1] << 8); }
static unsigned minimum(unsigned a, unsigned b) { return a < b ? a : b; }

mw_result mw_cccr_enable(const struct mw_io *io, unsigned function, int enabled,
                         mw_u32 (*now_ms)(void *), void (*delay_us)(void *,unsigned))
{
    unsigned tries; int f2_start=function==2 && enabled;
    mw_u8 bit, mask, value; mw_result r; mw_u32 start;
    if (!io || !io->direct || !now_ms || !delay_us || (function!=1 && function!=2)) return MW_RANGE;
    bit=(mw_u8)(1u<<function); mask=f2_start?0x06u:bit;
    r=io->direct(io->context,0,0,2,&value); if (r) return r;
    if (!!(value&bit)!=!!enabled) {
        value=(mw_u8)(enabled?value|bit:value&~bit);
        r=io->direct(io->context,0,1,2,&value);
    }
    if (!r) {
        start=now_ms(io->context);
        /* Mocha DHD allows three seconds for F1+F2 ready, not for a firmware mailbox reply. */
        for (tries=0; tries<(f2_start?3000u:200u); ++tries) {
            if (f2_start && (mw_u32)(now_ms(io->context)-start)>=3000u) break;
            r=io->direct(io->context,0,0,3,&value);
            if (r) break;
            if ((value&mask)==(enabled?mask:0)) return MW_OK;
            delay_us(io->context,1000);
        }
        if (!r) r=MW_TIMEOUT;
    }
    /* A failed enable can still leave IOEx set before IORx ever asserts. Reread to
       preserve sibling bits; do not access a known removed card or hide the original error. */
    if (enabled && r!=MW_OFFLINE && !io->direct(io->context,0,0,2,&value) && (value&bit)) {
        value=(mw_u8)(value&~bit); (void)io->direct(io->context,0,1,2,&value);
    }
    return r;
}

mw_result mw_read_cis(const struct mw_io *io, unsigned function, struct mw_cis *cis)
{
    mw_u32 address = 0, walked = 0;
    unsigned index;
    mw_u8 value, code, length, id[4];
    mw_result status;
    if (function > 7 || !cis) return MW_RANGE;
    cis->address = 0; cis->found = 0; cis->vendor = cis->product = 0;
    for (index = 0; index < 3; index++) {
        status = io->direct(io->context, 0, 0, function * 256 + 9 + index, &value);
        if (status) return status;
        address |= (mw_u32)value << (8 * index);
    }
    cis->address = address;
    if (!address) return MW_EMPTY;
    while (address <= 0x1ffffu && walked < 4096) {
        status = io->direct(io->context, 0, 0, address++, &code);
        if (status) return status;
        walked++;
        if (code == 0xff) return cis->found ? MW_OK : MW_EMPTY;
        if (code == 0) continue;
        if (address > 0x1ffffu) return MW_RANGE;
        status = io->direct(io->context, 0, 0, address++, &length);
        if (status) return status;
        if (address + length > 0x20000u) return MW_RANGE;
        if (code == 0x20) {
            if (length < 4) return MW_FORMAT;
            for (index = 0; index < 4; index++) {
                status = io->direct(io->context, 0, 0, address + index, &id[index]);
                if (status) return status;
            }
            if (cis->found && (cis->vendor != le16(id) || cis->product != le16(id + 2))) return MW_MISMATCH;
            cis->vendor = (mw_u16)le16(id); cis->product = (mw_u16)le16(id + 2); cis->found = 1;
        }
        walked += 1 + length;
        address += length;
    }
    return MW_RANGE;
}

static mw_result set_window(const struct mw_io *io, mw_u32 address)
{
    unsigned reg;
    mw_result status;
    address = (address & ~0x7fffu) >> 8;
    for (reg = 0; reg < 3; reg++, address >>= 8) {
        mw_u8 value = (mw_u8)address;
        status = io->direct(io->context, 1, 1, 0x1000au + reg, &value);
        if (status) return status;
    }
    return MW_OK;
}

mw_result mw_backplane(const struct mw_io *io, int write, mw_u32 address, mw_u8 *data, unsigned size)
{
    unsigned offset, count;
    mw_result status;
    if (!size || (size | address) & 3 || size - 1 > 0xffffffffu - address) return MW_RANGE;
    while (size) {
        offset = address & 0x7fffu;
        count = minimum(size, 0x8000u - offset);
        status = set_window(io, address);
        if (status) return status;
        while (count) {
            unsigned piece = minimum(count, 512);
            status = io->extended(io->context, 1, write, 1, 0x8000u | offset, data, piece);
            if (status) return status;
            data += piece; address += piece; size -= piece; count -= piece; offset += piece;
        }
    }
    return MW_OK;
}

mw_result mw_f2_transfer(const struct mw_io *io, int write, mw_u8 *data, unsigned size)
{
    mw_result status;
    if (!size || (size & 3)) return MW_RANGE;
    status = set_window(io, MW_CC_BASE);
    if (status) return status;
    /* BCM4354 single-buffer RX is fixed address. Single-buffer TX uses incrementing CMD53. */
    return io->extended(io->context, 2, write, !!write, 0x8000u, data, size);
}

mw_result mw_decode_sdpcm(const mw_u8 *data, unsigned available, struct mw_sdpcm *frame)
{
    unsigned length;
    if (available < 4) return MW_RANGE;
    length = le16(data);
    if (!length && !le16(data + 2)) return MW_EMPTY;
    if ((length ^ le16(data + 2)) != 0xffffu) return MW_FORMAT;
    if (length < MW_SDPCM_HEADER || length > available) return MW_RANGE;
    if (data[7] < MW_SDPCM_HEADER || data[7] > length) return MW_FORMAT;
    if ((data[5] & 15u) > 3u) return MW_UNSUPPORTED;
    frame->length = length; frame->sequence = data[4]; frame->channel = data[5] & 15u;
    frame->next_length = (unsigned)data[6] << 4; frame->offset = data[7];
    frame->flow_control = data[8]; frame->tx_window = data[9];
    return MW_OK;
}

mw_result mw_encode_sdpcm(mw_u8 *data, unsigned size, unsigned payload, unsigned channel, unsigned sequence)
{
    unsigned length, index;
    if (payload > 65535u - MW_SDPCM_HEADER || channel > 2 || sequence > 255) return MW_RANGE;
    length = payload + MW_SDPCM_HEADER;
    if (size < length) return MW_RANGE;
    data[0] = (mw_u8)length; data[1] = (mw_u8)(length >> 8);
    data[2] = (mw_u8)~data[0]; data[3] = (mw_u8)~data[1];
    data[4] = (mw_u8)sequence; data[5] = (mw_u8)channel; data[6] = 0; data[7] = MW_SDPCM_HEADER;
    for (index = 8; index < MW_SDPCM_HEADER; index++) data[index] = 0;
    return MW_OK;
}

static mw_result write_verify(const struct mw_io *io, mw_u32 address, const mw_u8 *data, unsigned size)
{
    mw_u8 buffer[512];
    unsigned piece, aligned, index;
    mw_result status;
    while (size) {
        piece = minimum(size, sizeof(buffer));
        aligned = (piece + 3u) & ~3u;
        for (index = 0; index < aligned; index++) buffer[index] = index < piece ? data[index] : 0;
        status = mw_backplane(io, 1, address, buffer, aligned);
        if (status) return status;
        status = mw_backplane(io, 0, address, buffer, aligned);
        if (status) return status;
        for (index = 0; index < aligned; index++) {
            if (buffer[index] != (index < piece ? data[index] : 0)) return MW_MISMATCH;
        }
        address += aligned; data += piece; size -= piece;
    }
    return MW_OK;
}

mw_result mw_stage_firmware(const struct mw_io *io, mw_u32 chip_id, mw_u32 measured_tcm_size,
                            const struct mw_firmware *firmware)
{
    const mw_u8 *token;
    unsigned words, code_aligned;
    mw_result status;
    if ((chip_id & 0xffffu) != MW_DEVICE) return MW_MISMATCH;
    if (!firmware || !firmware->code || !firmware->nvram || firmware->code_size < 4 ||
        firmware->nvram_size < 8 || (firmware->nvram_size & 3u) ||
        firmware->code_size > 0xfffffffcu || measured_tcm_size > 0xffffffffu - MW_RAM_BASE ||
        measured_tcm_size & 3u) return MW_RANGE;
    code_aligned = (firmware->code_size + 3u) & ~3u;
    if (code_aligned > measured_tcm_size || firmware->nvram_size > measured_tcm_size - code_aligned) return MW_RANGE;
    token = firmware->nvram + firmware->nvram_size - 4;
    words = le16(token);
    if (words != (firmware->nvram_size - 4) / 4 || (words ^ le16(token + 2)) != 0xffffu ||
        token[-1] != 0 || token[-2] != 0) return MW_FORMAT;
    status = write_verify(io, MW_RAM_BASE, firmware->code, firmware->code_size);
    if (status) return status;
    return write_verify(io, MW_RAM_BASE + measured_tcm_size - firmware->nvram_size, firmware->nvram, firmware->nvram_size);
}
