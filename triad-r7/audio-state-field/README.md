# Audio state origin RAM candidate

The [standalone image](../../build/windows-triad-r7/ram-passive-audio-state-origin-1/mocha-triad-passive-audio-state-origin-1.img) uses the one-GICC CPU-name field console with audio host-path v2. It is 269,516,800 bytes. Its SHA-256 is `3eefe8e6a428d170bb2ad2c4df307fd993be7b22662f1fd1c31b03f42930970b`. The [media audit](../../build/windows-triad-r7/ram-passive-audio-state-origin-1/verification.json) has SHA-256 `8b16167849843a9bebe10ad3b4e2d5e4d0bf17b8713361dfb0a7e594b0e1f00f`.

## Field console

On the RAM console, enter **4** for Details, then **8** for Audio state origin. Press Enter after each number. The action prints the [reader](../audio-state-origin/AUSTATE.EXE) output and returns to the main menu. The launcher displays progress every five seconds while waiting and ends its wait at 30 seconds. The reader has a 20-second deadline.

The launcher checks its RAM WinPE guard and the reader’s SHA-256 before starting the process. A verified transcript is available in RAM at `X:\MochaTriad\Logs\AUSTATE.TXT`. It contains the reader’s exact stdout bytes and a separate launcher footer with the observed exit code. Selecting Details 8 again displays the same verified transcript. Main menu **7** opens the RAM log viewer. A launcher failure prints its stage and any captured Win32 error. Main menu **8** opens the existing presence action. Main or Details **9** opens the existing audio host-path action.

| Native exit | Reader result |
| --- | --- |
| 20 | Completed the history scan for the same verified board endpoint. A zero-match scan can return 20. |
| 21 | Incomplete, including an unavailable event source, read limit or worker failure. |
| 22 | Refused, including guard failure or a changed endpoint or state. |
| 23 | Native timeout. The reader discards the in-progress history. |

On 5 December 2026, the [same-session fastboot record](<../2026-12-05-passive-state-origin-boot.json>) identified the target as `Mocha`, verified the image hash on the host and recorded `OKAY` for sending and booting. That record ends at the bootloader acknowledgement; it contains no Windows screen, CPU affinity result, GPU draw or listening test. The subsequent [tablet photograph transcription](<../2026-12-05-passive-state-origin-screen.json>) confirms Windows reported `NVIDIA Tegra K1 (ARM Cortex-A15)` and one active logical processor. The speaker snapshot showed one system render endpoint, not present, and `NO_ACTIVE` (preflight 13). Neither the CPU inventory nor the speaker snapshot ran a playback or four-core scheduling test.

The [Details 8 photograph](<../2026-12-05-passive-state-origin-history.json>) shows public state and registry DWORD both `0x00000004` for the board endpoint. The fixed RAM log file was not found (file-attributes error 2). `FILE_UNAVAILABLE`, counters 0/0/0 and exit 21 mean no event query ran. This path did not query the EventLog service. Details 8 now displays its cached report. The [subsequent GPU inventory](<../2026-12-05-passive-state-origin-gpu.json>) found one exact node, not started, Code 28, with no selected INF or allocated resources.

## Host verification

Run these commands from the project root. The image verifier reads the existing candidate by its expected full-image digest. It rebuilds the launcher, checks all WIM paths and streams, the EFI boot chain, BCD, signed driver packages and provider resolution. The keyboard and capture tests replay the actual staged launcher functions. Eight modeled executions of the ARMNT reader supply the stdout bytes in the native replay.

```sh
/usr/bin/python3 -B triad-r7/audio-state-field/build.py --verify 3eefe8e6a428d170bb2ad2c4df307fd993be7b22662f1fd1c31b03f42930970b
/usr/bin/python3 -B triad-r7/audio-state-field/test_field.py --native
/usr/bin/python3 -B triad-r7/audio-state-origin/packed.py --verify
sha256sum --check triad-r7/audio-state-field/archives.sha256
```

The input image SHA-256 is `8bef76116173e3aa9d299a98ed89c033dc58455de6b1f9449a2b71264bca66df` and its WIM SHA-256 is `232b9a306415782877a68587a90c09b11e34cdecf4aaa8256963202a7b184604`. The candidate WIM SHA-256 is `c2e1b28d067d9f5e04259a5951035bbaeed9c6c21790d06a4a5c9769ec4aa07e`. Its new member is the reader and its changed member is the launcher. The audit matched 12,535 other original file paths by content, 3,834 hardlink groups, and the complete security descriptor table. The boot partition has 22,481,408 bytes free. All nine earlier images matched the [prebuild archive hashes](archives.sha256).

The [packed-reader replay](<../audio-state-origin/packed.json>) used the reader extracted from this image. The WIM has the EventLog service and the enabled Audio Operational channel, but no staged EVTX or ETL. A completed scan with zero matches is not evidence that a state write never occurred. This image still carries the original signed audio driver, not the unsigned format repair.

The inherited BCD has test signing enabled. The inherited startup starts AudioEndpointBuilder and Audiosrv. The new reader runs on Details 8 and queries existing state. The candidate was verified on the host. Scheduling on CPU0–3, GK20A rendering, and board stereo playback still require hardware evidence.
