#define PUT_GUIDS_HERE
#include "endpoint.h"

// KMUTEX keeps board calls at PASSIVE_LEVEL. GetPosition takes only positionLock.
class ControlLock {
    PKMUTEX mutex;
public:
    explicit ControlLock(PKMUTEX lock) : mutex(lock) {
        KeWaitForSingleObject(mutex, Executive, KernelMode, FALSE, nullptr);
    }
    ~ControlLock() { KeReleaseMutex(mutex, FALSE); }
};

Adapter::Adapter(PVOID hardware) : board(hardware), buffer(nullptr), bufferBytes(0), desired(KSSTATE_STOP),
    connected(true), powered(true), positionStatus(STATUS_DEVICE_NOT_READY), streamOpen(0) {
    KeInitializeMutex(&control, 0);
    KeInitializeSpinLock(&positionLock);
}
Adapter::~Adapter() {
    if (board) MochaBoardClose(board);
}
STDMETHODIMP_(NTSTATUS) Adapter::QueryInterface(REFIID id, void** out) {
    return Provide(IsEqualGUID(id, IID_IUnknown) || IsEqualGUID(id, IID_IAdapterPowerManagement), out);
}
void Adapter::Gate(NTSTATUS status) {
    KIRQL irql;
    KeAcquireSpinLock(&positionLock, &irql);
    positionStatus = status;
    KeReleaseSpinLock(&positionLock, irql);
}
void Adapter::CloseIfIdle() {
    if (!connected && !buffer && board) {
        MochaBoardClose(board);
        board = nullptr;
    }
}
void Adapter::Disconnect() {
    ControlLock lock(&control);
    if (!connected) return;
    Gate(STATUS_DEVICE_REMOVED);
    if (powered && board) MochaBoardState(board, KSSTATE_STOP);
    connected = powered = false;
    desired = KSSTATE_STOP;
    // PortCls may still own a user mapping. Free its MDL only on FreeAudioBuffer.
    CloseIfIdle();
}
STDMETHODIMP_(void) Adapter::PowerChangeState(POWER_STATE power) {
    ControlLock lock(&control);
    bool resume = power.DeviceState == PowerDeviceD0;
    if (!connected || powered == resume) return;
    Gate(STATUS_DEVICE_NOT_READY);
    powered = resume;
    if (!resume) {
        MochaBoardState(board, MOCHA_BOARD_SUSPEND);
        return;
    }
    NTSTATUS status = STATUS_SUCCESS;
    for (ULONG state = KSSTATE_ACQUIRE; state <= static_cast<ULONG>(desired) && NT_SUCCESS(status); ++state)
        status = MochaBoardState(board, state);
    if (!NT_SUCCESS(status)) MochaBoardState(board, MOCHA_BOARD_SUSPEND);
    Gate(buffer ? status : STATUS_DEVICE_NOT_READY);
}
NTSTATUS Adapter::Allocate(ULONG requested, ULONG periods, MOCHA_PERIOD_ELAPSED elapsed,
                           PVOID cookie, PMDL* mdl, PULONG bytes, MEMORY_CACHING_TYPE* cache) {
    ControlLock lock(&control);
    if (!connected || !powered) return STATUS_DEVICE_NOT_READY;
    if (buffer) return STATUS_DEVICE_BUSY;
    PMDL allocated = nullptr;
    ULONG count = 0;
    NTSTATUS status = MochaBoardAlloc(board, requested, periods, elapsed, cookie, &allocated, &count, cache);
    if (!NT_SUCCESS(status)) return status;
    if (!allocated || !count || count % FrameBytes || MmGetMdlByteOffset(allocated) ||
        MmGetMdlByteCount(allocated) < count || (periods && (count / FrameBytes) % periods)) {
        if (allocated) MochaBoardFree(board, allocated);
        return STATUS_DEVICE_PROTOCOL_ERROR;
    }
    buffer = *mdl = allocated;
    bufferBytes = *bytes = count;
    Gate(STATUS_SUCCESS);
    return STATUS_SUCCESS;
}
void Adapter::Free(PMDL mdl) {
    ControlLock lock(&control);
    if (!mdl || mdl != buffer) return;
    Gate(connected ? STATUS_DEVICE_NOT_READY : STATUS_DEVICE_REMOVED);
    if (connected && powered && desired != KSSTATE_STOP) MochaBoardState(board, KSSTATE_STOP);
    MochaBoardFree(board, buffer);
    buffer = nullptr;
    bufferBytes = 0;
    desired = KSSTATE_STOP;
    CloseIfIdle();
}
NTSTATUS Adapter::State(KSSTATE next) {
    if (static_cast<ULONG>(next) > KSSTATE_RUN) return STATUS_INVALID_PARAMETER;
    ControlLock lock(&control);
    if (!connected) return next == KSSTATE_STOP ? STATUS_SUCCESS : STATUS_DEVICE_REMOVED;
    if (!powered) {
        if (next > desired) return STATUS_DEVICE_NOT_READY;
        desired = next;
        return STATUS_SUCCESS;
    }
    if (next == KSSTATE_RUN && !buffer) return STATUS_INVALID_DEVICE_STATE;
    Gate(STATUS_DEVICE_NOT_READY);
    NTSTATUS status = MochaBoardState(board, next);
    if (NT_SUCCESS(status)) desired = next;
    Gate(buffer ? status : STATUS_DEVICE_NOT_READY);
    return status;
}
NTSTATUS Adapter::Position(PKSAUDIO_POSITION position) {
    if (!position) return STATUS_INVALID_PARAMETER;
    KIRQL irql;
    KeAcquireSpinLock(&positionLock, &irql);
    NTSTATUS status = positionStatus;
    if (NT_SUCCESS(status)) {
        ULONG play = 0, write = 0;
        status = MochaBoardPosition(board, &play, &write);
        if (NT_SUCCESS(status)) {
            if (play >= bufferBytes || write >= bufferBytes || play % FrameBytes || write % FrameBytes)
                status = STATUS_DEVICE_PROTOCOL_ERROR;
            else {
                position->PlayOffset = play;
                position->WriteOffset = write;
            }
        }
    }
    KeReleaseSpinLock(&positionLock, irql);
    return status;
}

