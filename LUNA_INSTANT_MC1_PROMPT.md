# Prompt for Luna: reproduce the controller-only MC1 instant finish

Luna, reproduce the **12-frame, `0'00"19` total** on Mario Circuit 1 from an empty Super Mario Kart power-on. Also recreate the app's reusable **pre-countdown state** for the `instant` driver. Use only in-game controller inputs. Do not edit the ROM, BizHawk, a savestate, RAM, or the input recording. Savestates are permitted as snapshots and for replaying the same input sequence. Keep the two reproduction paths distinct: the complete power-on recording taps L seven frames before the app's cached countdown point; the app's short run taps L immediately after that point. Both reach the same observed 12-frame finish.

## Setup and immutable inputs

1. Work at this repository's root on Windows with Python 3.12 and BizHawk 2.11.1 with its Snes9x core. `data/settings.json` must identify the user's unchanged US ROM and emulator folder. The ROM SHA-256 must be `2ada8919688087be60a6a48cace8f877add60c45d2e5d09e2442faa55be62a49`. Do not ship the ROM.
2. Use `examples/mc1-instant-019.words`. Its SHA-256 must be `7226ad45d9b97e7051cc54244a5b966e9ecf0772ff2c2e146dc7b2dfa9d429ae`. It has 13,756 lines, each `button_word frame_count`, totaling **268,389 frames**. Expand every line by repeating `button_word` exactly `frame_count` times. Each word is the SNES bit field for player 1 in its low 16 bits and player 2 in its high 16 bits. `0` means no buttons; `32` means player 1 L; `32768` means player 1 B. Preserve every frame, including zero-input frames. Never substitute wall-clock sleeps for game frames.
3. `tools/barcode_replay.lua` reads one expanded word per frame, sets both joypads, then advances one emulated frame. It only reads game memory and saves screenshots and savestates. `tools/reproduce_instant_mc1.py` validates hashes and setup, runs that Lua script from a new power-on with empty save RAM, checks the critical RAM values, and copies evidence into a new `data/barcode/instant-reproduction-*` directory. Inspect both scripts before running them.

## Full power-on replay: exact frame specification

Run `python tools/reproduce_instant_mc1.py` from the repo root. Let it finish. The input file is the complete frame-by-frame instruction; the table below locates the important transitions. Frame numbers are **one-based input frames**. Race frame 0 is input frame **267,809**.

| Input frames | Required action or state |
| --- | --- |
| 1–199,930 | Two-player GP lap underflow and return to the damaged character menu. Player 2 crosses backwards 138 times, then forwards once; player 1's character register becomes `0x0009` at input frame **189,203**. Follow the input file exactly. |
| 199,931–202,034 | Race with corrupted driver `0x1000`, then reach the later menu route. |
| 202,035–263,334 | 61,300 frames of the recorded RNG wait. This is required for this precise recording; do not shorten it. |
| 263,335–266,823 | Return to CHANGE DRIVER and move the corrupted cursor to the location that targets the debug flag. |
| 266,824–267,619 | Confirm the menu selection, choose Mario Circuit 1, and approach the race countdown. |
| 267,620–267,639 | No input. Before L, the lap word is not `0x8400`. |
| 267,640–267,641 | Player 1 L, word `32`, held for two input frames. The first new press sets the lap word to `0x8400`. |
| 267,642–267,684 | No input. |
| 267,685–267,809 | Hold player 1 B, word `32768`. Input frame 267,809 is GO and race frame 0. |
| 267,810–267,820 | Keep B held. Race frames 1–11; the lap word remains `0x8400`. |
| 267,821 | Keep B held. Race frame 12; the line crossing changes the lap word to `0x8500`, finishing the race. |
| 267,822–268,389 | Follow the remaining input exactly so the results screen appears. |

The verifier saves RAM, screenshots, and savestates around those checkpoints. At GO require map byte `$0124 = 7` (MC1), driver word `$1012 = 0` (Mario), debug-flag word `$1F05 = 0x8400` (therefore bit 2 of `$1F06` is set), and lap word `$10C0 = 0x8400`. At frame 267,820 require lap word `0x8400`. At frame 267,821 require lap word `0x8500` and stored total word `$10F2 = 0x1992`. The game results screen must show total **`0'00"19`** and best lap **`0'00"00`**. `0'00"00` is *not* the five-lap total.

Explain the mechanism after checking it: the damaged character menu, reached through the controller-only lap underflow, writes a value with bit 2 set at `$1F06`. A leftover ROM test function reacts to a fresh L press by putting racers on the last lap (`0x8400`). Mario then uses the ordinary start boost to cross the MC1 line at race frame 12. The complete route makes this happen inside the original game; the Lua script only supplies the recorded controller inputs and observes the result.

## Recreate the app state and its short replay

Run this from the repo root after setup:

```powershell
python -c "from kartsearch.core import files,store; from kartsearch.core.glitch import Starts; s=Starts(store.folder()/'starts',files.emulator()); x=s.get('mc1','instant'); print(x.state[0], x.map, x.driver)"
```

The first build may take minutes. It stores `countdown.State` under `data/starts/<ROM-and-core-key>/mc1-instant/`. Require map **7** and driver **0**. At this cached state, `$1F05 = 0x8400` and `$10C0 = 0x7F1D`: the debug switch is enabled but L has not yet changed the lap counter. This state is reusable; its folder is keyed by ROM and emulator core.

Use `examples/mc1-instant-019.json` as the short app run from that state. It contains exactly **163 countdown inputs** and **12 race inputs**: countdown frames 1–2 press L (`32` in the run-file pad encoding), frames 3–38 press nothing, frames 39–163 hold B (`1` in the run-file pad encoding), and race frames 1–12 keep B held. The app converts these pad bytes to the SNES words above. When replayed against `countdown.State`, the lap becomes `0x8400` and the finish occurs at race frame 12. The run ID is `5860c63856654760`. Upload it only to an MC1, 5-lap, `instant` project. The app files it in the glitch category; an ordinary judge's refusal is expected and does not negate the game's finish.

## Report and failure handling

Report the ROM hash, input-file hash, BizHawk/core identity, output evidence directory, cached countdown-state path, the GO and frame-12 RAM checks, and the on-screen total. Do not claim a physical-SNES test or a `0'00"00` total. If a checkpoint differs, preserve the inputs and logs and report the first differing frame. Check the ROM/core setup and whether BizHawk began one frame before its script; restart from a fresh power-on rather than altering a savestate or patching RAM. Keep the original input file unchanged.
