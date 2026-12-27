#include "sdbus_io.h"
static const GUID f2_class=MW_F2_GUID;
static NTSTATUS complete(PDEVICE_OBJECT device,PIRP irp,PVOID context)
{
    UNREFERENCED_PARAMETER(device); UNREFERENCED_PARAMETER(irp); KeSetEvent((PKEVENT)context,IO_NO_INCREMENT,FALSE);
    return STATUS_MORE_PROCESSING_REQUIRED; /* Caller owns IRP until completion, including cancel races. */
}
static NTSTATUS call(PDEVICE_OBJECT device,PFILE_OBJECT file,MW_F2_REQUEST *request,volatile LONG *cancelled)
{
    KEVENT done; PIO_STACK_LOCATION next; PIRP irp; LARGE_INTEGER slice; NTSTATUS st; ULONG waits=0;
    if(InterlockedCompareExchange(cancelled,0,0)) return STATUS_CANCELLED;
    irp=IoAllocateIrp(device->StackSize,FALSE); if(!irp) return STATUS_INSUFFICIENT_RESOURCES;
    KeInitializeEvent(&done,NotificationEvent,FALSE); request->size=sizeof(*request); request->result=MW_OFFLINE;
    irp->RequestorMode=KernelMode; irp->Tail.Overlay.Thread=PsGetCurrentThread();
    next=IoGetNextIrpStackLocation(irp); next->MajorFunction=IRP_MJ_INTERNAL_DEVICE_CONTROL; next->FileObject=file;
    next->Parameters.DeviceIoControl.IoControlCode=MW_F2_CALL;
    next->Parameters.DeviceIoControl.InputBufferLength=sizeof(*request); next->Parameters.DeviceIoControl.Type3InputBuffer=request;
    IoSetCompletionRoutine(irp,complete,&done,TRUE,TRUE,TRUE); (void)IoCallDriver(device,irp);
    slice.QuadPart=-500000; /* 50 ms, stack / request buffers survive cancellation until completion. */
    for(;;) { st=KeWaitForSingleObject(&done,Executive,KernelMode,FALSE,&slice); if(st==STATUS_SUCCESS) { st=irp->IoStatus.Status; break; }
        if(++waits>=100 || InterlockedCompareExchange(cancelled,0,0)) { IoCancelIrp(irp); KeWaitForSingleObject(&done,Executive,KernelMode,FALSE,NULL);
            st=waits>=100?STATUS_IO_TIMEOUT:STATUS_CANCELLED; break; } }
    IoFreeIrp(irp); return st;
}
static NTSTATUS sibling(MW_WIN_BUS *b,PDEVICE_OBJECT pdo)
{
    WCHAR parent[MW_PARENT_CHARS]; UNICODE_STRING own,peer,path; PWSTR list=NULL,p; NTSTATUS st;
    PFILE_OBJECT file; PDEVICE_OBJECT device; MW_F2_REQUEST req={0};
    st=mw_sd_parent(pdo,parent); if(!NT_SUCCESS(st)) return st;
    RtlInitUnicodeString(&own,parent); st=IoGetDeviceInterfaces(&f2_class,NULL,0,&list); if(!NT_SUCCESS(st)) return st;
    st=STATUS_DEVICE_NOT_READY;
    for(p=list; *p;) {
        RtlInitUnicodeString(&path,p); p+=path.Length/sizeof(WCHAR)+1;
        st=IoGetDeviceObjectPointer(&path,FILE_READ_DATA,&file,&device); if(!NT_SUCCESS(st)) break;
        req.operation=MW_F2_IDENTIFY; st=call(device,file,&req,&b->cancelled);
        if(!NT_SUCCESS(st) || req.result!=MW_OK) { ObDereferenceObject(file); if(NT_SUCCESS(st)) st=STATUS_DEVICE_NOT_READY; break; }
        RtlInitUnicodeString(&peer,req.parent);
        if(RtlEqualUnicodeString(&own,&peer,TRUE)) {
            if(b->f2_file) { ObDereferenceObject(file); st=STATUS_OBJECT_NAME_COLLISION; break; }
            b->f2_file=file; b->f2_device=device;
        } else ObDereferenceObject(file);
        st=b->f2_file?STATUS_SUCCESS:STATUS_DEVICE_NOT_READY;
    }
    ExFreePool(list); return st;
}
static mw_result remote(MW_WIN_BUS *b,MW_F2_REQUEST *req)
{
    NTSTATUS st=call(b->f2_device,b->f2_file,req,&b->cancelled);
    if(!NT_SUCCESS(st)) { b->lastStatus=st; return MW_OFFLINE; } return req->result;
}
/* brcmf_sdiod_abort(): CMD52 write of ASx=2 (F2) to the F0 CCCR I/O abort register 6. The shared
   SdBus helper, also linked into the F2 package, writes only IOEx on F0; this F1 path sends just this
   one value. Any other value, RES (bit 3, card reset) included, is refused. */
