#include "check.h"
#include <initguid.h>
#include <mmdeviceapi.h>
#include <audioclient.h>
#include <functiondiscoverykeys_devpkey.h>

static int audio_error(const char *op, HRESULT hr) {
    line("%s.hr=0x%08lx", op, (DWORD)hr);
    if (hr==REGDB_E_CLASSNOTREG || hr==AUDCLNT_E_SERVICE_NOT_RUNNING || hr==HRESULT_FROM_WIN32(RPC_S_SERVER_UNAVAILABLE))
        return CHECK_UNAVAILABLE;
    return CHECK_FAILED;
}

/* One quiet 440 Hz tone in the endpoint's native shared-mode sample format. */
BOOL check_tone(BYTE *data, const WAVEFORMATEX *mix, UINT32 frames, enum check_channel channel) {
    if (channel!=CHECK_BOTH && (mix->nChannels!=2 || (channel!=CHECK_LEFT && channel!=CHECK_RIGHT))) return FALSE;
    static const SHORT wave[32]={0,195,383,556,707,831,924,981,1000,981,924,831,707,556,383,195,
                                  0,-195,-383,-556,-707,-831,-924,-981,-1000,-981,-924,-831,-707,-556,-383,-195};
    WORD tag=mix->wFormatTag, bits=mix->wBitsPerSample, valid=bits;
    if (tag==WAVE_FORMAT_EXTENSIBLE && mix->cbSize>=sizeof(WAVEFORMATEXTENSIBLE)-sizeof(WAVEFORMATEX)) {
        const WAVEFORMATEXTENSIBLE *ext=(const WAVEFORMATEXTENSIBLE *)mix;
        GUID subtype={ext->SubFormat.Data1,0,0x10,{0x80,0x00,0x00,0xaa,0x00,0x38,0x9b,0x71}};
        if (!IsEqualGUID(&ext->SubFormat,&subtype) || subtype.Data1>0xffff) return FALSE;
        tag=(WORD)subtype.Data1; valid=ext->Samples.wValidBitsPerSample;
        /* Unspecified or non-FL/FR positions cannot identify a physical stereo side. */
        if (channel!=CHECK_BOTH && ext->dwChannelMask!=(SPEAKER_FRONT_LEFT|SPEAKER_FRONT_RIGHT)) return FALSE;
    }
    /* The 440 Hz tone needs a rate above Nyquist and at least one quiet code of each sign. */
    if (!mix->nChannels || mix->nSamplesPerSec<=2*440 || !bits || valid<7 || valid>bits ||
        mix->nBlockAlign!=(DWORD)mix->nChannels*(bits/8) || mix->nSamplesPerSec>1000000 ||
        mix->nAvgBytesPerSec!=(UINT64)mix->nSamplesPerSec*mix->nBlockAlign) return FALSE;
    BOOL fp=tag==WAVE_FORMAT_IEEE_FLOAT && bits==32 && valid==32;
    if (!fp && (tag!=WAVE_FORMAT_PCM || (bits!=8 && bits!=16 && bits!=24 && bits!=32))) return FALSE;
    UINT32 phase=0;
    for (UINT32 i=0; i<frames; ++i) {
        SHORT sample=wave[phase*32/mix->nSamplesPerSec];
        phase=(phase+440)%mix->nSamplesPerSec;
        for (WORD ch=0; ch<mix->nChannels; ++ch) {
            SHORT value16=(channel==CHECK_BOTH || ch+1==channel) ? sample : 0;
            if (fp) { float value=value16/32768.0f; memcpy(data,&value,4); }
            else {
                DWORD scaled=(DWORD)((LONG)value16*65536);
                if (bits==8) scaled+=0x80000000u;
                scaled >>= 32-bits;
                scaled &= ~((1u<<(bits-valid))-1u);
                for (unsigned b=0;b<bits/8;++b) data[b]=(BYTE)(scaled>>(8*b));
            }
            data+=bits/8;
        }
    }
    return TRUE;
}

