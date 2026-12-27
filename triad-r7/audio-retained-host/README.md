# After the playback pin survives the three-format search

[The native replay](<probe.py>) and [recorded results](<evidence.json>) continue the 15035 ARM32 endpoint builder after the same guarded candidate retains `Wave0`. They use the photographed public part ID `0x10000` and KS pin index `0`, with an empty writable host-property fixture. This is host execution against a connected model; it does not read or update the tablet.

The replay executes the original three-format loop, postselection code, MMDevAPI private methods and stock graph walks. The signed field control rejects all three short headers and returns `0x80070490` before these postselection steps. In its modeled normal-return path, the existing endpoint key remains and the manager writes raw state 4. This is a possible state-setting path, not a recovered history of the photographed endpoint.

| Guarded candidate fixture | Observed continuation |
| --- | --- |
| Linked graph; optional pins and hardware engine absent; endpoint lookup missing | Optional absence is tolerated; required `GetDevice` returns `0x80070490` and the helper fails. |
| Same graph; synthetic endpoint lookup succeeds | Reaches `0x209fe`, the first instruction after the successful lookup branch. The helper is still live. |
| Synthetic keyword pin matches | Writes secondary property PID 29 with public part ID `0x10001`, then reaches the same lookup boundary. |
| Synthetic loopback pin matches | Writes secondary property PID 20 with public part ID `0x10001`, then reaches the same lookup boundary. |
| Synthetic audio-engine match; activation fails | The activation failure is tolerated and execution reaches the required lookup. |
| Connector enumeration fails | Hard enumeration failure propagates; this is different from an optional feature being absent. |

All six guarded cases retain the PCM host through the later two format failures. The keyword/loopback changes occur only after that original selection. No case enters the driver stream method. The real service lookup of the board endpoint, the remaining property operations and endpoint activation are outside this replay. `S_OK` from its lookup fixture does not prove that Windows can reopen the real endpoint.

[The separate post-lookup proof](<../audio-retained-reopen/README.md>) extends the conditional native branch: with a supplied successful lookup, an ordinary ID selects `IMMDevice::OpenPropertyStore(STGM_READWRITE = 2)` and its HRESULT is checked. The lookup and property-store results remain explicit fixtures. This adds a required property-access boundary; it does not establish real endpoint resolution, cache permissions or activation.

The immutable library hashes, candidate and signed-control hashes, prior route receipt and photograph receipt are in [the evidence](<evidence.json>). The candidate is the same unsigned guarded program reviewed in [release intake](<../audio-release-intake/README.md>), SHA-256 `e8470763ccbbde80e55ce96f5ec24150ee2fd3b3bdf30a65901baded9ef58fb4`. No package was signed, installed or placed into a new RAM image.

From the Mocha project root:

```sh
/usr/bin/python3 -B triad-r7/audio-retained-host/probe.py --verify
```

The verifier compares a fresh signed control and six guarded runs with the saved receipt. PortCls, graph COM acquisition, property I/O, heap/locks and external service calls are modeled; executed library code is not patched. This cannot establish CPU scheduling, GPU rendering, an ACTIVE endpoint or audible output.
