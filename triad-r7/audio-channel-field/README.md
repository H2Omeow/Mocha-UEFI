# Audio Operational channel RAM image

This 269,516,800-byte ARM32 15035 RAM image derives directly from the photographed 5 December release. It carries the signed MochaAud 0.2.0.0 package, the one-GICC firmware and the inherited BCD test-signing setting. [Field observation](../2026-12-05-passive-state-origin-history.json)

| Verified object | SHA-256 |
| --- | --- |
| [Channel RAM image](../../build/windows-triad-r7/ram-passive-audio-channel-1/mocha-triad-passive-audio-channel-1.img) | `3f70ded2773031a9923041cc641bd80ff58c7744745c4a49dab2678694ef6cf1` |
| [Media receipt](../../build/windows-triad-r7/ram-passive-audio-channel-1/verification.json) | `a909d61af26f6d7542b4df78ec7f02614e49580e38caa40d1783d9d5ee2574f6` |
| Boot WIM from the channel image | `7b0ca63fdc05a3a7f91bb403c755189a7085f9fd543aa84a05da69e5010241a9` |
| [Photographed source image](../../build/windows-triad-r7/ram-passive-audio-state-origin-1/mocha-triad-passive-audio-state-origin-1.img) | `3eefe8e6a428d170bb2ad2c4df307fd993be7b22662f1fd1c31b03f42930970b` |

The combined CPU and audio candidate keeps this entire RAM disk and adds a pre-Windows EFI observation, so the operator can capture both results in one boot. [Combined RAM candidate and field steps](<../cpu-mp-field/README.md>)

## Field console

Enter **4** for Details, then **8** for Audio state origin, pressing Enter after each number. The existing launcher checks group 29 and displays the reader's stdout. The `source=LOCAL_CHANNEL Audio/Operational` line identifies the new [reader](../audio-channel-source/channel.h). It checks EventLog service status and the configured backing path before querying the local channel. An absent leaf on a verified RAM path still permits the channel query. Read the service, path, query and result lines together with the terminal status. Exit 20 with zero matches means the scanner completed and found no matching retained events. A source failure with exit 21 leaves the endpoint's earlier transitions unresolved.

The reader has a 20-second deadline and the launcher waits up to 30 seconds. Repeating Details 8 replays that session's cached capture. Main menu **7** opens the RAM log viewer for `X:\MochaTriad\Logs\AUSTATE.TXT`. The [inherited launcher](../audio-state-field/menu.h) appends its observed native exit code after checking the reader's complete terminal line.

## Host verification

Run these commands from the project root. The native [build receipt](../audio-channel-source/build.json) authenticates the staged [reader executable](../audio-channel-source/AUSTATE.EXE). The release verifier opens both complete RAM images and compares every decompressed file, raw WIM directory record, hardlink group, security descriptor, runtime pin and signed driver package.

	event_receipt=430ec601ebf8951af9139c0cf92d64033c5f4c58061f241ec91c0b40227e825f
	/usr/bin/python3 -B triad-r7/audio-channel-field/build.py --verify 3f70ded2773031a9923041cc641bd80ff58c7744745c4a49dab2678694ef6cf1 --reader-receipt "$event_receipt"
	/usr/bin/python3 -B triad-r7/audio-channel-field/build.py --check-programs --reader-receipt "$event_receipt"
	/usr/bin/python3 -B triad-r7/audio-state-field/test_field.py
	sha256sum --check triad-r7/audio-state-field/archives.sha256

Readback found 12,537 files. Only the reader and launcher changed. The other 12,535 file hashes, 3,834 hardlink groups and the security descriptor table matched. All 15,345 retained directory records matched after canonicalizing physical offsets and hardlink ID numbers. Both signed driver packages verified against their existing leaf certificates.

The normal launcher build reproduced the photographed executable. With the new reader staged, the compiler generated the same instructions and data definitions except for the SHA-256 literal and its five symbol uses. Changing that one literal in the photographed assembly while retaining the old symbol reproduced the entire 40,960-byte candidate launcher. In the two linked images, the literal moved from file offset 25,231 to 23,840. The linker changed 87 bytes in `.text` and 1,393 in `.rdata`. All 19 runtime pin rows retained their original addresses and groups. [Launcher proof](../../build/windows-triad-r7/ram-passive-audio-channel-1/verification.json#L1182)

The initial release command was `/usr/bin/python3 -B triad-r7/audio-channel-field/build.py --publish --reader-receipt "$event_receipt"`. The [packager](build.py) works on regular files in private staging. It moves the image and its audit together into a new output directory after checking the staged container.