#define AUDIO(op, expr) do { hr=(expr); if (FAILED(hr)) { result=audio_error(op,hr); goto done; } } while (0)

static void describe(IMMDevice *device) {
    IPropertyStore *store=NULL;
    HRESULT hr=IMMDevice_OpenPropertyStore(device,STGM_READ,&store);
    if (SUCCEEDED(hr)) {
        PROPVARIANT name={0};
        hr=IPropertyStore_GetValue(store,&PKEY_Device_FriendlyName,&name);
        if (SUCCEEDED(hr) && name.vt==VT_LPWSTR && name.pwszVal) wide_field("audio.name",name.pwszVal);
        PropVariantClear(&name);
        IPropertyStore_Release(store);
    }
    if (FAILED(hr)) line("audio.name.hr=0x%08lx",(DWORD)hr);
}

/* Enumerate without opening a stream or touching endpoint volume. */
int audio_list(void) {
    HRESULT hr=CoInitializeEx(NULL,COINIT_MULTITHREADED);
    if (FAILED(hr)) return audio_error("CoInitializeEx",hr);
    int result=CHECK_FAILED;
    IMMDeviceEnumerator *enumerator=NULL; IMMDeviceCollection *devices=NULL; IMMDevice *device=NULL;
    LPWSTR id=NULL; UINT count=0;
    AUDIO("CoCreateInstance.MMDeviceEnumerator",CoCreateInstance(&CLSID_MMDeviceEnumerator,NULL,CLSCTX_ALL,&IID_IMMDeviceEnumerator,(void **)&enumerator));
    AUDIO("EnumAudioEndpoints",IMMDeviceEnumerator_EnumAudioEndpoints(enumerator,eRender,DEVICE_STATE_ACTIVE,&devices));
    AUDIO("IMMDeviceCollection.GetCount",IMMDeviceCollection_GetCount(devices,&count));
    line("audio.active_render_count=%u",count);
    for (UINT i=0; i<count; ++i) {
        AUDIO("IMMDeviceCollection.Item",IMMDeviceCollection_Item(devices,i,&device));
        AUDIO("IMMDevice.GetId",IMMDevice_GetId(device,&id));
        line("audio.render_index=%u",i); wide_field("audio.endpoint_id",id); describe(device);
        CoTaskMemFree(id); id=NULL; IMMDevice_Release(device); device=NULL;
    }
    result=count ? CHECK_OK : CHECK_NO_DEVICE;
done:
    if (id) CoTaskMemFree(id);
    if (device) IMMDevice_Release(device);
    if (devices) IMMDeviceCollection_Release(devices);
    if (enumerator) IMMDeviceEnumerator_Release(enumerator);
    CoUninitialize();
    return result;
}

