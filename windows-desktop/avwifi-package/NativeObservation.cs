using System;
using System.Collections.Generic;
using System.ComponentModel;
using System.Runtime.InteropServices;
using System.Threading;

public static class MochaAvWifiObservation {
    [ComImport, Guid("A95664D2-9614-4F35-A746-DE8DB63617E6"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface IEndpointEnumerator {
        [PreserveSig] int EnumAudioEndpoints(int flow, uint states, out IntPtr result);
        [PreserveSig] int GetDefaultAudioEndpoint(int flow, int role, out IEndpoint result);
    }
    [ComImport, Guid("D666063F-1587-4E43-81F1-B948E807363F"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface IEndpoint {
        [PreserveSig] int Activate(ref Guid iid, uint context, IntPtr parameters, out IntPtr result);
        [PreserveSig] int OpenPropertyStore(uint access, out IntPtr store);
        [PreserveSig] int GetId([MarshalAs(UnmanagedType.LPWStr)] out string result);
        [PreserveSig] int GetState(out uint result);
    }
    public static string DefaultRenderId() {
        Guid clsid = new Guid("BCDE0395-E52F-467C-8E3D-C4579291692E");
        IEndpointEnumerator e = (IEndpointEnumerator)Activator.CreateInstance(Type.GetTypeFromCLSID(clsid,true));
        IEndpoint endpoint = null;
        try {
            int hr = e.GetDefaultAudioEndpoint(0,1,out endpoint); // eRender, eMultimedia
            if (hr == unchecked((int)0x80070490)) return "(no default render endpoint)";
            Marshal.ThrowExceptionForHR(hr);
            string id; uint state;
            Marshal.ThrowExceptionForHR(endpoint.GetId(out id));
            Marshal.ThrowExceptionForHR(endpoint.GetState(out state));
            return id + " DeviceState=" + state;
        } finally {
            if (endpoint != null) Marshal.ReleaseComObject(endpoint);
            Marshal.ReleaseComObject(e);
        }
    }
    [DllImport("winmm.dll")] public static extern uint waveOutGetNumDevs();

    [StructLayout(LayoutKind.Sequential)] struct Notice {
        public uint Source, Code; public Guid Interface; public uint DataSize; public IntPtr Data;
    }
    [UnmanagedFunctionPointer(CallingConvention.Winapi)] delegate void Callback(ref Notice n, IntPtr context);
    [DllImport("wlanapi.dll")] static extern uint WlanOpenHandle(uint version,IntPtr reserved,out uint actual,out IntPtr client);
    [DllImport("wlanapi.dll")] static extern uint WlanCloseHandle(IntPtr client,IntPtr reserved);
    [DllImport("wlanapi.dll")] static extern uint WlanRegisterNotification(IntPtr client,uint sources,int ignoreDuplicates,
        Callback cb,IntPtr context,IntPtr reserved,out uint previous);
    [DllImport("wlanapi.dll")] static extern uint WlanScan(IntPtr client,ref Guid id,IntPtr ssid,IntPtr ies,IntPtr reserved);
    [DllImport("wlanapi.dll")] static extern uint WlanGetNetworkBssList(IntPtr client,ref Guid id,IntPtr ssid,int type,
        int securityEnabled,IntPtr reserved,out IntPtr list);
    [DllImport("wlanapi.dll")] static extern void WlanFreeMemory(IntPtr memory);
    const uint Acm = 8, ScanComplete = 7, ScanFail = 8;
    static void Check(uint rc,string api) {
        if (rc != 0) throw new Win32Exception((int)rc,api + " failed (" + rc + ")");
    }
    public static string[] Scan(Guid id) {
        uint version, previous; IntPtr client;
        Check(WlanOpenHandle(2,IntPtr.Zero,out version,out client),"WlanOpenHandle");
        using (ManualResetEvent done = new ManualResetEvent(false)) {
            uint code = 0, reason = 0;
            Callback callback = delegate(ref Notice n,IntPtr ignored) {
                if (n.Interface != id || n.Source != Acm || (n.Code != ScanComplete && n.Code != ScanFail)) return;
                code = n.Code;
                if (code == ScanFail && n.DataSize >= 4 && n.Data != IntPtr.Zero) reason = (uint)Marshal.ReadInt32(n.Data);
                done.Set();
            };
            try {
                Check(WlanRegisterNotification(client,Acm,0,callback,IntPtr.Zero,IntPtr.Zero,out previous),"WlanRegisterNotification");
                Check(WlanScan(client,ref id,IntPtr.Zero,IntPtr.Zero,IntPtr.Zero),"WlanScan");
                if (!done.WaitOne(20000)) throw new TimeoutException("No ACM scan notification for " + id);
                if (code != ScanComplete) throw new InvalidOperationException("WLAN scan failed, reason=" + reason);
                IntPtr list;
                Check(WlanGetNetworkBssList(client,ref id,IntPtr.Zero,3,0,IntPtr.Zero,out list),"WlanGetNetworkBssList");
                try { return ReadBss(id,list); } finally { WlanFreeMemory(list); }
            } finally {
                WlanCloseHandle(client,IntPtr.Zero);
                GC.KeepAlive(callback);
            }
        }
    }
    static string[] ReadBss(Guid id,IntPtr list) {
        // ARM32 wlanapi.h: WLAN_BSS_LIST has an eight-byte prefix. Each fixed
        // WLAN_BSS_ENTRY is 360 bytes, followed separately by variable IE data.
        const int entrySize=360, prefix=8, ssidBytes=4, bssidBytes=40, rssiOffset=56;
        int bytes=Marshal.ReadInt32(list), count=Marshal.ReadInt32(list,4);
        if (bytes<prefix || count<0 || count>(bytes-prefix)/entrySize) throw new InvalidOperationException("Invalid WLAN_BSS_LIST length");
        List<string> rows=new List<string>();
        rows.Add("Interface="+id+" ACM scan_complete; BSS count="+count);
        for (int i=0;i<count;i++) {
            IntPtr entry=IntPtr.Add(list,prefix+i*entrySize);
            int length=Marshal.ReadInt32(entry);
            if (length<0 || length>32) throw new InvalidOperationException("Invalid DOT11_SSID length");
            byte[] ssid=new byte[length], bssid=new byte[6];
            Marshal.Copy(IntPtr.Add(entry,ssidBytes),ssid,0,ssid.Length);
            Marshal.Copy(IntPtr.Add(entry,bssidBytes),bssid,0,bssid.Length);
            rows.Add("BSSID="+BitConverter.ToString(bssid)+" SSID(hex)="+BitConverter.ToString(ssid)+" RSSI(dBm)="+Marshal.ReadInt32(entry,rssiOffset));
        }
        return rows.ToArray();
    }
}
