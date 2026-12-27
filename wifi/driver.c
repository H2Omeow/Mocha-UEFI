#include <ntddk.h>
#include <wdf.h>
#include "sdbus_ops.h"
#include "probe_abi.h"
static const GUID F2=MW_F2_GUID,Probe=MW_INTERFACE_GUID;
typedef struct { MW_SD_FN sd; WDFWAITLOCK lock; BOOLEAN online; ULONG irq; WCHAR parent[MW_PARENT_CHARS]; struct mw_snapshot snapshot; } FUNCTION;
WDF_DECLARE_CONTEXT_TYPE_WITH_NAME(FUNCTION,Ctx)
DRIVER_INITIALIZE DriverEntry;
EVT_WDF_DRIVER_DEVICE_ADD Add;
EVT_WDF_DEVICE_PREPARE_HARDWARE Prepare;
EVT_WDF_DEVICE_RELEASE_HARDWARE Release;
EVT_WDF_DEVICE_D0_ENTRY D0;
EVT_WDF_DEVICE_D0_EXIT ExitD0;
EVT_WDF_IO_QUEUE_IO_DEVICE_CONTROL Query;
EVT_WDF_IO_QUEUE_IO_INTERNAL_DEVICE_CONTROL F2Control;
NTSTATUS Prepare(WDFDEVICE d,WDFCMRESLIST raw,WDFCMRESLIST resources)
{
    FUNCTION *c=Ctx(d); unsigned i; NTSTATUS st; UNREFERENCED_PARAMETER(raw); c->irq=0;
    for(i=0;i<WdfCmResourceListGetCount(resources);i++) { PCM_PARTIAL_RESOURCE_DESCRIPTOR r=WdfCmResourceListGetDescriptor(resources,i); if(r && r->Type==CmResourceTypeInterrupt) c->irq++; }
    st=mw_sd_parent(WdfDeviceWdmGetPhysicalDevice(d),c->parent); if(!NT_SUCCESS(st)) return st;
    return mw_sd_open(&c->sd,WdfDeviceWdmGetPhysicalDevice(d),WdfDeviceWdmGetAttachedDevice(d),2);
}
NTSTATUS D0(WDFDEVICE d,WDF_POWER_DEVICE_STATE previous)
{
    FUNCTION *c=Ctx(d); struct mw_io io={&c->sd,mw_sd_direct,mw_sd_extended}; struct mw_snapshot *s=&c->snapshot;
    struct mw_cis common,fn; mw_u8 val; mw_u32 *fields[]={&s->cccr_revision,&s->io_enable,&s->io_ready,&s->interrupt_enable};
    const unsigned addr[]={0,2,3,4}; unsigned i; mw_result r; NTSTATUS st=STATUS_DEVICE_CONFIGURATION_ERROR;
    UNREFERENCED_PARAMETER(previous); WdfWaitLockAcquire(c->lock,NULL); RtlZeroMemory(s,sizeof(*s));
    s->size=sizeof(*s); s->version=MW_ABI; s->function=2; s->irq_resources=c->irq; s->block_length=c->sd.block; s->chip_status=MW_EMPTY;
    s->common_status=mw_read_cis(&io,0,&common); s->function_status=mw_read_cis(&io,2,&fn);
    s->common_pointer=common.address; s->common_vendor=common.vendor; s->common_product=common.product;
    s->function_pointer=fn.address; s->function_vendor=fn.vendor; s->function_product=fn.product;
    for(i=0;i<4;i++) { r=mw_sd_direct(&c->sd,0,0,addr[i],&val); if(r) { s->cccr_status=r; break; } *fields[i]=val; }
    s->bus_status=c->sd.lastStatus;
    if(!s->cccr_status && !s->common_status && common.vendor==MW_VENDOR && common.product==MW_DEVICE &&
        ((int)s->function_status==MW_EMPTY || (!s->function_status && fn.vendor==MW_VENDOR && fn.product==MW_DEVICE))) { c->online=TRUE; st=STATUS_SUCCESS; }
    WdfWaitLockRelease(c->lock); return st;
}
NTSTATUS ExitD0(WDFDEVICE d,WDF_POWER_DEVICE_STATE target)
{
    FUNCTION *c=Ctx(d); UNREFERENCED_PARAMETER(target); WdfWaitLockAcquire(c->lock,NULL); c->online=FALSE; WdfWaitLockRelease(c->lock); return STATUS_SUCCESS;
}
NTSTATUS Release(WDFDEVICE d,WDFCMRESLIST list)
{
    FUNCTION *c=Ctx(d); UNREFERENCED_PARAMETER(list); WdfWaitLockAcquire(c->lock,NULL); c->online=FALSE; mw_sd_close(&c->sd); WdfWaitLockRelease(c->lock); return STATUS_SUCCESS;
}
void Query(WDFQUEUE q,WDFREQUEST w,size_t out,size_t in,ULONG code)
{
    FUNCTION *c=Ctx(WdfIoQueueGetDevice(q)); NTSTATUS st=STATUS_INVALID_DEVICE_REQUEST; struct mw_snapshot *s;
    UNREFERENCED_PARAMETER(in); UNREFERENCED_PARAMETER(out);
    if(code==MW_IOCTL_STATUS) { st=WdfRequestRetrieveOutputBuffer(w,sizeof(*s),(PVOID *)&s,NULL); if(NT_SUCCESS(st)) {
        WdfWaitLockAcquire(c->lock,NULL); *s=c->snapshot; WdfWaitLockRelease(c->lock);
        WdfRequestCompleteWithInformation(w,STATUS_SUCCESS,sizeof(*s)); return; } }
    WdfRequestComplete(w,st);
}
void F2Control(WDFQUEUE q,WDFREQUEST w,size_t out,size_t in,ULONG code)
{
    FUNCTION *c=Ctx(WdfIoQueueGetDevice(q)); PIRP irp=WdfRequestWdmGetIrp(w); MW_F2_REQUEST *r; NTSTATUS st=STATUS_INVALID_DEVICE_REQUEST;
    UNREFERENCED_PARAMETER(out);
    if(code!=MW_F2_CALL || WdfRequestGetRequestorMode(w)!=KernelMode || in!=sizeof(*r)) { WdfRequestComplete(w,st); return; }
    r=IoGetCurrentIrpStackLocation(irp)->Parameters.DeviceIoControl.Type3InputBuffer;
    if(!r || r->size!=sizeof(*r)) { WdfRequestComplete(w,STATUS_INVALID_PARAMETER); return; }
    WdfWaitLockAcquire(c->lock,NULL); r->result=MW_OFFLINE;
    if(!c->online) st=STATUS_DEVICE_NOT_READY;
    else if(irp->Cancel) st=STATUS_CANCELLED;
    else switch(r->operation) {
    case MW_F2_IDENTIFY: RtlCopyMemory(r->parent,c->parent,sizeof(c->parent)); r->result=MW_OK; st=STATUS_SUCCESS; break;
    case MW_F2_ENABLE: r->result=mw_sd_enable(&c->sd,!!r->write); st=STATUS_SUCCESS; break;
    case MW_F2_FIFO:
        if(r->buffer && r->bytes && r->bytes<=32768 && !(r->bytes&3) && !!r->increment==!!r->write) {
            r->result=mw_sd_extended(&c->sd,2,!!r->write,!!r->increment,0x8000,r->buffer,r->bytes); st=STATUS_SUCCESS;
        } break;
    }
    WdfWaitLockRelease(c->lock); WdfRequestComplete(w,st);
}
NTSTATUS Add(WDFDRIVER driver,PWDFDEVICE_INIT init)
{
    WDFDEVICE d; WDF_PNPPOWER_EVENT_CALLBACKS p; WDF_OBJECT_ATTRIBUTES a; WDF_IO_QUEUE_CONFIG q; NTSTATUS st; UNREFERENCED_PARAMETER(driver);
    WDF_PNPPOWER_EVENT_CALLBACKS_INIT(&p); p.EvtDevicePrepareHardware=Prepare; p.EvtDeviceReleaseHardware=Release; p.EvtDeviceD0Entry=D0; p.EvtDeviceD0Exit=ExitD0;
    WdfDeviceInitSetPnpPowerEventCallbacks(init,&p); WDF_OBJECT_ATTRIBUTES_INIT_CONTEXT_TYPE(&a,FUNCTION); a.ExecutionLevel=WdfExecutionLevelPassive;
    st=WdfDeviceCreate(&init,&a,&d); if(!NT_SUCCESS(st)) return st;
    WDF_OBJECT_ATTRIBUTES_INIT(&a); a.ParentObject=d; st=WdfWaitLockCreate(&a,&Ctx(d)->lock); if(!NT_SUCCESS(st)) return st;
    st=WdfDeviceCreateDeviceInterface(d,&F2,NULL); if(!NT_SUCCESS(st)) return st;
    st=WdfDeviceCreateDeviceInterface(d,&Probe,NULL); if(!NT_SUCCESS(st)) return st;
    WDF_IO_QUEUE_CONFIG_INIT_DEFAULT_QUEUE(&q,WdfIoQueueDispatchSequential); q.PowerManaged=WdfFalse;
    q.EvtIoDeviceControl=Query; q.EvtIoInternalDeviceControl=F2Control;
    return WdfIoQueueCreate(d,&q,WDF_NO_OBJECT_ATTRIBUTES,WDF_NO_HANDLE);
}
NTSTATUS DriverEntry(PDRIVER_OBJECT object,PUNICODE_STRING path)
{ WDF_DRIVER_CONFIG c; WDF_DRIVER_CONFIG_INIT(&c,Add); return WdfDriverCreate(object,path,WDF_NO_OBJECT_ATTRIBUTES,&c,WDF_NO_HANDLE); }
