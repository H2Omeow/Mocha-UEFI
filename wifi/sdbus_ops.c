#include <ntddk.h>
#include <initguid.h>
#include <devpkey.h>
#include "sdbus_ops.h"
NTSTATUS mw_sd_property(MW_SD_FN *ctx, int write, SDBUS_PROPERTY property, void *data, ULONG size)
{
    SDBUS_REQUEST_PACKET request = {0};
    request.RequestFunction = write ? SDRF_SET_PROPERTY : SDRF_GET_PROPERTY;
    request.Parameters.GetSetProperty.Property = property;
    request.Parameters.GetSetProperty.Buffer = data;
    request.Parameters.GetSetProperty.Length = size;
    return SdBusSubmitRequest(ctx->bus.Context, &request);
}

static mw_result submit(MW_SD_FN *ctx, SDBUS_REQUEST_PACKET *request)
{
    NTSTATUS status = SdBusSubmitRequest(ctx->bus.Context, request);
    if (NT_SUCCESS(status) && (request->ResponseLength < 2 || (request->ResponseData.AsULONG[0] & 0xcb00u)))
        status = STATUS_DEVICE_PROTOCOL_ERROR;
    if (NT_SUCCESS(status)) return MW_OK;
    ctx->lastStatus = status;
    if (status==STATUS_DEVICE_REMOVED || status==STATUS_NO_SUCH_DEVICE ||
        status==STATUS_DEVICE_NOT_CONNECTED || status==STATUS_DELETE_PENDING || status==STATUS_CANCELLED) return MW_OFFLINE;
    return MW_IO;
}

mw_result mw_sd_direct(void *context, unsigned fn, int write, mw_u32 address, mw_u8 *value)
{
    MW_SD_FN *ctx = context;
    SDBUS_REQUEST_PACKET request = {0};
    SD_RW_DIRECT_ARGUMENT arg = {0};
    SDCMD_DESCRIPTOR desc = {SDCMD_IO_RW_DIRECT, SDCC_STANDARD, SDTD_READ, SDTT_CMD_ONLY, SDRT_5};
    mw_result result;
    if (address > 0x1ffffu || (fn && fn != ctx->function) || (!fn && write && address != 2)) return MW_RANGE;
    desc.TransferDirection = write ? SDTD_WRITE : SDTD_READ;
    arg.u.bits.WriteToDevice = !!write; arg.u.bits.Function = fn; arg.u.bits.Address = address;
    if (write) arg.u.bits.Data = *value;
    request.RequestFunction = SDRF_DEVICE_COMMAND;
    request.Parameters.DeviceCommand.CmdDesc = desc;
    request.Parameters.DeviceCommand.Argument = arg.u.AsULONG;
    result = submit(ctx, &request);
    if (!result && !write) *value = request.ResponseData.AsUCHAR[0];
    return result;
}

mw_result mw_sd_extended(void *context, unsigned fn, int write, int increment,
                          mw_u32 address, mw_u8 *data, unsigned size)
{
    MW_SD_FN *ctx = context;
    SDBUS_REQUEST_PACKET request = {0};
    SD_RW_EXTENDED_ARGUMENT arg = {0};
    SDCMD_DESCRIPTOR desc = {SDCMD_IO_RW_EXTENDED, SDCC_STANDARD, SDTD_READ, SDTT_SINGLE_BLOCK, SDRT_5};
    void *buffer;
    PMDL mdl;
    mw_result result;
    if (!fn || fn != ctx->function || !size || address > 0x1ffffu || (increment && size > 0x20000u - address))
        return MW_RANGE;
    if (size <= 512) arg.u.bits.Count = size & 511u;
    else {
        if (!ctx->block || size % ctx->block || size / ctx->block > 511u) return MW_RANGE;
        arg.u.bits.BlockMode = 1; arg.u.bits.Count = size / ctx->block;
        desc.TransferType = SDTT_MULTI_BLOCK_NO_CMD12;
    }
    buffer = ExAllocatePoolWithTag(NonPagedPoolNx, size, '4wcM');
    if (!buffer) { ctx->lastStatus = STATUS_INSUFFICIENT_RESOURCES; return MW_IO; }
    mdl = IoAllocateMdl(buffer, size, FALSE, FALSE, NULL);
    if (!mdl) {
        ExFreePoolWithTag(buffer, '4wcM'); ctx->lastStatus = STATUS_INSUFFICIENT_RESOURCES; return MW_IO;
    }
    if (write) RtlCopyMemory(buffer, data, size);
    MmBuildMdlForNonPagedPool(mdl);
    desc.TransferDirection = write ? SDTD_WRITE : SDTD_READ;
    arg.u.bits.WriteToDevice = !!write; arg.u.bits.Function = fn; arg.u.bits.OpCode = !!increment; arg.u.bits.Address = address;
    request.RequestFunction = SDRF_DEVICE_COMMAND;
    request.Parameters.DeviceCommand.CmdDesc = desc;
    request.Parameters.DeviceCommand.Argument = arg.u.AsULONG;
    request.Parameters.DeviceCommand.Mdl = mdl;
    request.Parameters.DeviceCommand.Length = size;
    result = submit(ctx, &request);
    if (!result && request.Information != size) { ctx->lastStatus = STATUS_DEVICE_DATA_ERROR; result = MW_IO; }
    if (!result && !write) RtlCopyMemory(data, buffer, size);
    IoFreeMdl(mdl); ExFreePoolWithTag(buffer, '4wcM');
    return result;
}


