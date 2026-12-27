#include "sdbus_io.h"
extern const mw_u8 mw_fw_first[],mw_fw_limit[],mw_nvram_first[],mw_nvram_limit[];
unsigned mw_stock_nvram_bytes(void) { return (unsigned)(mw_nvram_limit-mw_nvram_first); }
mw_result mw_stock_image(const mw_u8 mac[6],mw_u8 *nvram,unsigned capacity,struct mw_firmware *out)
{
    static const char hex[]="0123456789abcdef", prefix[]="macaddr=", templ[]="00:90:4c:16:70:01";
    unsigned i,j,n=mw_stock_nvram_bytes(),found=0,nonzero=0;
    if(!mac || !nvram || !out || capacity<n || n<32 || (mac[0]&1)) return MW_RANGE;
    for(i=0;i<6;i++) nonzero|=mac[i]; if(!nonzero) return MW_RANGE;
    RtlCopyMemory(nvram,mw_nvram_first,n);
    for(i=0;i+26<=n-4;i++) if((!i || !nvram[i-1]) && RtlCompareMemory(nvram+i,prefix,8)==8) {
        if(RtlCompareMemory(nvram+i+8,templ,17)!=17 || nvram[i+25]) return MW_FORMAT;
        for(j=0;j<6;j++) { nvram[i+8+j*3]=hex[mac[j]>>4]; nvram[i+9+j*3]=hex[mac[j]&15]; }
        if(RtlCompareMemory(nvram+i+8,templ,17)==17) return MW_RANGE;
        found++;
    }
    if(found!=1) return MW_FORMAT;
    out->code=mw_fw_first; out->code_size=(unsigned)(mw_fw_limit-mw_fw_first); out->nvram=nvram; out->nvram_size=n; return MW_OK;
}
