#include "chip.h"
/* Single-station SDPCM v4 / BCDC v2. Layouts follow brcmfmac fwil_types.h,
   fweh.h, bcdc.c and the BCM4354a1 firmware interface. */
#define TRY(x) do { mw_result result_=(x); if(result_) return result_; } while (0)
#define MAX_CONTROL 8192u
#define MAX_FRAME (MAX_CONTROL+512u)
#define MAX_SCAN_CHANNELS 64u /* OEM WL_NUMCHANNELS, uint32 list returned by ioctl 217 */
#define WLC_GET_VERSION 1u
#define WLC_SET_PASSIVE_SCAN 49u
#define WL_SCANFLAGS_PASSIVE 0x01u
#define WLC_GET_VALID_CHANNELS 217u
#define FRAMECTRL 0x1000du  /* F1 SBSDIO_FUNC1_FRAMECTRL; bit 0 terminates the current read frame, bit 1 the write frame */
#define WF_TERM 2u          /* SFC_WF_TERM */
#define WFRAMEBCLO 0x10019u /* F1 write frame byte count, low and high */
#define WFRAMEBCHI 0x1001au
#define RFRAMEBCLO 0x1001bu /* F1 read frame byte count, low and high */
#define RFRAMEBCHI 0x1001cu
#define TX_RETRIES 2u       /* upstream TXRETRIES: a control frame is written up to three times, a data frame once */
#define TX_FAIL_LIMIT 8u    /* consecutive F2 write errors before the bus is treated as lost */
#define RX_FAIL_LIMIT 8u    /* consecutive unreadable frames or F2 read errors before the bus is treated as lost */
#define CCCR_ABORT 6u       /* F0 CCCR I/O abort: ASx=2 stops an F2 CMD53. RES (bit 3, card reset) is never written. */
#define SMB_NAK 1u          /* tosbmailbox (SDIO core +0x40): the host lost the frame it was reading */
#define HMB_NAKHANDLED 1u   /* tohostmailboxdata (+0x4c): the dongle rewound and sends that frame again */
#define NAK_WAIT_MS 1000u   /* upstream waits for NAKHANDLED without a limit; here the bus is then treated as lost */
#define ALIGN4(x) (((x)+3u)&~3u)
#define BLOCK(x) (((x)+511u)&~511u)
struct mw_fullmac {
    struct mw_transport bus; struct mw_callbacks cb; struct mw_chip chip;
    unsigned phase, ready, waiting, received, length, tx, limit, flow, hwflow, pending_rx;
    unsigned scan_id, scanning, port, security, command, reqid, glom_count, glom_size;
    unsigned rx_fails, rx_dropped, rx_errors, rxskip, tx_fails, tx_errors, bss_skipped;
    mw_u32 fwer, scan_time, join_time, nak_time; mw_u8 bssid[6], target[6];
    unsigned ioctl_version, scan_bands; mw_u8 scan_channels[32]; struct mw_ssid scan_ssid;
    mw_u16 glom_lengths[64]; mw_u8 glom[32768];
    mw_u8 rx[MAX_FRAME], txbuf[MAX_FRAME], control[MAX_CONTROL], work[MAX_CONTROL];
    mw_u8 vendor[512]; unsigned vendor_size;
};
static void copy(void *out,const void *in,unsigned n) { mw_u8 *d=out; const mw_u8 *s=in; while(n--) *d++=*s++; }
static void fill(void *out,mw_u8 b,unsigned n) { mw_u8 *d=out; while(n--) *d++=b; }
static unsigned le16(const mw_u8 *p) { return p[0]|((unsigned)p[1]<<8); }
static mw_u32 le32(const mw_u8 *p) { return le16(p)|((mw_u32)le16(p+2)<<16); }
static unsigned be16(const mw_u8 *p) { return ((unsigned)p[0]<<8)|p[1]; }
static mw_u32 be32(const mw_u8 *p) { return ((mw_u32)be16(p)<<16)|be16(p+2); }
static void put16(mw_u8 *p,unsigned v) { p[0]=(mw_u8)v; p[1]=(mw_u8)(v>>8); }
static void put32(mw_u8 *p,mw_u32 v) { put16(p,v); put16(p+2,v>>16); }
static int equal(const mw_u8 *a,const mw_u8 *b,unsigned n) { while(n--) if(*a++!=*b++) return 0; return 1; }
static int zero_mac(const mw_u8 *a) { static const mw_u8 zero[6]={0}; return equal(a,zero,6); }
static int unicast(const mw_u8 *a) { return !zero_mac(a) && !(a[0]&1); }
static int ies_ok(const mw_u8 *p,unsigned n) { while(n) { if(n<2 || p[1]>n-2) return 0; n-=2+p[1]; p+=2+p[1]; } return 1; }
static mw_u32 now(struct mw_fullmac *f) { return f->bus.now_ms(f->bus.io.context); }
static int usable(struct mw_fullmac *f) { return f && f->phase>=MW_PHASE_READY && f->phase<=MW_PHASE_ASSOCIATED; }
static void scan_end(struct mw_fullmac *f,mw_result result) { if(f->scanning) { f->scanning=0; if(f->cb.scan_done) f->cb.scan_done(f->cb.context,result); } }
static void link(struct mw_fullmac *f,int up,const mw_u8 *peer,mw_u32 status,mw_u32 reason)
{
    if(up) { if(!unicast(peer) || (!zero_mac(f->target) && !equal(peer,f->target,6))) return; copy(f->bssid,peer,6); }
    f->phase=up?MW_PHASE_ASSOCIATED:MW_PHASE_READY; f->port=up && f->security==MW_OPEN;
    if(f->cb.link) f->cb.link(f->cb.context,up,up?f->bssid:peer,status,reason);
    if(!up) { fill(f->bssid,0,6); fill(f->target,0,6); }
}
static mw_result fault(struct mw_fullmac *f,mw_result error)
{
    if(f->phase==MW_PHASE_FAILED) return error;
    scan_end(f,error);
    if(f->phase==MW_PHASE_ASSOCIATED || f->phase==MW_PHASE_ASSOCIATING) link(f,0,f->bssid,f->fwer,0);
    f->phase=MW_PHASE_FAILED; f->port=0;
    if(f->cb.fault) f->cb.fault(f->cb.context,error,f->fwer);
    return error;
}
static unsigned channel_band(unsigned channel)
{
    return channel<=14 ? MW_SCAN_BAND_2G : MW_SCAN_BAND_5G;
}
static unsigned primary_channel(unsigned spec,unsigned version)
{
    int center=(int)(spec&255), side, parts, channel;
    if(version==1) {
        unsigned width=spec&0x0c00u, legacy_side=spec&0x0300u;
        if(width==0x0800u && legacy_side==0x0300u) return (unsigned)center;
        if(width!=0x0c00u || (legacy_side!=0x0100u && legacy_side!=0x0200u)) return 0;
        side=(int)(legacy_side>>8)-1; parts=2;
    } else {
        side=(int)((spec>>8)&7);
        switch(spec&0x3800u) {
        case 0x1000: return side==0?(unsigned)center:0;
        case 0x1800: parts=2; break;
        case 0x2000: parts=4; break;
        default: return 0;
        }
        if(side>=parts) return 0;
    }
    channel=center-2*(parts-1)+4*side;
    return channel>0 && channel<255?(unsigned)channel:0;
}
static unsigned scan_result_channel(const struct mw_fullmac *f,const mw_u8 *info)
{
    unsigned spec=le16(info+72), control=info[88], primary=primary_channel(spec,f->ioctl_version);
    if(f->scan_bands==MW_SCAN_BAND_ALL) return control?control:primary;
    if(spec) {
        unsigned band_bits=f->ioctl_version==1?(spec&0xf000u):(spec&0xc000u);
        unsigned expected=f->ioctl_version==1?(f->scan_bands==MW_SCAN_BAND_2G?0x2000u:0x1000u):
                                               (f->scan_bands==MW_SCAN_BAND_2G?0u:0xc000u);
        if(band_bits!=expected || !primary || (control && control!=primary)) return 0;
    }
    if(!control) control=primary;
    if(!control || channel_band(control)!=f->scan_bands || !(f->scan_channels[control/8]&(1u<<(control%8)))) return 0;
    return control;
}
static mw_result scan_event(struct mw_fullmac *f,const mw_u8 *p,unsigned n,mw_u32 status)
{
    struct mw_bss b; unsigned total,count,len,off,ielen;
    if(!f->scanning) return MW_OK;
    /* A delayed untagged completion cannot identify a particular restricted request. */
    if(!n && f->scan_bands!=MW_SCAN_BAND_ALL) return MW_OK;
    if(n && (n<12 || le16(p+8)!=f->scan_id)) return n<12?MW_FORMAT:MW_OK;
    if(status!=8) { scan_end(f,status?MW_FIRMWARE:MW_OK); return MW_OK; }
    if(n<12 || (total=le32(p))<12 || total>n) return MW_FORMAT;
    count=le16(p+10); p+=12; total-=12;
    while(count--) {
        if(total<124 || le32(p)!=109) return MW_FORMAT;
        len=le32(p+4); if(len<124 || len>total) return MW_FORMAT;
        off=le16(p+116); ielen=le32(p+120);
        /* The entry's own length is sound: skip a malformed entry, keep the rest of the event. */
        if(p[18]>32 || !unicast(p+8) || off<124 || off>len || ielen>len-off || !ies_ok(p+off,ielen)) {
            f->bss_skipped++; total-=len; p+=len; continue;
        }
        fill(&b,0,sizeof(b)); copy(b.bssid,p+8,6); b.ssid.length=p[18]; copy(b.ssid.bytes,p+19,p[18]);
        b.beacon_period=le16(p+14); b.capability=le16(p+16); b.channel=scan_result_channel(f,p);
        b.rssi_dbm=(short)le16(p+78); b.ies=p+off; b.ie_size=ielen;
        if(b.channel && f->cb.bss && (!f->scan_ssid.length ||
           (b.ssid.length==f->scan_ssid.length && equal(b.ssid.bytes,f->scan_ssid.bytes,b.ssid.length)))) f->cb.bss(f->cb.context,&b);
        total-=len; p+=len;
    }
    return MW_OK;
}
static mw_result event(struct mw_fullmac *f,const mw_u8 *p,unsigned n)
{
    mw_u32 kind,status,reason,len; unsigned flags;
    if(n<72 || be16(p+12)!=0x886c || be16(p+14)!=0x8001 || p[19] || p[20]!=0x10 || p[21]!=0x18 || be16(p+22)!=1) return MW_FORMAT;
    if(p[70] || p[71]) return MW_OK;
    flags=be16(p+26); kind=be32(p+28); status=be32(p+32); reason=be32(p+36); len=be32(p+44);
    if(len>n-72) return MW_FORMAT;
    if(kind==69) return scan_event(f,p+72,len,status);
    if(kind==41) { f->fwer=status; return MW_FIRMWARE; }
    /* SET_SSID is the station association result. LINK may precede SET_SSID. */
    if(f->phase==MW_PHASE_ASSOCIATING && (kind==0 || (kind==16 && status==3))) {
        link(f,!status,p+48,status,reason);
    } else if((f->phase==MW_PHASE_ASSOCIATING || f->phase==MW_PHASE_ASSOCIATED) &&
              ((kind==16 && !(flags&1)) || kind==5 || kind==6 || kind==11 || kind==12)) {
        if(!unicast(p+48) || !unicast(f->bssid) || equal(p+48,f->bssid,6)) link(f,0,p+48,status,reason);
    }
    return MW_OK;
}
static void window(struct mw_fullmac *f,const struct mw_sdpcm *h)
{ f->flow=h->flow_control; f->limit=h->tx_window; if(((f->limit-f->tx)&255)>64) f->limit=(f->tx+2)&255; }
static mw_result packet(struct mw_fullmac *f,const mw_u8 *raw,unsigned n,int nested)
{
    struct mw_sdpcm h; const mw_u8 *p; unsigned bytes,flags,id,offset,i,total;
    TRY(mw_decode_sdpcm(raw,n,&h)); p=raw+h.offset; bytes=h.length-h.offset;
    if(!nested) window(f,&h);
    if(!bytes && (h.channel==1 || h.channel==2)) return MW_OK; /* Header-only window/flow update. */
    if(h.channel==3) {
        if(nested || !(raw[5]&0x80) || !bytes || bytes%2 || bytes/2>64) return MW_FORMAT;
        for(i=0,total=0;i<bytes/2;i++) { unsigned size=le16(p+2*i); if(size<(i?12u:24u) || size>sizeof(f->glom)-total) return MW_RANGE; f->glom_lengths[i]=(mw_u16)size; total+=size; }
        f->glom_count=bytes/2; f->glom_size=BLOCK(total); return MW_OK;
    }
    if(h.channel==0) {
        if(nested || bytes<16) return MW_FORMAT;
        flags=le32(p+8); id=flags>>16;
        if(!f->waiting || id!=f->reqid || le32(p)!=f->command || (flags&0xf000u)) return MW_OK;
        f->fwer=(flags&1)?le32(p+12):0; f->length=bytes-16;
        if(f->length>sizeof(f->control)) return MW_RANGE;
        copy(f->control,p+16,f->length); f->received=1; return MW_OK;
    }
    if(bytes<4 || (p[0]>>4)!=2) return MW_FORMAT;
    if(p[2]&15) return MW_OK;
    offset=4+4*p[3]; if(offset>bytes) return MW_FORMAT;
    p+=offset; bytes-=offset; if(!bytes) return MW_OK; /* BDC flow signalling without an Ethernet frame. */
    if(h.channel==1) return event(f,p,bytes);
    if(bytes<14 || bytes>MW_ETH_MAX) return MW_FORMAT;
    if(f->cb.ethernet && ((f->port && f->phase==MW_PHASE_ASSOCIATED) ||
       ((f->phase==MW_PHASE_ASSOCIATED || f->phase==MW_PHASE_ASSOCIATING) && be16(p+12)==0x888e)))
        f->cb.ethernet(f->cb.context,p,bytes);
    return MW_OK;
}
/* Discard the rest of the F2 read frame and wait until the device's read frame byte count is zero. */
static mw_result terminate(struct mw_fullmac *f)
{
    mw_u8 value=1,lo=1,hi=1; unsigned i;
    TRY(f->bus.io.direct(f->bus.io.context,1,1,FRAMECTRL,&value));
    for(i=0;i<256;i++) {
        TRY(f->bus.io.direct(f->bus.io.context,1,0,RFRAMEBCHI,&hi));
        TRY(f->bus.io.direct(f->bus.io.context,1,0,RFRAMEBCLO,&lo));
        if(!hi && !lo) return MW_OK;
        f->bus.delay_us(f->bus.io.context,10);
    }
    return MW_TIMEOUT;
}
/* The frame's length could not be trusted, so part of it may still be in the F2 FIFO. */
static mw_result unreadable(struct mw_fullmac *f)
{
    f->rx_dropped++;
    if(++f->rx_fails>=RX_FAIL_LIMIT) return MW_FORMAT;
    return terminate(f);
}
/* As brcmf_sdio_rxfail() after an F2 read I/O error. Stop the CMD53 with the F0 I/O abort; like
   brcmf_sdiod_abort() its result is ignored. Terminate the read frame. With a NAK the dongle sends the
   frame again, and no frame is read until it reports the NAK handled. Other errors, such as a removed
   device, are not recovered. */
