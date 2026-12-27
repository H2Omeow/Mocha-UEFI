#include "route.h"

NTSTATUS MochaI2c5ReferenceFile(WDFDEVICE expected, WDFDEVICE controller,
                                SPBTARGET target, PFILE_OBJECT *out)
{
    WDFFILEOBJECT spb_file;
    PFILE_OBJECT file;
    if (!out) return STATUS_INVALID_PARAMETER;
    *out = NULL;
    if (!expected || !controller || !target) return STATUS_INVALID_PARAMETER;
    if (controller != expected) return STATUS_DEVICE_CONFIGURATION_ERROR;
    spb_file = SpbTargetGetFileObject(target);
    if (!spb_file || WdfFileObjectGetDevice(spb_file) != controller)
        return STATUS_DEVICE_CONFIGURATION_ERROR;
    file = WdfFileObjectWdmGetFileObject(spb_file);
    if (!file) return STATUS_DEVICE_CONFIGURATION_ERROR;
    ObReferenceObject(file);
    *out = file;
    return STATUS_SUCCESS;
}

void MochaI2c5DereferenceFile(PFILE_OBJECT file)
{
    if (file) ObDereferenceObject(file);
}