NTSTATUS mw_sd_parent(PDEVICE_OBJECT pdo,WCHAR parent[MW_PARENT_CHARS])
{
    ULONG bytes=0; DEVPROPTYPE kind=0; NTSTATUS st;
    st=IoGetDevicePropertyData(pdo,&DEVPKEY_Device_Parent,LOCALE_NEUTRAL,0,MW_PARENT_CHARS*sizeof(WCHAR),parent,&bytes,&kind);
    if(!NT_SUCCESS(st)) return st;
    if(kind!=DEVPROP_TYPE_STRING || bytes<2*sizeof(WCHAR) || bytes>MW_PARENT_CHARS*sizeof(WCHAR) ||
       bytes%sizeof(WCHAR) || parent[bytes/sizeof(WCHAR)-1]) return STATUS_DEVICE_CONFIGURATION_ERROR;
    return STATUS_SUCCESS;
}
void mw_sd_delay(void *unused,unsigned us)
{
    LARGE_INTEGER d; UNREFERENCED_PARAMETER(unused);
    if(us<=50) KeStallExecutionProcessor(us);
    else { d.QuadPart=-(LONGLONG)us*10; KeDelayExecutionThread(KernelMode,FALSE,&d); }
}
mw_u32 mw_sd_now(void *unused) { UNREFERENCED_PARAMETER(unused); return (mw_u32)(KeQueryInterruptTime()/10000u); }
void mw_sd_close(MW_SD_FN *s)
{ if(s->bus.InterfaceDereference) s->bus.InterfaceDereference(s->bus.Context); RtlZeroMemory(s,sizeof(*s)); }
NTSTATUS mw_sd_open(MW_SD_FN *s,PDEVICE_OBJECT pdo,PDEVICE_OBJECT lower,UCHAR expected)
{
    SDBUS_INTERFACE_PARAMETERS params={0}; NTSTATUS st; USHORT block=512;
    RtlZeroMemory(s,sizeof(*s)); st=SdBusOpenInterface(pdo,&s->bus,sizeof(s->bus),SDBUS_INTERFACE_VERSION);
    if(!NT_SUCCESS(st)) return st;
    st=mw_sd_property(s,0,SDP_FUNCTION_NUMBER,&s->function,sizeof(s->function));
    if(NT_SUCCESS(st) && s->function!=expected) st=STATUS_DEVICE_CONFIGURATION_ERROR;
    if(NT_SUCCESS(st)) { params.Size=sizeof(params); params.TargetObject=lower; params.SdioFlags=SDIO_FLAG_DO_NOT_MANAGE_IO_ENABLE;
        st=s->bus.InitializeInterface(s->bus.Context,&params); }
    if(NT_SUCCESS(st) && expected==2) st=mw_sd_property(s,1,SDP_FUNCTION_BLOCK_LENGTH,&block,sizeof(block));
    if(NT_SUCCESS(st)) st=mw_sd_property(s,0,SDP_FUNCTION_BLOCK_LENGTH,&s->block,sizeof(s->block));
    if(NT_SUCCESS(st) && expected==2 && s->block!=512) st=STATUS_DEVICE_CONFIGURATION_ERROR;
    if(!NT_SUCCESS(st)) mw_sd_close(s);
    return st;
}
mw_result mw_sd_enable(MW_SD_FN *s,int enabled)
{
    struct mw_io io={s,mw_sd_direct,mw_sd_extended};
    return mw_cccr_enable(&io,s->function,enabled,mw_sd_now,mw_sd_delay);
}
