# Corrupted kart and instant finish evidence

The app's `barcode`, `barcodex`, and `instant` driver choices replay controller inputs on the configured US ROM (SHA-256 `2ada8919688087be60a6a48cace8f877add60c45d2e5d09e2442faa55be62a49`). Their reusable countdown states are cached by ROM and emulator core under `data/starts`. The input sequence is stored in `kartsearch/core/barcode.json`; `kartsearch/platform/windows/glitch.lua` sets two joypads, reads memory to check the result, and saves states. It does not write game memory or change the ROM.

## Reproduction

In a two-player GP race, player 2 crosses the line backwards 138 times and then forwards once. In our independent trace, the forward crossing changed player 1's driver register from `0x0000` to `0x0009` in the same frame. The damaged character menu then permits out-of-range driver numbers. The saved 199,930-frame power-on prefix reaches that menu with controller inputs alone. App playback from the same configured ROM generated these countdown states:

| Choice | Map checked | Game's map | Game's driver |
| --- | --- | ---: | ---: |
| Mr. Barcode | Mario Circuit 1 | 7 | `0x24A2` |
| Barcode 0x24FE | Mario Circuit 1 | 7 | `0x24FE` |
| Mr. Barcode | Rainbow Road | 5 | `0x24A2` |
| Instant finish, Mario | Mario Circuit 1 | 7 | `0x0000` |

The `instant` selection takes a longer in-game menu route to enable a leftover test switch. Press L during the countdown. In the integrated app's real emulator playback, the lap counter was 132 at GO, rose to 133 at frame 12, and the race finished in 12 frames with a displayed total of `0"19`. The source folder `runs/barcode/wf-instant` also holds a complete 268,389-frame input recording from power-on and a results screenshot; its best-lap record reads `0"00`. The console time represented by that recording is approximately `268389 / 60 / 3600 = 1.243` hours. It is input playback time, not GPU benchmark time.

The repository now includes that full recording in `examples/mc1-instant-019.words`, a checkpoint verifier in `tools/reproduce_instant_mc1.py`, and a step-by-step agent handoff in `LUNA_INSTANT_MC1_PROMPT.md`.

## What the results mean

Existing completed MC1 runs in `runs/barcode/apprun.txt` give Mr. Barcode `0x24A2` a 284-frame `4"71` five-lap time and `0x24FE` a 234-frame `3"88` time. The 12-frame instant result is the fastest observed five-lap completion here. The lap counter manipulation means the instant route does not physically drive five full circuits. It nevertheless reaches the game's results screen and records a total and best lap. No five-lap total of `0"00` has been demonstrated.

The ordinary GPU search and race judge model standard time trials. They cannot search corrupted driver physics or the instant switch. The app therefore lets these choices be selected, driven in BizHawk, watched, exported, and compared, while keeping their outcomes in the glitch category rather than claiming ordinary verification. Starts on maps beyond MC1 and Rainbow Road can be built from the same menu prefix, but finishes there have not all been tested. The menu sequence is tied to the configured ROM and emulator core. Real hardware reproduction, a shorter instant route, and code execution through other corrupted pointers remain unverified.