struct DeviceExtension {
    UCHAR portClass[PORT_CLASS_DEVICE_EXTENSION_SIZE];
    Adapter* adapter;
};

static NTSTATUS InstallPort(PDEVICE_OBJECT fdo, PIRP irp, PRESOURCELIST resources, Adapter* adapter,
                            REFCLSID clsid, PWSTR name, PUNKNOWN miniport, PPORT* installed) {
    if (!miniport) return STATUS_INSUFFICIENT_RESOURCES;
    PPORT port = nullptr;
    NTSTATUS status = PcNewPort(&port, clsid);
    if (NT_SUCCESS(status)) status = port->Init(fdo, irp, miniport, adapter, resources);
    if (NT_SUCCESS(status)) status = PcRegisterSubdevice(fdo, name, port);
    miniport->Release();
    if (NT_SUCCESS(status)) *installed = port;
    else if (port) port->Release();
    return status;
}

static void Unregister(PDEVICE_OBJECT fdo, PPORT port) {
    PUNREGISTERSUBDEVICE unregister = nullptr;
    if (NT_SUCCESS(port->QueryInterface(IID_IUnregisterSubdevice, reinterpret_cast<void**>(&unregister)))) {
        unregister->UnregisterSubdevice(fdo, port);
        unregister->Release();
    }
}

static NTSTATUS StartDevice(PDEVICE_OBJECT fdo, PIRP irp, PRESOURCELIST resources) {
    if (!resources) return STATUS_DEVICE_CONFIGURATION_ERROR;
    auto ext = static_cast<DeviceExtension*>(fdo->DeviceExtension);
    PVOID hardware = nullptr;
    NTSTATUS status = MochaBoardOpen(fdo, resources->UntranslatedList(), resources->TranslatedList(), &hardware);
    if (!NT_SUCCESS(status)) return status;
    if (!hardware) return STATUS_DEVICE_PROTOCOL_ERROR;
    auto adapter = new Adapter(hardware);
    if (!adapter) {
        MochaBoardClose(hardware);
        return STATUS_INSUFFICIENT_RESOURCES;
    }
    PPORT topo = nullptr, wave = nullptr;
    bool powerRegistered = false;
    status = PcRegisterAdapterPowerManagement(adapter, fdo);
    if (NT_SUCCESS(status)) {
        powerRegistered = true;
        status = InstallPort(fdo, irp, resources, adapter, CLSID_PortTopology, L"Topology", CreateTopology(), &topo);
    }
    if (NT_SUCCESS(status)) status = InstallPort(fdo, irp, resources, adapter, CLSID_PortWaveRT, L"Wave", CreateWave(adapter), &wave);
    if (NT_SUCCESS(status)) status = PcRegisterPhysicalConnection(fdo, wave, WaveBridgePin, topo, TopologyBridgePin);
    if (NT_SUCCESS(status)) ext->adapter = adapter;
    else {
        adapter->Disconnect();
        if (wave) Unregister(fdo, wave);
        if (topo) Unregister(fdo, topo);
        if (powerRegistered) PcUnregisterAdapterPowerManagement(fdo);
        adapter->Release();
    }
    if (wave) wave->Release();
    if (topo) topo->Release();
    return status;
}

static NTSTATUS AddDevice(PDRIVER_OBJECT driver, PDEVICE_OBJECT pdo) {
    return PcAddAdapterDevice(driver, pdo, StartDevice, 2, sizeof(DeviceExtension));
}
static NTSTATUS Pnp(PDEVICE_OBJECT fdo, PIRP irp) {
    auto minor = IoGetCurrentIrpStackLocation(irp)->MinorFunction;
    if (minor == IRP_MN_STOP_DEVICE || minor == IRP_MN_SURPRISE_REMOVAL || minor == IRP_MN_REMOVE_DEVICE) {
        auto ext = static_cast<DeviceExtension*>(fdo->DeviceExtension);
        auto adapter = static_cast<Adapter*>(InterlockedExchangePointer(reinterpret_cast<PVOID volatile*>(&ext->adapter), nullptr));
        if (adapter) {
            adapter->Disconnect();
            PcUnregisterAdapterPowerManagement(fdo);
            adapter->Release();
        }
    }
    return PcDispatchIrp(fdo, irp);
}
extern "C" DRIVER_INITIALIZE DriverEntry;
extern "C" NTSTATUS DriverEntry(PDRIVER_OBJECT driver, PUNICODE_STRING path) {
    NTSTATUS status = PcInitializeAdapterDriver(driver, path, AddDevice);
    if (NT_SUCCESS(status)) driver->MajorFunction[IRP_MJ_PNP] = Pnp;
    return status;
}
