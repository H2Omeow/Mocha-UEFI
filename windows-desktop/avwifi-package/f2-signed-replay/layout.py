"""Compile only data-layout expressions for Thumb/Windows, never driver code."""
from hashlib import sha256
import json
from pathlib import Path
import re
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
VERSION = '10.0.17763.0'
WDK = ROOT / '.deps/wdk-rs5'
WDF = ROOT / 'touch/vhf/.build/kmdf-1.21/Include/wdf/kmdf/1.21'
CC = ROOT / 'desktop/.build/tools/usr/bin/clang-18'
WIFI = ROOT / 'wifi'

CALLS = '''DriverCreate DeviceInitSetPnpPowerEventCallbacks DeviceCreate WaitLockCreate
DeviceCreateDeviceInterface IoQueueCreate ObjectGetTypedContextWorker CmResourceListGetCount
CmResourceListGetDescriptor DeviceWdmGetPhysicalDevice DeviceWdmGetAttachedDevice WaitLockAcquire
WaitLockRelease IoQueueGetDevice RequestRetrieveOutputBuffer RequestWdmGetIrp RequestGetRequestorMode
RequestComplete RequestCompleteWithInformation'''.split()
SNAP = '''size version function cccr_revision io_enable io_ready interrupt_enable common_pointer
common_vendor common_product function_pointer function_vendor function_product chip_id block_length
irq_resources common_status function_status chip_status bus_status cccr_status'''.split()
FIELDS = {
    'MW_F2_REQUEST':'size operation write increment bytes result buffer parent',
    'struct mw_snapshot':' '.join(SNAP),
    'IRP':'RequestorMode Cancel StackCount CurrentLocation Tail.Overlay.CurrentStackLocation IoStatus.Status IoStatus.Information UserIosb',
    'IO_STACK_LOCATION':'MajorFunction MinorFunction Control Parameters.DeviceIoControl.OutputBufferLength Parameters.DeviceIoControl.IoControlCode Parameters.DeviceIoControl.InputBufferLength Parameters.DeviceIoControl.Type3InputBuffer Parameters.QueryInterface.InterfaceType Parameters.QueryInterface.Size Parameters.QueryInterface.Version Parameters.QueryInterface.Interface CompletionRoutine Context',
    'DEVICE_OBJECT':'StackSize', 'DRIVER_OBJECT':'DriverUnload',
    'SDBUS_INTERFACE_STANDARD':'Size Version Context InterfaceDereference InitializeInterface',
    'SDBUS_INTERFACE_PARAMETERS':'Size SdioFlags TargetObject DeviceGeneratesInterrupts CallbackRoutine',
    'SDBUS_REQUEST_PACKET':'RequestFunction Information ResponseData ResponseLength Parameters.GetSetProperty.Property Parameters.GetSetProperty.Buffer Parameters.GetSetProperty.Length Parameters.DeviceCommand.CmdDesc Parameters.DeviceCommand.Argument Parameters.DeviceCommand.Mdl Parameters.DeviceCommand.Length',
    'SDCMD_DESCRIPTOR':'Cmd CmdClass TransferDirection TransferType ResponseType',
    'WDF_DRIVER_CONFIG':'Size EvtDriverDeviceAdd',
    'WDF_OBJECT_ATTRIBUTES':'ExecutionLevel ParentObject ContextTypeInfo',
    'WDF_OBJECT_CONTEXT_TYPE_INFO':'ContextSize',
    'WDF_PNPPOWER_EVENT_CALLBACKS':'Size EvtDevicePrepareHardware EvtDeviceReleaseHardware EvtDeviceD0Entry EvtDeviceD0Exit EvtDeviceSurpriseRemoval',
    'WDF_IO_QUEUE_CONFIG':'Size DispatchType DefaultQueue PowerManaged EvtIoDeviceControl EvtIoInternalDeviceControl',
    'CM_PARTIAL_RESOURCE_DESCRIPTOR':'Type', 'UNICODE_STRING':'Length MaximumLength Buffer',
}
CONSTS = '''MW_F2_CALL MW_IOCTL_STATUS MW_F2_IDENTIFY MW_F2_ENABLE MW_F2_FIFO MW_ABI MW_PARENT_CHARS
MW_OK MW_IO MW_OFFLINE MW_TIMEOUT MW_RANGE MW_EMPTY MW_FORMAT MW_VENDOR MW_DEVICE
STATUS_SUCCESS STATUS_INVALID_PARAMETER STATUS_INVALID_DEVICE_REQUEST STATUS_DEVICE_NOT_READY STATUS_CANCELLED
STATUS_DEVICE_CONFIGURATION_ERROR STATUS_DEVICE_REMOVED STATUS_DEVICE_PROTOCOL_ERROR STATUS_DEVICE_DATA_ERROR
STATUS_BUFFER_TOO_SMALL STATUS_INSUFFICIENT_RESOURCES STATUS_UNSUCCESSFUL STATUS_PENDING STATUS_MORE_PROCESSING_REQUIRED DEVPROP_TYPE_STRING
SDBUS_INTERFACE_VERSION SDIO_FLAG_DO_NOT_MANAGE_IO_ENABLE SDP_FUNCTION_NUMBER SDP_FUNCTION_BLOCK_LENGTH
SDRF_GET_PROPERTY SDRF_SET_PROPERTY SDRF_DEVICE_COMMAND SDCMD_IO_RW_DIRECT SDCMD_IO_RW_EXTENDED
SDCC_STANDARD SDTD_READ SDTD_WRITE SDTT_CMD_ONLY SDTT_SINGLE_BLOCK SDTT_MULTI_BLOCK_NO_CMD12 SDRT_5
IRP_MJ_DEVICE_CONTROL IRP_MJ_INTERNAL_DEVICE_CONTROL IRP_MJ_PNP IRP_MN_QUERY_INTERFACE
IOCTL_SD_SUBMIT_REQUEST WdfFunctionTableNumEntries WdfExecutionLevelPassive WdfIoQueueDispatchSequential
WdfFalse WdfPowerDeviceD3 WdfPowerDeviceD3Final CmResourceTypeInterrupt CmResourceTypeMemory KernelMode UserMode NonPagedPoolNx'''.split()


