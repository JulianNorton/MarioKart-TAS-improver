# MarioKart-TAS-improver

A tool that helps to solve for fast time-trial races in Super Mario Kart (SNES) on your own computer. It has it's own version of the physics engine to try millions of changes and figure out which ones make the run faster.

## What you need

- Windows.
- An Nvidia graphics card with a current driver (tested with 621.47; older ones are not tested). No CUDA toolkit is needed. Without one you can judge, watch and compare runs, but not search.
- 64-bit Python 3.12 ([python.org](https://www.python.org/downloads/)). `start.cmd` also takes 3.13 and 3.14, which probably work, too.
- Your own ROM of Super Mario Kart, **US version**, not zipped (`.sfc` or `.smc`). The tool comes _without_ the game..
- [BizHawk 2.11.1](https://github.com/TASEmulators/BizHawk/releases/tag/2.11.1), unzipped unchanged into a folder of its own, with the Windows components that BizHawk itself asks for. Other versions are not supported.

## How to start

Double-click `start.cmd`. The first time it makes a private Python environment (`.venv`) and asks before it downloads what it needs: numpy and cupy with Nvidia's CUDA parts, in the versions of `requirements.txt`. That is about 1.7 GB of download and 2.6 GB in `.venv` (pip also keeps a copy of the download in your user folder). Then it opens your browser. Without long path support in Windows, the folder of the tool must have a short path (115 characters at most); `start.cmd` says so. If an installation is cut off, start it again. The pages work without JavaScript. Closing the program's window stops the tool and its searches.

Without `start.cmd`: `pip install -r requirements.txt` and then `python -m kartsearch.app` (options: `--port`, `--no-browser`).

## The five steps

1. **Set up.** Choose your ROM and EmuHawk.exe in the BizHawk folder, then run the sample check: the real game drives a race that comes with the tool.
2. **Choose.** A map, a driver and the number of laps make a project.
3. **First run.** Start the search (it finds its own), upload a run file or a BizHawk movie, take over a run of another project, or drive one yourself: the race stands still until you press the space bar. A movie in which the race was paused cannot be used.
4. **Improve.** The search runs until you stop it, or for as long as you say. You can set how much of the card it may use, pause it and go on later. The first start builds programs for your card: do not stop it. On the computer where the tool was built (GeForce RTX 4080 SUPER, card at half, nothing built before), the first run appeared after 41 to 91 s in four starts. While other programs kept the card busy, the first run once took 188 s. A search without a time limit runs until you stop it or close the tool; the pages show since when it runs.
5. **Results.** Watch runs in the emulator, compare two along the way, judge one or all that are not judged, export them as a run file or as a BizHawk movie. On the page of a run, "Export video" makes an MP4 with sound, with the controller and the lap times at the side or without; it lands in `data/videos`. It takes about one to two minutes for a race, faster and in 2560 x 1440 if you have ffmpeg (`winget install Gyan.FFmpeg`); without it, the video encoder of Windows makes 1920 x 1080. "Time left" adds up the fastest tenth of a lap of all verified runs and says where the best one loses most; it is an estimate, not a promise.

## More than one project

The **Queue** searches projects one after the other, also over night, each for the minutes that you give it. After a restart of the tool it waits until you start it again. **Compare drivers** puts the four kinds of drivers of one map into the queue with the same minutes and shows their best verified times side by side. One attempt each does not decide small differences.

## What to expect

From nothing, on a GeForce RTX 4080 SUPER with the whole card, five attempts each, all races verified by the real game:

| Map (Donkey Kong Jr., 5 laps) | After | Best | Median | Worst |
|---|---|---|---|---|
| Mario Circuit 1 | 7 minutes | 50"08 | 50"29 | 50"48 |
| Rainbow Road | 8 minutes | 1'19"84 | 1'19"99 | 1'20"07 |

The sample race in this folder (49"66) shows that Mario Circuit 1 can be driven faster. A slower card needs longer.

Improve offers the standard search, learned scoring, and adaptive window search. The standard search alternates between building new racing lines and improving saved ones. Learned scoring fits a correction to the search heuristic using variations of a saved run. Adaptive windows try different edits along the best saved run and replay a shortlist to the finish before keeping a gain.

The driver list also includes Mr. Barcode, the faster MC1 barcode kart `0x24FE`, and an MC1 instant-finish route. Their starts replay controller inputs through the unmodified game and are cached for reuse on other maps. The first setup can take several minutes. These glitched runs can be driven and inspected, but the normal GPU search and judge do not model them. See [the reproduction and limits](BARCODE.md).

To compare algorithms on the same saved run, use `python tools/measure_search.py --run <run.json> --ways mixture learn adaptive --beginnings 1 --seconds 300 --share 0.5 --out measured/from-run`. This uses five minutes of CUDA event time per search at the requested duty cycle and saves its results in a separate folder. Use `--judge measured/from-run` to check the resulting runs in BizHawk.

## What "verified" means

The unmodified game, in BizHawk 2.11.1 with its Snes9x core, drove the run twice, once from the countdown and once from power-on. Every frame of both was equal, the game itself shows the map, the driver and the time, and no memory changed that an honest race leaves alone. Only the buttons of a run are taken from a file; whatever else a file claims is ignored. A verdict holds for one run, one ROM, one emulator and one version of the judge: when one of these changes, the run shows as not judged and can be judged again.

It does not mean that the race was driven on a real console.

## What is _not supported_ yet

- Maps: Mario Circuit 1 and Rainbow Road are known well. The other maps (including their ramps, jumps, deep mud, water or ice) are not yet supported and marked "not tested yet".
- Time trials only, US (NTSC) version only, Windows and Nvidia only.
- The search does not work with every map and driver yet; the Choose page says with which not, and why. Where a project can still be made, runs can be driven, watched and compared there.

## If something goes wrong

- **A window says "Couldn't find firmware SNES+DSP1b".** BizHawk has opened the game with its other SNES core (BSNES), which needs an extra file. The tool's own buttons never do that. In your own BizHawk, choose Config > Preferred Cores > SNES > Snes9x.
- **An uploaded movie is refused because of its core.** A movie plays only in the core that recorded it. Record it again with Snes9x (see above), starting at power-on.
- **The emulator check fails.** Unzip the official BizHawk 2.11.1 again into an empty folder. Extra or changed program files are refused.
- **The search ends by itself.** The Improve page shows what it printed; the whole output is in `search.txt` in the project's folder.
- **The computer becomes slow.** Lower the share of the card on the Set up or Improve page.

## Where your data is

Everything the tool makes is in the folder `data` next to this file (or where the environment variable `KARTSEARCH_DATA` points): settings, one folder for every project with its runs and verdicts, your exported videos (`data/videos`), and files made from your ROM (emulator states, pictures of maps, memory).

The folders `data/starts` and `data/work`: they contain parts of the game. To share a run, export the run file or the movie where their emulator will press the buttons.

## For developers

How the parts fit together and the JSON addresses: [DESIGN.md](DESIGN.md) and [API.md](API.md). The interface uses the existing form routes and local assets in `kartsearch/app/static/`.

Buttons, cards, badges, alerts, form controls and tables adapt shadcn/ui’s New York components as native HTML and CSS. The theme and component styles are bundled in `kartsearch.css` and need no JavaScript package manager or build step. [Upstream components](https://github.com/shadcn-ui/ui/tree/main/apps/v4/registry/new-york-v4/ui) · [Bundled MIT license](kartsearch/app/static/SHADCN-LICENSE.txt)

The interface serves Adobe’s Source Sans 3 variable font locally. [Source Sans 3 release](https://github.com/adobe-fonts/source-sans/releases/tag/3.052R) · [Bundled SIL Open Font License](kartsearch/app/static/SOURCE-SANS-3-OFL.txt)

Tests: `pip install pytest`, then `python -m pytest tests` (no card, emulator or ROM needed). `--card` and `--emulator` add the tests that need them.

**Another system or graphics card** gets a folder of its own in `kartsearch/platform/`: for a system, what `windows/emulator.py` does (start the emulator, press the buttons, read the memory); for a card, what `nvidia/card.py` offers, plus its own version of `engine/port.h`. A port has to pass the same tests. None has been built.
