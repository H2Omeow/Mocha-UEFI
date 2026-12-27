/* What the board says about itself: _DSD and SDCK in ACPI. */
#include "emmc.h"
#include <acpiioct.h>

enum { ANSWER = 4096, HEAD = FIELD_OFFSET(ACPI_EVAL_OUTPUT_BUFFER, Argument) };
C_ASSERT(sizeof(ACPI_EVAL_OUTPUT_BUFFER) == 20);

/* length: bytes of the arguments, they begin at HEAD. */
static NTSTATUS ask(PDEVICE_OBJECT board, const char *method, PUCHAR answer, PULONG length)
{
    ACPI_EVAL_INPUT_BUFFER input = {0};
    PACPI_EVAL_OUTPUT_BUFFER head = (PACPI_EVAL_OUTPUT_BUFFER)answer;
    IO_STATUS_BLOCK io = {0};
    KEVENT event;
    PIRP irp;
    NTSTATUS status;

    *length = 0;
    input.Signature = ACPI_EVAL_INPUT_BUFFER_SIGNATURE;
    RtlCopyMemory(input.MethodName, method, 4);
    KeInitializeEvent(&event, NotificationEvent, FALSE);
    irp = IoBuildDeviceIoControlRequest(IOCTL_ACPI_EVAL_METHOD, board, &input, sizeof(input), answer, ANSWER, FALSE, &event, &io);
    if (!irp) return STATUS_INSUFFICIENT_RESOURCES;
    status = IoCallDriver(board, irp);
    if (status == STATUS_PENDING) {
        KeWaitForSingleObject(&event, Executive, KernelMode, FALSE, NULL);
        status = io.Status;
    }
    if (status != STATUS_SUCCESS) return NT_SUCCESS(status) ? STATUS_DEVICE_CONFIGURATION_ERROR : status;
    /* acpi.sys says success and gives nothing when it cannot put the result into this form. */
    if (io.Information < sizeof(*head) || head->Signature != ACPI_EVAL_OUTPUT_BUFFER_SIGNATURE || head->Length > io.Information || head->Length < sizeof(*head))
        return STATUS_DEVICE_CONFIGURATION_ERROR;
    *length = head->Length - HEAD;
    return STATUS_SUCCESS;
}

NTSTATUS emmc_board_settings(EmmcSlot *s)
{
    PUCHAR answer = ExAllocatePoolWithTag(NonPagedPoolNx, ANSWER, 'cmmE');
    ULONG length;
    NTSTATUS status;

    emmc_defaults(&s->settings);
    if (!answer) return STATUS_INSUFFICIENT_RESOURCES;
    s->notes.settings_status = status = ask(s->board, "_DSD", answer, &length);
    if (status == STATUS_OBJECT_NAME_NOT_FOUND) status = STATUS_SUCCESS;        /* the board has nothing to say */
    else if (NT_SUCCESS(status)) {
        s->notes.settings_error = emmc_dsd(answer + HEAD, length, &s->settings);
        if (s->notes.settings_error != DSD_OK) status = STATUS_DEVICE_CONFIGURATION_ERROR;
    }
    ExFreePoolWithTag(answer, 'cmmE');
    return status;
}

/* Switches the clock of the controller on and says how fast it is. *hz is 0 if the board has no such method and does not need one. */
NTSTATUS emmc_board_clock(EmmcSlot *s, PULONG hz)
{
    PUCHAR answer = ExAllocatePoolWithTag(NonPagedPoolNx, ANSWER, 'cmmE');
    ACPI_EVAL_OUTPUT_BUFFER number;
    ULONG length;
    NTSTATUS status;

    *hz = 0;
    if (!answer) return STATUS_INSUFFICIENT_RESOURCES;
    s->notes.clock_status = status = ask(s->board, "SDCK", answer, &length);
    if (NT_SUCCESS(status)) {
        RtlCopyMemory(&number, answer, sizeof(number));
        if (number.Count == 1 && number.Argument[0].Type == ACPI_METHOD_ARGUMENT_INTEGER && number.Argument[0].DataLength == 4) *hz = number.Argument[0].Argument;
        if (*hz < 1000000 || *hz > 416000000) { *hz = 0; status = STATUS_DEVICE_CONFIGURATION_ERROR; }
    } else if (status == STATUS_OBJECT_NAME_NOT_FOUND && !(s->settings.chip->flags & CHIP_BOARD_CLOCK)) status = STATUS_SUCCESS;
    ExFreePoolWithTag(answer, 'cmmE');
    return status;
}
