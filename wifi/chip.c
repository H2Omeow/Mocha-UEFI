#include "chip.h"
/* BCM4354 A1 AI/EROM, ARMCR4 and SDIO protocol. Addresses are discovered.
   See SDIO-STARTUP.md for the pinned Mocha register policy. */
#define TRY(expr) do { mw_result result_ = (expr); if (result_) return result_; } while (0)
#define WATERMARK 0x10008u
#define DEVCTL 0x10009u
#define CLKCSR 0x1000eu
#define MESBUSYCTRL 0x1001du
#define SLEEPCSR 0x1001fu
#define IOCTL 0x408u
#define RESET 0x800u
static mw_result wb(const struct mw_transport *t, unsigned reg, mw_u8 value)
{ return t->io.direct(t->io.context, 1, 1, reg, &value); }
static mw_result rb(const struct mw_transport *t, unsigned reg, mw_u8 *v)
{ return t->io.direct(t->io.context, 1, 0, reg, v); }
mw_result mw_register(const struct mw_io *io, int write, mw_u32 addr, mw_u32 *v)
{
    mw_u8 b[4] = {0}; unsigned i;
    if (write) for (i=0;i<4;i++) b[i]=(mw_u8)(*v>>(8*i));
    TRY(mw_backplane(io,write,addr,b,4));
    if (!write) *v=b[0]|((mw_u32)b[1]<<8)|((mw_u32)b[2]<<16)|((mw_u32)b[3]<<24);
    return MW_OK;
}
static mw_result wr(const struct mw_transport *t, mw_u32 a, mw_u32 v) { return mw_register(&t->io,1,a,&v); }
static mw_result rd(const struct mw_transport *t, mw_u32 a, mw_u32 *v) { return mw_register(&t->io,0,a,v); }
static int enumeration_address(mw_u32 a) { return (a & 0xff000fffu) == 0x18000000u; }
static int descriptor(mw_u32 value) { return (value & 7)==5 ? 5 : (value & 15); }
static mw_result enumerate(const struct mw_transport *t, struct mw_chip *c)
{
    mw_u32 rom, a, b, base; unsigned i, id=0, wanted=0; struct mw_core *core=0;
    TRY(rd(t,MW_CC_BASE+0xfc,&rom)); if (!enumeration_address(rom)) return MW_MISMATCH;
    for (i=0;i<1024;i++) {
        TRY(rd(t,rom+i*4,&a));
        switch (descriptor(a)) {
        case 15: return c->cpu.base && c->cpu.wrapper && c->sdio.base && c->radios && c->radio[0].wrapper &&
                        (c->radios==1 || c->radio[1].wrapper) ? MW_OK : MW_MISMATCH;
        case 1:
            if (++i>=1024) return MW_FORMAT;
            TRY(rd(t,rom+i*4,&b)); if (descriptor(b)!=1) return MW_FORMAT;
            id=(a>>8)&0xfff; wanted=(b&0x7c000u)?3u:2u; core=0;
            if (id==0x83e) core=&c->cpu;
            if (id==0x829) { if (c->sdio.base) return MW_MISMATCH; core=&c->sdio; }
            if (id==0x812) { if (c->radios==2) return MW_UNSUPPORTED; core=&c->radio[c->radios++]; }
            if (core) core->rev=b>>24; /* AI component information B: CIB_REV. */
            break;
        case 5:
            base=a&0xfffff000u;
            if (a&8u) { if (++i>=1024) return MW_FORMAT; TRY(rd(t,rom+i*4,&b)); if (b) base=0; }
            if ((a&0x30)==0x30) {
                if (++i>=1024) return MW_FORMAT;
                TRY(rd(t,rom+i*4,&b)); if (b&8) ++i; break;
            }
            if (core && enumeration_address(base) && (a&0x30)<=0x10) {
                if (!core->base && ((a>>6)&3)==0) core->base=base;
                if (!core->wrapper && ((a>>6)&3)==wanted) core->wrapper=base;
            }
            break;
        }
    }
    return MW_RANGE;
}
/* F2 open requires a read-back block length of 512; never apply these thresholds to a different size. */
static mw_result prepare_sdio(const struct mw_transport *t,const struct mw_core *sdio)
{
    mw_u8 value;
    if (sdio->rev>=12) {
        TRY(rb(t,SLEEPCSR,&value));
        if (!(value&1u)) TRY(wb(t,SLEEPCSR,value|1u)); /* Keep SDIO on; preserve other bits. */
    }
    if (sdio->rev>=15) {
        TRY(wb(t,WATERMARK,96));
        TRY(rb(t,DEVCTL,&value)); TRY(wb(t,DEVCTL,value|0x10u));
        TRY(wb(t,MESBUSYCTRL,80u|0x80u));
    }
    return MW_OK;
}
static mw_result clock_request(const struct mw_transport *t, mw_u8 request, mw_u8 mask, mw_u8 force)
{
    unsigned i; mw_u8 value=0;
    TRY(wb(t,CLKCSR,request));
    for (i=0;i<1000;i++) { TRY(rb(t,CLKCSR,&value)); if (value&mask) break; t->delay_us(t->io.context,1000); }
    if (!(value&mask)) return MW_TIMEOUT;
    TRY(wb(t,CLKCSR,force)); t->delay_us(t->io.context,65); return MW_OK;
}
static mw_result set_reset(const struct mw_transport *t, mw_u32 wrap, mw_u32 before, mw_u32 held, int release, mw_u32 after)
{
    mw_u32 v; unsigned i;
    TRY(rd(t,wrap+RESET,&v));
    if (!(v&1)) {
        TRY(wr(t,wrap+IOCTL,before|3)); TRY(rd(t,wrap+IOCTL,&v));
        TRY(wr(t,wrap+RESET,1));
        for (i=0;i<60;i++) { t->delay_us(t->io.context,10); TRY(rd(t,wrap+RESET,&v)); if (v&1) break; }
        if (!(v&1)) return MW_TIMEOUT;
    }
    TRY(wr(t,wrap+IOCTL,held|3)); TRY(rd(t,wrap+IOCTL,&v));
    if (release) {
        for (i=0;i<50;i++) { TRY(wr(t,wrap+RESET,0)); t->delay_us(t->io.context,50); TRY(rd(t,wrap+RESET,&v)); if (!(v&1)) break; }
        if (v&1) return MW_TIMEOUT;
        TRY(wr(t,wrap+IOCTL,after|1)); TRY(rd(t,wrap+IOCTL,&v));
    }
    return MW_OK;
}
static mw_result identify(const struct mw_transport *t, unsigned fn)
{
    struct mw_cis cis; mw_result r=mw_read_cis(&t->io,fn,&cis);
    if (fn && r==MW_EMPTY) return MW_OK; /* Function CIS may inherit common MANFID. */
    if (r) return r;
    return cis.vendor==MW_VENDOR && cis.product==MW_DEVICE ? MW_OK:MW_MISMATCH;
}
mw_result mw_chip_boot(struct mw_chip *c,const struct mw_transport *t,const struct mw_firmware *fw)
{
    mw_u32 chip,cap,banks,info,ram=0,v,vec; unsigned i;
    TRY(identify(t,0)); TRY(identify(t,1)); TRY(identify(t,2));
    TRY(t->enable(t->io.context,1,1)); c->f1=1;
    TRY(t->enable(t->io.context,2,0));
    TRY(clock_request(t,0x28,0xc0,0x21)); TRY(wb(t,0x1000f,0));
    TRY(rd(t,MW_CC_BASE,&chip));
    if ((chip&0xfffff)!=0x14354 || ((chip>>28)&15)!=1) return MW_MISMATCH;
    TRY(enumerate(t,c)); TRY(prepare_sdio(t,&c->sdio)); TRY(rd(t,c->cpu.wrapper+IOCTL,&v));
    TRY(set_reset(t,c->cpu.wrapper,v&0x20,0x20,1,0x20));
    for(i=0;i<c->radios;i++) { TRY(set_reset(t,c->radio[i].wrapper,12,4,0,0)); }
    TRY(rd(t,c->cpu.base+4,&cap)); banks=(cap&15)+((cap>>4)&15);
    if (!banks) return MW_MISMATCH;
    for (i=0;i<banks;i++) { TRY(wr(t,c->cpu.base+0x40,i)); TRY(rd(t,c->cpu.base+0x44,&info)); ram+=((info&127)+1)*((info&0x200)?1024:8192); }
    TRY(mw_stage_firmware(&t->io,chip,ram,fw));
    vec=fw->code[0]|((mw_u32)fw->code[1]<<8)|((mw_u32)fw->code[2]<<16)|((mw_u32)fw->code[3]<<24);
    if (!vec) return MW_FORMAT;
    TRY(wr(t,c->sdio.base+0x20,0xffffffffu)); TRY(wr(t,0,vec));
    TRY(set_reset(t,c->cpu.wrapper,0x20,0,1,0));
    TRY(clock_request(t,0x10,0x80,0x12));
    TRY(wr(t,c->sdio.base+0x48,4u<<16)); TRY(t->enable(t->io.context,2,1)); c->f2=1;
    TRY(wr(t,c->sdio.base+0x24,0x200000f0u));
    if (c->sdio.rev<15) TRY(wb(t,WATERMARK,8));
    return MW_OK;
}
void mw_chip_off(struct mw_chip *c,const struct mw_transport *t)
{
    if (c->f1 && c->sdio.base) (void)wr(t,c->sdio.base+0x24,0);
    if (c->f2) (void)t->enable(t->io.context,2,0);
    if (c->f1 && c->cpu.wrapper) (void)set_reset(t,c->cpu.wrapper,0x20,0x20,1,0x20);
    if (c->f1) { (void)wb(t,CLKCSR,0); (void)t->enable(t->io.context,1,0); }
    c->f1=c->f2=0;
}