static mw_result rx_error(struct mw_fullmac *f,mw_result r,int nak)
{
    mw_u8 asx=2; mw_u32 mail=SMB_NAK;
    if(r!=MW_IO) return r;
    f->rx_errors++; if(!nak) f->rx_dropped++;
    if(++f->rx_fails>=RX_FAIL_LIMIT) return r;
    (void)f->bus.io.direct(f->bus.io.context,0,1,CCCR_ABORT,&asx);
    TRY(terminate(f));
    if(nak) { TRY(mw_register(&f->bus.io,1,f->chip.sdio.base+0x40,&mail)); f->rxskip=1; f->nak_time=now(f); }
    return MW_OK;
}
/* The whole frame was read, so the F2 FIFO is in step: drop content this driver cannot use.
   Firmware failures still stop the adapter. */
static mw_result accept(struct mw_fullmac *f,mw_result r)
{
    f->rx_fails=0;
    if(r==MW_FORMAT || r==MW_RANGE || r==MW_UNSUPPORTED) { f->rx_dropped++; return MW_OK; }
    return r;
}
/* As brcmf_sdio_readframes(): a header, control or event read error asks for the frame again;
   a data or superframe read error drops it (upstream RETRYCHAN and brcmf_sdio_rxglom()). */
static mw_result receive(struct mw_fullmac *f)
{
    unsigned size,tail,i,offset,bytes,count,kind; struct mw_sdpcm h; mw_result r;
    if(f->glom_count) {
        count=f->glom_count; f->glom_count=0;
        r=mw_f2_transfer(&f->bus.io,0,f->glom,f->glom_size); if(r) return rx_error(f,r,0);
        if(mw_decode_sdpcm(f->glom,f->glom_size,&h) || h.channel!=3 || (f->glom[5]&0x80) ||
           BLOCK(h.length)!=f->glom_size || h.offset>=f->glom_lengths[0]) return unreadable(f);
        f->rx_fails=0; window(f,&h); offset=0;
        for(i=0;i<count;i++) { unsigned skip=i?0:h.offset; bytes=f->glom_lengths[i]; kind=f->glom[offset+skip+5]&15;
            r=accept(f,kind==1 || kind==2 ? packet(f,f->glom+offset+skip,bytes-skip,1) : MW_FORMAT);
            if(r) return r;
            offset+=bytes; }
        return MW_OK;
    }
    r=mw_f2_transfer(&f->bus.io,0,f->rx,64); if(r) return rx_error(f,r,1);
    size=le16(f->rx);
    if(!size && !le16(f->rx+2)) { f->pending_rx=0; return MW_EMPTY; }
    if((size^le16(f->rx+2))!=65535 || size<12 || size>MAX_CONTROL+28) return unreadable(f);
    if(size>64) { tail=size-64; tail=tail>512?BLOCK(tail):ALIGN4(tail);
        r=mw_f2_transfer(&f->bus.io,0,f->rx+64,tail); if(r) return rx_error(f,r,(f->rx[5]&15)<2); }
    return accept(f,packet(f,f->rx,size,0));
}
static mw_result poll(struct mw_fullmac *f)
{
    mw_u32 bits=0,mail=0,ack=2; unsigned i; mw_result r;
    TRY(mw_register(&f->bus.io,0,f->chip.sdio.base+0x20,&bits)); bits&=0x200000f0u;
    if(bits) TRY(mw_register(&f->bus.io,1,f->chip.sdio.base+0x20,&bits));
    if(bits&0x20) { mw_u32 current=0; TRY(mw_register(&f->bus.io,0,f->chip.sdio.base+0x20,&current)); f->hwflow=!!(current&0x30); }
    if(bits&0x80) {
        TRY(mw_register(&f->bus.io,0,f->chip.sdio.base+0x4c,&mail)); TRY(mw_register(&f->bus.io,1,f->chip.sdio.base+0x40,&ack));
        if(mail&16) { f->fwer=mail; return MW_FIRMWARE; }
        if(mail&10) { if(((mail>>16)&255)!=4) return MW_UNSUPPORTED; f->ready=1; }
        if(mail&4) f->flow=mail>>24;
        if(mail&HMB_NAKHANDLED) { f->rxskip=0; f->pending_rx=1; }
    }
    if(bits&0x40) f->pending_rx=1;
    /* Frame indications wait while a NAK is outstanding (brcmf_sdio_dpc()). */
    if(f->rxskip) return now(f)-f->nak_time>=NAK_WAIT_MS?MW_TIMEOUT:MW_OK;
    for(i=0;i<32 && f->pending_rx && !f->rxskip;i++) { r=receive(f); if(r==MW_EMPTY) break; if(r) return r; if(f->waiting && f->received) break; }
    return MW_OK;
}
static int credit(struct mw_fullmac *f) { unsigned n=(f->limit-f->tx)&255; return !f->hwflow && n && n<128; }
/* As brcmf_sdio_txfail(): stop the F2 CMD53 with the F0 I/O abort (result ignored, as upstream), terminate
   the write frame, then read the write frame byte count up to three times; upstream goes on either way. */