static mw_result abort_f2(MW_WIN_BUS *b)
{
    SDBUS_REQUEST_PACKET request={0}; SD_RW_DIRECT_ARGUMENT arg={0}; NTSTATUS st;
    SDCMD_DESCRIPTOR desc={SDCMD_IO_RW_DIRECT,SDCC_STANDARD,SDTD_WRITE,SDTT_CMD_ONLY,SDRT_5};
    arg.u.bits.WriteToDevice=1; arg.u.bits.Function=0; arg.u.bits.Address=6; arg.u.bits.Data=2;
    request.RequestFunction=SDRF_DEVICE_COMMAND; request.Parameters.DeviceCommand.CmdDesc=desc;
    request.Parameters.DeviceCommand.Argument=arg.u.AsULONG;
    st=SdBusSubmitRequest(b->f1.bus.Context,&request);
    if(NT_SUCCESS(st) && (request.ResponseLength<2 || (request.ResponseData.AsULONG[0]&0xcb00u))) st=STATUS_DEVICE_PROTOCOL_ERROR;
    if(NT_SUCCESS(st)) return MW_OK;
    b->lastStatus=st; return MW_IO;
}
static mw_result direct(void *ctx,unsigned fn,int write,mw_u32 addr,mw_u8 *v)
{
    MW_WIN_BUS *b=ctx; mw_result r; if(InterlockedCompareExchange(&b->cancelled,0,0)) return MW_OFFLINE;
    if(!fn && write && addr==6) return *v==2?abort_f2(b):MW_RANGE;
    r=mw_sd_direct(&b->f1,fn,write,addr,v); if(r) b->lastStatus=b->f1.lastStatus; return r;
}
static mw_result extended(void *ctx,unsigned fn,int write,int increment,mw_u32 addr,mw_u8 *data,unsigned n)
{
    MW_WIN_BUS *b=ctx; MW_F2_REQUEST req={0}; mw_result r;
    if(InterlockedCompareExchange(&b->cancelled,0,0)) return MW_OFFLINE;
    if(fn==1) { r=mw_sd_extended(&b->f1,fn,write,increment,addr,data,n); if(r) b->lastStatus=b->f1.lastStatus; return r; }
    if(fn!=2 || addr!=0x8000 || !n || n>32768 || (!write && increment) || (write && !increment)) return MW_RANGE;
    req.operation=MW_F2_FIFO; req.write=!!write; req.increment=!!increment; req.bytes=n; req.buffer=data; return remote(b,&req);
}
static mw_result enable(void *ctx,unsigned fn,int enabled)
{
    MW_WIN_BUS *b=ctx; MW_F2_REQUEST req={0}; mw_result r;
    if(InterlockedCompareExchange(&b->cancelled,0,0)) return MW_OFFLINE;
    if(fn==1) { r=mw_sd_enable(&b->f1,enabled); if(r) b->lastStatus=b->f1.lastStatus; return r; }
    if(fn!=2) return MW_RANGE; req.operation=MW_F2_ENABLE; req.write=!!enabled; return remote(b,&req);
}
NTSTATUS mw_win_open(MW_WIN_BUS *b,PDEVICE_OBJECT pdo,PDEVICE_OBJECT lower,struct mw_transport *out)
{
    NTSTATUS st; if(!b || !pdo || !lower || !out || KeGetCurrentIrql()!=PASSIVE_LEVEL) return STATUS_INVALID_PARAMETER;
    if(b->f2_file || b->f1.bus.Context) return STATUS_INVALID_DEVICE_STATE;
    if(InterlockedCompareExchange(&b->cancelled,0,0)) return STATUS_CANCELLED;
    st=sibling(b,pdo); if(NT_SUCCESS(st)) st=mw_sd_open(&b->f1,pdo,lower,1);
    if(!NT_SUCCESS(st)) { mw_win_close(b); b->lastStatus=st; return st; }
    out->io.context=b; out->io.direct=direct; out->io.extended=extended; out->enable=enable;
    out->now_ms=mw_sd_now; out->delay_us=mw_sd_delay; b->lastStatus=STATUS_SUCCESS; return STATUS_SUCCESS;
}
void mw_win_cancel(MW_WIN_BUS *b) { InterlockedExchange(&b->cancelled,1); }
void mw_win_close(MW_WIN_BUS *b)
{
    mw_sd_close(&b->f1); if(b->f2_file) ObDereferenceObject(b->f2_file); b->f2_file=NULL; b->f2_device=NULL;
}
