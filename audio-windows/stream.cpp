#include "endpoint.h"

struct Notification {
    LIST_ENTRY link;
    PKEVENT event;
};

class Stream final : public Referenced<Stream, IMiniportWaveRTStreamNotification> {
    Adapter* adapter;
    PMDL buffer;
    KSPIN_LOCK notificationLock;
    LIST_ENTRY events;

    static void PeriodElapsed(PVOID cookie) {
        auto stream = static_cast<Stream*>(cookie);
        KIRQL irql;
        KeAcquireSpinLock(&stream->notificationLock, &irql);
        for (auto link = stream->events.Flink; link != &stream->events; link = link->Flink) {
            auto item = CONTAINING_RECORD(link, Notification, link);
            KeSetEvent(item->event, IO_NO_INCREMENT, FALSE);
        }
        KeReleaseSpinLock(&stream->notificationLock, irql);
    }
    NTSTATUS Allocate(ULONG periods, ULONG requested, PMDL* mdl, PULONG bytes, PULONG offset,
                      MEMORY_CACHING_TYPE* cache) {
        if (!mdl || !bytes || !offset || !cache) return STATUS_INVALID_PARAMETER;
        *mdl = nullptr;
        *bytes = *offset = 0;
        if (buffer || requested < FrameBytes || periods > requested / FrameBytes) return STATUS_INVALID_PARAMETER;
        NTSTATUS status = adapter->Allocate(requested, periods, periods ? PeriodElapsed : nullptr, this, mdl, bytes, cache);
        if (NT_SUCCESS(status)) buffer = *mdl;
        return status;
    }
public:
    explicit Stream(Adapter* owner) : adapter(owner), buffer(nullptr) {
        adapter->AddRef();
        KeInitializeSpinLock(&notificationLock);
        InitializeListHead(&events);
    }
    ~Stream() {
        if (buffer) adapter->Free(buffer);
        while (!IsListEmpty(&events)) {
            auto link = RemoveHeadList(&events);
            ExFreePoolWithTag(CONTAINING_RECORD(link, Notification, link), PoolTag);
        }
        InterlockedExchange(&adapter->streamOpen, 0);
        adapter->Release();
    }
    STDMETHODIMP_(NTSTATUS) QueryInterface(REFIID id, void** result) override {
        return Provide(IsEqualGUID(id, IID_IUnknown) || IsEqualGUID(id, IID_IMiniportWaveRTStream) ||
                       IsEqualGUID(id, IID_IMiniportWaveRTStreamNotification), result);
    }
    STDMETHODIMP_(NTSTATUS) SetFormat(PKSDATAFORMAT format) override {
        return SupportedFormat(format) ? STATUS_SUCCESS : STATUS_NO_MATCH;
    }
    STDMETHODIMP_(NTSTATUS) SetState(KSSTATE state) override { return adapter->State(state); }
    STDMETHODIMP_(NTSTATUS) GetPosition(PKSAUDIO_POSITION pos) override { return adapter->Position(pos); }
    STDMETHODIMP_(NTSTATUS) AllocateAudioBuffer(ULONG requested, PMDL* mdl, PULONG bytes,
                                                PULONG offset, MEMORY_CACHING_TYPE* cache) override {
        return Allocate(0, requested, mdl, bytes, offset, cache);
    }
    STDMETHODIMP_(void) FreeAudioBuffer(PMDL mdl, ULONG) override {
        if (mdl && mdl == buffer) {
            adapter->Free(mdl);
            buffer = nullptr;
        }
    }
    STDMETHODIMP_(NTSTATUS) AllocateBufferWithNotification(ULONG periods, ULONG requested, PMDL* mdl,
                                                           PULONG bytes, PULONG offset, MEMORY_CACHING_TYPE* cache) override {
        if (!periods) return STATUS_INVALID_PARAMETER;
        return Allocate(periods, requested, mdl, bytes, offset, cache);
    }
    STDMETHODIMP_(void) FreeBufferWithNotification(PMDL mdl, ULONG bytes) override { FreeAudioBuffer(mdl, bytes); }
    STDMETHODIMP_(void) GetHWLatency(KSRTAUDIO_HWLATENCY* latency) override {
        // This ABI exposes hardware and safe-write offsets through GetPosition.
        // No independently measured codec/transport delay is supplied.
        RtlZeroMemory(latency, sizeof(*latency));
    }
    STDMETHODIMP_(NTSTATUS) GetPositionRegister(KSRTAUDIO_HWREGISTER*) override { return STATUS_NOT_SUPPORTED; }
    STDMETHODIMP_(NTSTATUS) GetClockRegister(KSRTAUDIO_HWREGISTER*) override { return STATUS_NOT_SUPPORTED; }
    STDMETHODIMP_(NTSTATUS) RegisterNotificationEvent(PKEVENT event) override {
        if (!event) return STATUS_INVALID_PARAMETER;
        auto item = static_cast<Notification*>(ExAllocatePoolWithTag(NonPagedPoolNx, sizeof(Notification), PoolTag));
        if (!item) return STATUS_INSUFFICIENT_RESOURCES;
        item->event = event;
        KIRQL irql;
        KeAcquireSpinLock(&notificationLock, &irql);
        for (auto link = events.Flink; link != &events; link = link->Flink) {
            if (CONTAINING_RECORD(link, Notification, link)->event == event) {
                KeReleaseSpinLock(&notificationLock, irql);
                ExFreePoolWithTag(item, PoolTag);
                return STATUS_OBJECT_NAME_COLLISION;
            }
        }
        InsertTailList(&events, &item->link);
        KeReleaseSpinLock(&notificationLock, irql);
        return STATUS_SUCCESS;
    }
    STDMETHODIMP_(NTSTATUS) UnregisterNotificationEvent(PKEVENT event) override {
        KIRQL irql;
        KeAcquireSpinLock(&notificationLock, &irql);
        for (auto link = events.Flink; link != &events; link = link->Flink) {
            auto item = CONTAINING_RECORD(link, Notification, link);
            if (item->event == event) {
                RemoveEntryList(link);
                KeReleaseSpinLock(&notificationLock, irql);
                ExFreePoolWithTag(item, PoolTag);
                return STATUS_SUCCESS;
            }
        }
        KeReleaseSpinLock(&notificationLock, irql);
        return STATUS_NOT_FOUND;
    }
};