int render(DWORD index, enum check_channel channel) {
    HRESULT hr=CoInitializeEx(NULL,COINIT_MULTITHREADED);
    if (FAILED(hr)) return audio_error("CoInitializeEx",hr);
    int result=CHECK_FAILED;
    IMMDeviceEnumerator *enumerator=NULL; IMMDeviceCollection *devices=NULL; IMMDevice *device=NULL;
    IAudioClient *audio=NULL; IAudioRenderClient *writer=NULL; IAudioClock *clock=NULL;
    LPWSTR id=NULL; WAVEFORMATEX *mix=NULL;
    BOOL started=FALSE;
    UINT count=0; UINT32 capacity=0, frames=0, padding=0; UINT64 position=0, initial=0;
    AUDIO("CoCreateInstance.MMDeviceEnumerator",CoCreateInstance(&CLSID_MMDeviceEnumerator,NULL,CLSCTX_ALL,&IID_IMMDeviceEnumerator,(void **)&enumerator));
    AUDIO("EnumAudioEndpoints",IMMDeviceEnumerator_EnumAudioEndpoints(enumerator,eRender,DEVICE_STATE_ACTIVE,&devices));
    AUDIO("IMMDeviceCollection.GetCount",IMMDeviceCollection_GetCount(devices,&count));
    line("audio.active_render_count=%u",count);
    if (!count) { result=CHECK_NO_DEVICE; goto done; }
    if (index>=count) { result=CHECK_USAGE; goto done; }
    AUDIO("IMMDeviceCollection.Item",IMMDeviceCollection_Item(devices,index,&device));
    AUDIO("IMMDevice.GetId",IMMDevice_GetId(device,&id));
    line("audio.render_index=%lu", index); wide_field("audio.endpoint_id",id); describe(device);
    line("audio.channel=%s",channel==CHECK_LEFT?"left":(channel==CHECK_RIGHT?"right":"both"));
    AUDIO("IMMDevice.Activate.IAudioClient",IMMDevice_Activate(device,&IID_IAudioClient,CLSCTX_ALL,NULL,(void **)&audio));
    AUDIO("GetMixFormat",IAudioClient_GetMixFormat(audio,&mix));
    line("audio.mix_tag=0x%04x rate=%lu bits=%u channels=%u block_align=%u",mix->wFormatTag,mix->nSamplesPerSec,mix->wBitsPerSample,mix->nChannels,mix->nBlockAlign);
    AUDIO("IAudioClient.Initialize",IAudioClient_Initialize(audio,AUDCLNT_SHAREMODE_SHARED,0,2500000,0,mix,NULL));
    AUDIO("GetBufferSize",IAudioClient_GetBufferSize(audio,&capacity));
    AUDIO("GetService.IAudioRenderClient",IAudioClient_GetService(audio,&IID_IAudioRenderClient,(void **)&writer));
    AUDIO("GetService.IAudioClock",IAudioClient_GetService(audio,&IID_IAudioClock,(void **)&clock));
    frames=mix->nSamplesPerSec/8; if (frames>capacity) frames=capacity;
    if (!frames) { line("audio.empty_buffer=1"); goto done; }
    BYTE *buffer=NULL;
    AUDIO("GetBuffer",IAudioRenderClient_GetBuffer(writer,frames,&buffer));
    if (!check_tone(buffer,mix,frames,channel)) {
        hr=IAudioRenderClient_ReleaseBuffer(writer,0,0); line("audio.unsupported_format=1 cancel.hr=0x%08lx",(DWORD)hr); goto done;
    }
    AUDIO("ReleaseBuffer",IAudioRenderClient_ReleaseBuffer(writer,frames,0));
    AUDIO("GetCurrentPadding.before",IAudioClient_GetCurrentPadding(audio,&padding));
    line("audio.frames_submitted=%u padding_before=%u", frames, padding);
    if (padding!=frames) goto done;
    AUDIO("IAudioClock.GetPosition.before",IAudioClock_GetPosition(clock,&initial,NULL));
    AUDIO("Start",IAudioClient_Start(audio)); started=TRUE;
    DWORD start=GetTickCount();
    do {
        Sleep(15);
        AUDIO("GetCurrentPadding.after",IAudioClient_GetCurrentPadding(audio,&padding));
        AUDIO("IAudioClock.GetPosition.after",IAudioClock_GetPosition(clock,&position,NULL));
        if (!padding && position>initial && hr==S_OK) break;
    } while (GetTickCount()-start < 6000);
    line("audio.padding_after=%u clock_before=%I64u clock_after=%I64u clock_hr=0x%08lx",padding,initial,position,(DWORD)hr);
    if (!padding && position>initial && hr==S_OK) result=CHECK_OK;
done:
    if (started && FAILED(hr=IAudioClient_Stop(audio))) result=audio_error("Stop",hr);
    if (clock) IAudioClock_Release(clock);
    if (writer) IAudioRenderClient_Release(writer);
    if (mix) CoTaskMemFree(mix);
    if (audio) IAudioClient_Release(audio);
    if (id) CoTaskMemFree(id);
    if (device) IMMDevice_Release(device);
    if (devices) IMMDeviceCollection_Release(devices);
    if (enumerator) IMMDeviceEnumerator_Release(enumerator);
    CoUninitialize();
    if (result==CHECK_OK) line("audio.result=render_drained_clock_advanced");
    return result;
}