static mw_result txfail(struct mw_fullmac *f)
{
    mw_u8 asx=2,value=WF_TERM,lo=1,hi=1; unsigned i;
    (void)f->bus.io.direct(f->bus.io.context,0,1,CCCR_ABORT,&asx);
    TRY(f->bus.io.direct(f->bus.io.context,1,1,FRAMECTRL,&value));
    for(i=0;i<3 && (hi || lo);i++) {
        TRY(f->bus.io.direct(f->bus.io.context,1,0,WFRAMEBCHI,&hi));
        TRY(f->bus.io.direct(f->bus.io.context,1,0,WFRAMEBCLO,&lo));
    }
    return MW_OK;
}
/* As brcmf_sdio_tx_ctrlframe() and brcmf_sdio_txpkt(): the sequence number moves on only after a good
   write. After an F2 write I/O error the write is aborted and terminated; a control frame is written again
   with the same sequence number, up to three times in all. MW_IO with *dropped set: the frame was not
   confirmed, and the bus can go on. */
static mw_result transmit(struct mw_fullmac *f,unsigned channel,unsigned bytes,int *dropped)
{
    unsigned len=12+bytes, padded=len>512?BLOCK(len):ALIGN4(len), tries; mw_result r;
    *dropped=0;
    if(padded>sizeof(f->txbuf)) return MW_RANGE;
    TRY(mw_encode_sdpcm(f->txbuf,sizeof(f->txbuf),bytes,channel,f->tx));
    fill(f->txbuf+len,0,padded-len);
    for(tries=0;;tries++) {
        r=mw_f2_transfer(&f->bus.io,1,f->txbuf,padded);
        if(!r) { f->tx=(f->tx+1)&255; f->tx_fails=0; return MW_OK; }
        if(r!=MW_IO) return r;
        f->tx_errors++;
        if(++f->tx_fails>=TX_FAIL_LIMIT) return r;
        TRY(txfail(f));
        if(channel || tries>=TX_RETRIES) { *dropped=1; return r; }
    }
}
static mw_result control(struct mw_fullmac *f,unsigned cmd,int set,const mw_u8 *data,unsigned length)
{
    mw_u8 *p=f->txbuf+12; unsigned on_wire; mw_u32 start=now(f); mw_result r; int dropped;
    if(length>MAX_CONTROL || (set && length>1502)) return MW_RANGE;
    while(!credit(f)) { TRY(poll(f)); if(now(f)-start>=2000) return MW_TIMEOUT; f->bus.delay_us(f->bus.io.context,1000); }
    on_wire=length>1502?1502:length;
    f->reqid=(f->reqid+1)&65535; f->command=cmd; f->fwer=0; f->received=0; f->waiting=1;
    put32(p,cmd); put32(p+4,length); put32(p+8,(f->reqid<<16)|(set?2u:0u)); put32(p+12,0); copy(p+16,data,on_wire);
    r=transmit(f,0,16+on_wire,&dropped); start=now(f);
    while(!r && !f->received) { r=poll(f); if(!r && !f->received) { if(now(f)-start>=2000) r=MW_TIMEOUT; else f->bus.delay_us(f->bus.io.context,1000); } }
    /* A command whose frame could not be written fails on its own and the adapter goes on, as the error
       brcmf_sdio_bus_txctl() returns upstream. */
    f->waiting=0; if(r) return dropped?r:fault(f,r); return f->fwer?MW_FIRMWARE:MW_OK;
}
static mw_result var(struct mw_fullmac *f,const char *name,int set,const mw_u8 *data,unsigned size,unsigned space)
{
    unsigned len=1,needed; while(name[len-1]) len++;
    if(len>MAX_CONTROL || size>MAX_CONTROL-len || space>MAX_CONTROL) return MW_RANGE;
    needed=len+size; if(!set && space>needed) needed=space;
    fill(f->work,0,needed); copy(f->work,name,len); if(size) copy(f->work+len,data,size);
    return control(f,set?263:262,set,f->work,needed);
}
static mw_result num(struct mw_fullmac *f,const char *name,unsigned cmd,mw_u32 value)
{ mw_u8 b[4]; put32(b,value); return name?var(f,name,1,b,4,0):control(f,cmd,1,b,4); }
static mw_result checked_flag(struct mw_fullmac *f,const char *name,unsigned enabled,unsigned width)
{
    mw_u8 value[4]; unsigned readback;
    put32(value,enabled);
    TRY(var(f,name,1,value,width,0)); TRY(var(f,name,0,0,0,width));
    if(f->length<width) return MW_FORMAT;
    readback=width==1?f->control[0]:le32(f->control);
    return readback==enabled?MW_OK:MW_MISMATCH;
}
static mw_result configure(struct mw_fullmac *f,const mw_u8 *mac)
{
    mw_u8 mask[16], tmp[4]={0}; const unsigned ev[]={0,5,6,11,12,16,41,69}; unsigned i; mw_result r;
    TRY(var(f,"cur_etheraddr",1,mac,6,0)); TRY(var(f,"cur_etheraddr",0,0,0,32));
    if(f->length<6 || !equal(mac,f->control,6)) return MW_MISMATCH;
    TRY(var(f,"event_msgs",0,0,0,sizeof(mask))); if(f->length<sizeof(mask)) return MW_FORMAT;
    copy(mask,f->control,sizeof(mask)); for(i=0;i<sizeof(ev)/sizeof(ev[0]);i++) mask[ev[i]/8]|=(mw_u8)(1u<<(ev[i]%8));
    TRY(var(f,"event_msgs",1,mask,sizeof(mask),0));
    r=num(f,"bus:txglom",0,0); if(r && (r!=MW_FIRMWARE || (int)f->fwer!=-23)) return r;
    r=num(f,"sup_wpa",0,0); if(r && (r!=MW_FIRMWARE || (int)f->fwer!=-23)) return r;
    TRY(num(f,"roam_off",0,1)); TRY(num(f,0,20,1)); TRY(num(f,0,86,0));
    TRY(control(f,2,1,tmp,4));
    /* The Windows miniport applies its multicast list and packet filter. OEM allmulti is LE32. */
    return checked_flag(f,"allmulti",1,4);
}
unsigned mw_fullmac_bytes(void) { return sizeof(struct mw_fullmac); }
unsigned mw_phase(const struct mw_fullmac *f) { return f?f->phase:MW_PHASE_DOWN; }
mw_result mw_start(struct mw_fullmac *f,const struct mw_transport *t,const struct mw_callbacks *cb,const struct mw_firmware *fw,const mw_u8 mac[6])
{
    mw_result r; mw_u32 start; static const mw_u8 tmpl[]={0,0x90,0x4c,0x16,0x70,1};
    if(!f || !t || !t->io.direct || !t->io.extended || !t->enable || !t->now_ms || !t->delay_us || !cb || !fw || !mac || !unicast(mac) || equal(mac,tmpl,6)) return MW_RANGE;
    fill(f,0,sizeof(*f)); f->bus=*t; f->cb=*cb; f->tx=255;
    r=mw_chip_boot(&f->chip,t,fw); start=now(f);
    while(!r && !f->ready) { r=poll(f); if(!r && !f->ready) { if(now(f)-start>=3000) r=MW_TIMEOUT; else t->delay_us(t->io.context,1000); } }
    if(!r) r=configure(f,mac);
    if(r) { if(r!=MW_OFFLINE) mw_chip_off(&f->chip,t); return fault(f,r); }
    f->phase=MW_PHASE_READY; return MW_OK;
}
void mw_stop(struct mw_fullmac *f,int surprise)
{
    if(!f || !f->bus.io.direct) return;
    scan_end(f,MW_OFFLINE);
    if(f->phase==MW_PHASE_ASSOCIATED || f->phase==MW_PHASE_ASSOCIATING) link(f,0,f->bssid,0,0);
    if(!surprise) mw_chip_off(&f->chip,&f->bus);
    fill(f,0,sizeof(*f));
}
mw_result mw_service(struct mw_fullmac *f)
{
    mw_result r; if(!usable(f)) return MW_OFFLINE;
    r=poll(f); if(r) return fault(f,r);
    if(f->scanning && now(f)-f->scan_time>30000) scan_end(f,MW_TIMEOUT);
    if(f->phase==MW_PHASE_ASSOCIATING && now(f)-f->join_time>20000) { (void)mw_disconnect(f); if(f->phase==MW_PHASE_ASSOCIATING) link(f,0,f->target,4,0); }
    return MW_OK;
}
static mw_result scan_channel_list(struct mw_fullmac *f,unsigned band,mw_u8 *out,unsigned *written)
{
    mw_u8 query[4+4*MAX_SCAN_CHANNELS]={0};
    unsigned count,i,channel,spec_base; mw_u8 bit;
    *written=0;
    if(!f->ioctl_version) {
        TRY(control(f,WLC_GET_VERSION,0,query,4));
        if(f->length<4) return MW_FORMAT;
        unsigned version=le32(f->control);
        if(version!=1 && version!=2) return MW_UNSUPPORTED;
        f->ioctl_version=version;
    }
    /* Mocha wl_get_valid_channels uses a wl_uint32_list_t with its input capacity in count. */
    put32(query,MAX_SCAN_CHANNELS);
    TRY(control(f,WLC_GET_VALID_CHANNELS,0,query,sizeof(query)));
    if(f->length<4) return MW_FORMAT;
    count=le32(f->control);
    if(count>MAX_SCAN_CHANNELS || count>(f->length-4)/4) return MW_FORMAT;
    /* wl_ch_host_to_driver selects a 20 MHz chanspec with no control sideband. */
    if(f->ioctl_version==1) spec_base=band==MW_SCAN_BAND_2G?0x2b00u:0x1b00u;
    else spec_base=band==MW_SCAN_BAND_2G?0x1000u:0xd000u;
    fill(f->scan_channels,0,sizeof(f->scan_channels));
    for(i=0;i<count;i++) {
        channel=le32(f->control+4+4*i);
        if(!channel || channel>=255) return MW_FORMAT;
        if(channel_band(channel)!=band) continue;
        bit=(mw_u8)(1u<<(channel%8));
        if(f->scan_channels[channel/8]&bit) continue;
        f->scan_channels[channel/8]|=bit;
        put16(out+2*(*written),spec_base|channel);
        ++*written;
    }
    return *written?MW_OK:MW_UNSUPPORTED;
}
mw_result mw_scan_mode(struct mw_fullmac *f,const struct mw_ssid *directed,unsigned bands,int passive)
{
    mw_u8 scan[72+2*MAX_SCAN_CHANNELS+36]={0};
    unsigned count=0,size,n=directed?directed->length:0; mw_result r;
    if(!usable(f)) return MW_OFFLINE;
    if(f->scanning || f->phase==MW_PHASE_ASSOCIATING) return MW_BUSY;
    if(!bands || (bands&~MW_SCAN_BAND_ALL) || n>32 || (passive!=0 && passive!=1)) return MW_RANGE;
    if(bands!=MW_SCAN_BAND_ALL) { TRY(scan_channel_list(f,bands,scan+72,&count)); }
    /* Set the card mode for each scan, including the first active request after a passive scan. */
    TRY(num(f,0,WLC_SET_PASSIVE_SCAN,(unsigned)passive));
    f->scan_id=f->scan_id%65535+1; put32(scan,1); put16(scan+4,1); put16(scan+6,f->scan_id);
    fill(scan+44,255,6); scan[50]=2; scan[51]=passive?WL_SCANFLAGS_PASSIVE:0; fill(scan+52,255,16);
    put32(scan+68,count|(n?1u<<16:0)); size=ALIGN4(72+2*count);
    if(n) { put32(scan+size,n); copy(scan+size+4,directed->bytes,n); size+=36; }
    f->scan_bands=bands; f->scan_ssid.length=n;
    if(n) copy(f->scan_ssid.bytes,directed->bytes,n);
    f->scanning=1; f->scan_time=now(f);
    r=var(f,"escan",1,scan,size,0); if(r) f->scanning=0; return r;
}
mw_result mw_scan_bands(struct mw_fullmac *f,const struct mw_ssid *directed,unsigned bands)
{
    return mw_scan_mode(f,directed,bands,0);
}
mw_result mw_scan(struct mw_fullmac *f,const struct mw_ssid *directed)
{
    return mw_scan_mode(f,directed,MW_SCAN_BAND_ALL,0);
}
static mw_result vendors(struct mw_fullmac *f,int add,const mw_u8 *ies,unsigned n)
{
    mw_u8 cmd[269]; unsigned sz; while(n) { sz=2+ies[1]; fill(cmd,0,12); copy(cmd,add?"add":"del",3); put32(cmd+4,1); put32(cmd+8,0x20); copy(cmd+12,ies,sz); TRY(var(f,"vndr_ie",1,cmd,12+sz,0)); ies+=sz; n-=sz; } return MW_OK;
}
mw_result mw_join(struct mw_fullmac *f,const struct mw_join_params *j)
{
    mw_u8 join[48]={0}, extras[512]; unsigned n,sz,nextra=0,rsn_len=0; const mw_u8 *p,*rsn=0; mw_result r;
    if(!usable(f)) return MW_OFFLINE;
    if(f->phase!=MW_PHASE_READY || f->scanning) return MW_BUSY;
    if(!j || !j->ssid.length || j->ssid.length>32 || (j->security!=MW_OPEN && j->security!=MW_WPA2_CCMP) ||
       (!zero_mac(j->bssid) && !unicast(j->bssid)) || j->ie_size>2304 || (j->ie_size && !j->association_ies) || !ies_ok(j->association_ies,j->ie_size)) return MW_RANGE;
    p=j->association_ies; n=j->ie_size;
    while(n) { sz=2+p[1]; if(p[0]==48) { if(rsn) return MW_FORMAT; rsn=p; rsn_len=sz; }
        if(p[0]==221 && !(sz>=6 && p[2]==0 && p[3]==0x50 && p[4]==0xf2 && (p[5]==1 || p[5]==2))) {
            if(sz>sizeof(extras)-nextra) return MW_RANGE;
            copy(extras+nextra,p,sz); nextra+=sz;
        } n-=sz; p+=sz;
    }
    if(j->security==MW_OPEN && rsn) return MW_FORMAT;
    if(j->security==MW_WPA2_CCMP && !rsn) {
        /* Windows can supply only additional IEs. This request negotiates the selected PSK / CCMP suite. */
        static const mw_u8 personal[]={48,20,1,0,0,15,172,4,1,0,0,15,172,4,1,0,0,15,172,2,0,0};
        rsn=personal; rsn_len=sizeof(personal);
    }
    TRY(vendors(f,0,f->vendor,f->vendor_size)); f->vendor_size=0;
    while(f->vendor_size<nextra) { sz=2+extras[f->vendor_size+1]; TRY(vendors(f,1,extras+f->vendor_size,sz)); copy(f->vendor+f->vendor_size,extras+f->vendor_size,sz); f->vendor_size+=sz; }
    TRY(var(f,"wpaie",1,rsn,rsn_len,0)); TRY(num(f,0,22,0)); TRY(num(f,0,134,j->security?4:0));
    TRY(num(f,"wpa_auth",0,j->security?0x80:0));
    /* OEM wl_iw.c uses one-byte iovars for drop-unencrypted and its EAPOL exception. */
    TRY(checked_flag(f,"rx_unencrypted_eapol",j->security==MW_WPA2_CCMP,1));
    TRY(checked_flag(f,"wsec_restrict",j->security==MW_WPA2_CCMP,1));
    put32(join,j->ssid.length); copy(join+4,j->ssid.bytes,j->ssid.length);
    if(zero_mac(j->bssid)) fill(join+36,255,6); else copy(join+36,j->bssid,6);
    f->phase=MW_PHASE_ASSOCIATING; f->security=j->security; f->port=0; copy(f->target,j->bssid,6); f->join_time=now(f);
    r=control(f,26,1,join,sizeof(join)); if(r && f->phase==MW_PHASE_ASSOCIATING) f->phase=MW_PHASE_READY; return r;
}
static mw_result association(struct mw_fullmac *f,mw_u8 *req,unsigned rc,unsigned *rn,mw_u8 *resp,unsigned sc,unsigned *sn,unsigned *reassoc,int body)
{
    unsigned len[2],fixed[2],bytes,i,prefix,flag; const char *name[]={"assoc_req_ies","assoc_resp_ies"};
    mw_u8 fields[16],peer[6]; mw_u8 *dst[]={req,resp}; unsigned cap[]={rc,sc};
    if(!f || f->phase!=MW_PHASE_ASSOCIATED) return MW_OFFLINE;
    if(!rn || !sn || !reassoc) return MW_RANGE;
    *rn=*sn=*reassoc=0; copy(peer,f->bssid,6); TRY(var(f,"assoc_info",0,0,0,512));
    /* Xiaomi mocha-kk-oss wl_assoc_info_t holds fixed headers. Lengths include those headers. */
    if(f->length<28) return MW_FORMAT;
    len[0]=le32(f->control); len[1]=le32(f->control+4); flag=le32(f->control+8)&1;
    fixed[0]=flag?10:4; fixed[1]=6; copy(fields,f->control+12,sizeof(fields));
    for(i=0;i<2;i++) {
        if(!len[i]) continue;
        if(len[i]<fixed[i] || len[i]>2304) return MW_FORMAT;
        bytes=len[i]-fixed[i]; prefix=body?fixed[i]:0;
        if(bytes+prefix>cap[i] || ((bytes+prefix) && !dst[i])) return MW_RANGE;
        if(prefix) copy(dst[i],fields+(i?10:0),prefix);
        if(bytes) { TRY(var(f,name[i],0,0,0,bytes)); if(f->length<bytes || !ies_ok(f->control,bytes)) return MW_FORMAT; copy(dst[i]+prefix,f->control,bytes); }
    }
    if(f->phase!=MW_PHASE_ASSOCIATED || !equal(peer,f->bssid,6)) return MW_OFFLINE;
    *rn=len[0]?(body?len[0]:len[0]-fixed[0]):0; *sn=len[1]?(body?len[1]:len[1]-fixed[1]):0; *reassoc=flag;
    return MW_OK;
}
mw_result mw_assoc_ies(struct mw_fullmac *f,mw_u8 *req,unsigned rc,unsigned *rn,mw_u8 *resp,unsigned sc,unsigned *sn)
{ unsigned flag; return association(f,req,rc,rn,resp,sc,sn,&flag,0); }
mw_result mw_assoc_frames(struct mw_fullmac *f,mw_u8 *req,unsigned rc,unsigned *rn,mw_u8 *resp,unsigned sc,unsigned *sn,unsigned *reassoc)
{ return association(f,req,rc,rn,resp,sc,sn,reassoc,1); }
mw_result mw_disconnect(struct mw_fullmac *f)
{
    mw_u8 scb[12]={0}; if(!usable(f)) return MW_OFFLINE; if(f->phase==MW_PHASE_READY) return MW_OK;
    put32(scb,3); copy(scb+4,unicast(f->bssid)?f->bssid:f->target,6);
    TRY(control(f,52,1,scb,sizeof(scb)));
    if(f->phase!=MW_PHASE_READY) link(f,0,scb+4,0,3);
    return MW_OK;
}
mw_result mw_set_key(struct mw_fullmac *f,const struct mw_key *k)
{
    mw_u8 key[164]={0}; mw_result r;
    if(!usable(f) || (f->phase!=MW_PHASE_ASSOCIATED && f->phase!=MW_PHASE_ASSOCIATING)) return MW_OFFLINE;
    if(!k || k->index>3 || (k->pairwise && !unicast(k->peer)) || f->security!=MW_WPA2_CCMP) return MW_RANGE;
    put32(key,k->index); if(k->pairwise) copy(key+156,k->peer,6); else put32(key+116,2);
    if(!k->remove) { put32(key+4,16); copy(key+8,k->ccmp,16); put32(key+112,4);
        if(k->has_pn) { put32(key+132,1); copy(key+140,k->receive_pn+2,4); copy(key+144,k->receive_pn,2); }
    }
    r=var(f,"wsec_key",1,key,sizeof(key),0);
    { volatile mw_u8 *p=key; unsigned i; for(i=0;i<sizeof(key);i++) p[i]=0; }
    fill(f->work,0,180); fill(f->txbuf,0,220); fill(f->control,0,f->length); return r;
}
mw_result mw_set_port(struct mw_fullmac *f,int open)
{ if(!f || f->phase!=MW_PHASE_ASSOCIATED) return MW_OFFLINE; f->port=!!open; return MW_OK; }
mw_result mw_send_ethernet(struct mw_fullmac *f,const mw_u8 *p,unsigned n)
{
    mw_result r; int dropped; if(!usable(f)) return MW_OFFLINE; if(!p || n<14 || n>MW_ETH_MAX) return MW_RANGE;
    if((f->phase!=MW_PHASE_ASSOCIATED || !f->port) && !(be16(p+12)==0x888e && (f->phase==MW_PHASE_ASSOCIATED || f->phase==MW_PHASE_ASSOCIATING))) return MW_OFFLINE;
    if(!credit(f) || (f->flow&1)) return MW_NO_CREDIT;
    f->txbuf[12]=0x20; f->txbuf[13]=f->txbuf[14]=f->txbuf[15]=0; copy(f->txbuf+16,p,n);
    /* A data frame that could not be written is dropped and its send fails; the adapter goes on (brcmf_sdio_txpkt()). */
    r=transmit(f,2,n+4,&dropped); return r && !dropped?fault(f,r):r;
}