class Wave final : public Referenced<Wave, IMiniportWaveRT> {
    Adapter* adapter;
public:
    explicit Wave(Adapter* owner) : adapter(owner) { adapter->AddRef(); }
    ~Wave() { adapter->Release(); }
    STDMETHODIMP_(NTSTATUS) QueryInterface(REFIID id, void** result) override {
        return Provide(IsEqualGUID(id, IID_IUnknown) || IsEqualGUID(id, IID_IMiniport) || IsEqualGUID(id, IID_IMiniportWaveRT), result);
    }
    STDMETHODIMP_(NTSTATUS) GetDescription(PPCFILTER_DESCRIPTOR* result) override {
        *result = &WaveFilter;
        return STATUS_SUCCESS;
    }
    STDMETHODIMP_(NTSTATUS) DataRangeIntersection(ULONG pin, PKSDATARANGE client, PKSDATARANGE mine,
                                                  ULONG capacity, PVOID output, PULONG size) override {
        return WaveIntersection(pin, client, mine, capacity, output, size);
    }
    STDMETHODIMP_(NTSTATUS) Init(PUNKNOWN, PRESOURCELIST, PPORTWAVERT) override { return STATUS_SUCCESS; }
    STDMETHODIMP_(NTSTATUS) GetDeviceDescription(PDEVICE_DESCRIPTION desc) override {
        RtlZeroMemory(desc, sizeof(*desc));
        desc->Version = DEVICE_DESCRIPTION_VERSION2;
        desc->Master = TRUE;
        desc->Dma32BitAddresses = TRUE;
        desc->InterfaceType = Internal;
        desc->MaximumLength = 1024u * 1024u; // Tegra APBDMA common-buffer limit.
        return STATUS_SUCCESS;
    }
    STDMETHODIMP_(NTSTATUS) NewStream(PMINIPORTWAVERTSTREAM* out, PPORTWAVERTSTREAM, ULONG pin,
                                      BOOLEAN capture, PKSDATAFORMAT format) override {
        *out = nullptr;
        if (capture || pin != RenderPin) return STATUS_INVALID_PARAMETER;
        if (!SupportedFormat(format)) return STATUS_NO_MATCH;
        if (InterlockedCompareExchange(&adapter->streamOpen, 1, 0)) return STATUS_DEVICE_BUSY;
        auto stream = new Stream(adapter);
        if (!stream) {
            InterlockedExchange(&adapter->streamOpen, 0);
            return STATUS_INSUFFICIENT_RESOURCES;
        }
        *out = stream;
        return STATUS_SUCCESS;
    }
};

PUNKNOWN CreateWave(Adapter* adapter) { return new Wave(adapter); }

class Topology final : public Referenced<Topology, IMiniportTopology> {
public:
    STDMETHODIMP_(NTSTATUS) QueryInterface(REFIID id, void** result) override {
        return Provide(IsEqualGUID(id, IID_IUnknown) || IsEqualGUID(id, IID_IMiniport) || IsEqualGUID(id, IID_IMiniportTopology), result);
    }
    STDMETHODIMP_(NTSTATUS) GetDescription(PPCFILTER_DESCRIPTOR* result) override {
        *result = &TopologyFilter;
        return STATUS_SUCCESS;
    }
    STDMETHODIMP_(NTSTATUS) DataRangeIntersection(ULONG, PKSDATARANGE, PKSDATARANGE, ULONG, PVOID, PULONG) override {
        // PortCls handles the fixed analog bridge range.
        return STATUS_NOT_IMPLEMENTED;
    }
    STDMETHODIMP_(NTSTATUS) Init(PUNKNOWN, PRESOURCELIST, PPORTTOPOLOGY) override { return STATUS_SUCCESS; }
};

PUNKNOWN CreateTopology() { return new Topology(); }
