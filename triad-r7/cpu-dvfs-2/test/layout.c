/* Places in Windows' structures that the test writes to by number. Compiling is the check. */
#include <ntddk.h>
#define AT(s, m, n) _Static_assert(FIELD_OFFSET(s, m) == (n), #m)
AT(DRIVER_OBJECT, DeviceObject, 0x04);
AT(DRIVER_OBJECT, DriverUnload, 0x34);
AT(DRIVER_OBJECT, MajorFunction, 0x38);
AT(IRP, AssociatedIrp, 0x0c);
AT(IRP, IoStatus, 0x18);
AT(IRP, Tail.Overlay.CurrentStackLocation, 0x60);
AT(IO_STACK_LOCATION, Parameters.DeviceIoControl.OutputBufferLength, 0x08);
AT(IO_STACK_LOCATION, Parameters.DeviceIoControl.InputBufferLength, 0x0c);
AT(IO_STACK_LOCATION, Parameters.DeviceIoControl.IoControlCode, 0x10);
AT(IO_STACK_LOCATION, FileObject, 0x1c);
_Static_assert(sizeof(IO_STACK_LOCATION) == 0x28 && sizeof(KEVENT) == 16, "sizes");
_Static_assert(sizeof(GROUP_AFFINITY) == 12 && sizeof(DEVICE_OBJECT) <= 0xb8, "sizes");
