#include "pnp.h"
#include <initguid.h>
#include <devpkey.h>

/* setupapi.dll is already a static dependency; the optional export is not. */
static BOOL problem_status(HDEVINFO set, SP_DEVINFO_DATA *dev, DWORD *value) {
    HMODULE dll=GetModuleHandleW(L"setupapi.dll");
    __typeof__(&SetupDiGetDevicePropertyW) get=dll ? (void *)GetProcAddress(dll,"SetupDiGetDevicePropertyW") : NULL;
    DEVPROPTYPE type=0; DWORD bytes=0;
    return get && get(set,dev,&DEVPKEY_Device_ProblemStatus,&type,(BYTE *)value,sizeof(*value),&bytes,0) &&
           type==DEVPROP_TYPE_NTSTATUS && bytes==sizeof(*value);
}
static char *append(char *out,const char *s) { while (*s) *out++=*s++; return out; }
static char *hex32(char *out,DWORD v) {
    out=append(out,"0x");
    for (int shift=28;shift>=0;shift-=4) *out++="0123456789abcdef"[(v>>shift)&15];
    return out;
}
static char *dec32(char *out,DWORD v) {
    char digits[10]; unsigned n=0;
    do { digits[n++]=(char)('0'+v%10); v/=10; } while (v);
    while (n) *out++=digits[--n];
    return out;
}
void pnp_detail(HDEVINFO set,SP_DEVINFO_DATA *dev,enum PnpRole role,PnpSample cm) {
    DWORD saved=GetLastError(),value=0;
    /* A class/service failure bypassed the gate's CM read. Never reread an attempted sample. */
    if (!cm.attempted) cm.cr=CM_Get_DevNode_Status(&cm.flags,&cm.problem,dev->DevInst,0);
    BOOL have_status=problem_status(set,dev,&value);
    const char *tag=role==PNP_HOST?"HOST":role==PNP_F1?"F1":"F2";
    char buf[sizeof("PNP HOST flags=0xffffffff problem=4294967295 status=0xffffffff\r\n")];
    char *p=append(append(buf,"PNP "),tag);
    p=append(p," flags="); p=cm.cr==CR_SUCCESS?hex32(p,cm.flags):append(p,"NA");
    p=append(p," problem="); p=cm.cr==CR_SUCCESS?dec32(p,cm.problem):append(p,"NA");
    p=append(p," status="); p=have_status?hex32(p,value):append(p,"NA");
    *p++='\r'; *p++='\n'; DWORD written;
    /* Best effort, separate from the mandatory legacy stdout gate in main.c. */
    (void)WriteFile(GetStdHandle(STD_OUTPUT_HANDLE),buf,(DWORD)(p-buf),&written,NULL);
    SetLastError(saved);
}