def load():
    expr = {'ptr_bytes': 'sizeof(void*)', 'wchar_bytes': 'sizeof(WCHAR)'}
    expr.update((x, x) for x in CONSTS)
    expr.update(('Wdf'+x, 'Wdf'+x+'TableIndex') for x in CALLS)
    for t, fs in FIELDS.items():
        expr[t] = f'sizeof({t})'
        for f in fs.split():
            expr[t+'.'+f] = f'FIELD_OFFSET({t},{f})'
    dirs = [WDK/'Include'/VERSION/n for n in ('km','shared','km/crt')]
    dirs += [WDK/'VC/14.15.26726/include', WDF]
    flags = ['--target=thumbv7-pc-windows-msvc', '-fms-compatibility-version=19.15', '-fms-extensions',
             '-D_ARM_=1','-D_KERNEL_MODE=1','-D_WIN32_WINNT=0x0A00','-DNTDDI_VERSION=0x0A000003',
             '-DKMDF_VERSION_MAJOR=1','-DKMDF_VERSION_MINOR=21']
    src = '#include <ntddk.h>\n#include <wdf.h>\n#include "sdbus_ops.h"\n#include "probe_abi.h"\n'
    src += 'const ULONG f2_layout[] = {\n'+',\n'.join(expr.values())+'\n};\n'
    with tempfile.TemporaryDirectory(dir=HERE,prefix='abi-') as td:
        overlay = Path(td)/'vfs.json'
        roots = [dict(type='directory',name=str(d),contents=[{'type':'file','name':p.name,'external-contents':str(p)}
                 for p in sorted(d.iterdir()) if p.is_file()]) for d in dirs]
        overlay.write_text(json.dumps({'version':0,'case-sensitive':False,'roots':roots}))
        cmd = [CC,*flags,'-ivfsoverlay',overlay,*[a for d in dirs for a in ('-isystem',d)],'-I',WIFI,'-S','-x','c','-','-o','-']
        result = subprocess.run(cmd,input=src,text=True,capture_output=True)
        if result.returncode:
            raise RuntimeError('ARM WDK layout compile failed:\n'+result.stderr)
    body = result.stdout.split('f2_layout:',1)[1]
    values = [int(n,0)&0xffffffff for n in re.findall(r'^\s*\.long\s+(-?(?:0x[0-9a-fA-F]+|[0-9]+))',body,re.M)]
    if len(values)!=len(expr): raise RuntimeError(f'WDK layout: expected {len(expr)} values; got {len(values)}')
    data = dict(zip(expr,values))
    if (data['ptr_bytes'],data['wchar_bytes'],data['MW_F2_REQUEST'],data['struct mw_snapshot'],data['MW_F2_CALL'],data['WdfFunctionTableNumEntries']) != (4,2,540,84,0x222017,448):
        raise RuntimeError('Unexpected ARM32 F2 ABI')
    sdk = [dirs[0]/'ntddsd.h',dirs[0]/'sddef.h',WDF/'wdffuncenum.h',WDF/'wdfrequest.h',WDF/'wdfdevice.h',WDF/'wdfio.h']
    return data, {'target':flags[0], 'wdk':VERSION, 'kmdf':'1.21', 'compiler':subprocess.check_output([CC,'--version'],text=True).splitlines()[0],
                  'sdk_headers_sha256':{str(p.relative_to(ROOT)):sha256(p.read_bytes()).hexdigest() for p in sdk}, 'values':data}
