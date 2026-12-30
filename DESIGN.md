# How the tool is built

For people who want to change it. What it does is in the [README](README.md).

## Processes

| Process | Does | Ends |
|---|---|---|
| `python -m kartsearch.app` | The local server: JSON and plain pages. It starts the others and holds no state that is not in files | When its window is closed |
| `python -m kartsearch.search.director <project>` | Decides what is tried next and lets the card do it. One per project, one at a time on the card | On `stop`, at its limits, or when the server is gone |
| BizHawk | Drives a race for the judge, shows one, or lets the user drive | After its job |

They talk only through files in the data folder, so each of them can be stopped or replaced. `KARTSEARCH_DATA` chooses another data folder; tests always do.

```
data/settings.json                       paths of ROM and emulator, share of the card
data/starts/<rom+emulator>/<map-driver>/ countdown state, memory at GO, picture of the map: made on this computer, never shared
data/projects/<id>/project.json          map, driver, laps
                   runs/<frames>-<id>.json   every full run: inputs and what our copy says about them
                   verdicts/<id>.json        what the judge says. Only the judge writes here
                   traces/<id>.bin           what the game did in every frame, as the judge saw it. The verdict holds its hash
                   paths/<id>.bin            where the kart was in every frame, for pictures
                   status.json               what the search does now, about once a second
                   control.json              what the user wants: run, pause, stop, limits
                   log.jsonl                 what happened, one line each
                   search.json               where the search stands, to go on after a stop
```

Files are written whole or not at all (`core/store.write`). Times are in frames everywhere inside; `core/times.py` alone turns them into the game's times.

## A run

One byte of buttons per frame (B, Y, Left, Right, R, L, A, X from the lowest bit), 163 bytes for the countdown before GO, and the number of frames that the menus waited longer than usual. With the map, the driver and the number of laps this decides everything. Its name is a hash of exactly these things. All else in a run file is a remark, and an imported file loses its remarks.

## The judge (`core/judge.py`)

`Judge(folder, Starts(folder of the start states, emulator)).check(run, picture=None) -> dict`. It knows nothing of the search and imports nothing from `engine/` or `search/`. It returns this, and keeps it in `verdicts/<id>.json` when it is `verified` or `refused`:

| Field | Meaning |
|---|---|
| `verdict` | `verified`, `refused` or `trouble`. Trouble is tried once more, returned, and never kept |
| `kind` | Of a refusal: `unknown memory`, `critical memory`, or the name of the rule in `RULES`. Otherwise empty |
| `reason`, `frame` | Why, in a sentence, and the first frame concerned |
| `hundredths`, `time`, `laps`, `best_lap` | As the game itself shows them |
| `crossings`, `exact` | Frames in which the laps ended, and the exact finish, both from the game's positions. Rounded up they are the frames that the game counts |
| `frames`, `driven` | Frames as the game counts them, so that they always fit the time shown; and frames driven until the finish. `frames` is one more if the kart was carried over the last line |
| `replays` | One entry for the countdown and one for power-on: what was compared, hashes of trace and memory |
| `notes` | Allowed, but good to know, for example left and right pressed together, which a normal pad does not allow |
| `inputs` | Hash of everything that decides the race. It must fit the run that asks |
| `trace` | Hash of `traces/<id>.bin`: 8 numbers of 64 bits per frame, the first row at GO |
| `rom`, `emulator`, `core`, `files`, `judge` | Hashes and versions. If `files` or `judge` changes, the verdict is void |

Rules:

1. It takes only buttons, countdown, wait, map, driver and laps from the run. Whoever reads a verdict checks that it belongs to exactly this run.
2. The ROM is hashed inside the running console; all program files of the emulator have known hashes; settings are ours; no save data, cheats or patches; `player.lua` never writes to the game.
3. Two replays, from the countdown state and from power-on, each in a new folder of its own. Every frame of both is equal, and so are all memories of the console at GO and in the finish.
4. Map, driver, mode, clock, lap times and the record list in the cartridge's memory are read from the game and agree with the run and with the frames counted. A lap that ends in frame f has the time of f frames, or of f + 1 if the kart was being carried (below), and nothing else.
5. Memory outside `core/honest.json` does not change in any frame of the race. That file lists what honest but messy races change. It was measured, and it is part of the judge's version. Map, tables, driver, mode and the like are named as critical there. An address is added only when a plain drive changes it too and the routine of the game that does it is known.
6. Trouble (time limit, closed window, missing file) is never a refusal, and never a success.

A frame that the game itself did not finish in time has never been seen; if a refusal for unknown memory falls into one, the sentence says so.

### Laps that end while the kart is carried

In a frame the game first drives the kart, then its clock ticks, and then it moves a kart that is being carried back after a fall, by up to 2 pixels. It looks at the line after both movements. So a lap counts one frame more exactly when the kart is carried over the line. In memory: `$10A0` is `$0C` at the end of the frame before.

Counted in 3,842 bad drives on all 20 maps: 943 of 14,141 laps were late. All 943 were in that state, and none of the 13,198 others. On Mario Circuit 1, where nobody falls, there was none; on Rainbow Road 919 of 6,147.

The judge once refused such races. The measurement of honest drives had compared only their memory, never their lap times. Now `measure_memory.py` holds every drive against the rules about times too.

### What a verdict does not cover

The judge protects honest users from mistakes, not from each other. It does not see damage inside honest addresses, or damage repaired within one frame. Glitches that use only honest memory count as driving. A verdict is a file in `data/`, so only a run that you judged yourself is certain.

### A new map

Until a map is entered, a race there that changes memory outside the list gets `trouble`, never `refused`. To enter it:

1. Drive one race of at least two laps there, or upload one. It shows the way round.
2. `python tools/measure_memory.py race.json --drives 240`. Bad drivers of all eight kinds drive there. 50 drives took 580 s with six emulators at once, so 240 should take about 45 minutes. If nothing outside the list changed, the map is entered and you are done but for step 4. Fewer than 240 drives on a map never enter it.
3. Otherwise nothing is written, and the last lines say what a person must do. For an address that is not on the list: find the routine that writes it, with a debugger, and enter both. For critical memory: find out what the map does there and make a rule for it. In Ghost Valley 1 plain drives change the map itself.
4. `--check --seed 9 --drives 240`: how many drives that the list has never seen would it refuse? It must be none.

A changed list is a new version of the judge, so all verdicts are void afterwards.

Whether our copy of the rules agrees is another question. The director compares its rows with the judge's trace and marks where they part.

## The card (`platform/nvidia/card.py`)

`Card(source, world, share).call(kernel, count, *arguments)`, `put`, `table`, `xp`. Programs in `engine/*.h` use only what is declared in `engine/port.h`, so that another kind of card needs another `port.h` and not other programs. `share` is obeyed after every call. A call takes half a second at most, because Windows resets a card that is busy for about two; the size of a search follows the speed and the memory of the card. Nothing but the pip packages is needed to compile.

## The emulator (`platform/windows/emulator.py`)

`Emulator(folder, rom, work)` with `problems()`, `facts()`, `start(way)`, `play(...)`, `race(...)`, `watch(...)`, `drive(...)`, `stop()`. `player.lua` runs inside BizHawk. `checked.py` is the same emulator, but it keeps a race start only after the race has begun from it exactly as from power-on. `film.py` and `film.lua` record a run for a video as fast as they can (a picture of every frame, the sound, the buttons that the game read); `kartsearch/video/film.py` puts it together afterwards. They stand apart from `emulator.py` and `player.lua` because a change there makes every verdict old.

Every job has a folder of its own. BizHawk runs a script in the script's folder, so the script and all files are copied there and Lua sees only bare names. Lua cannot open paths with letters of another alphabet; with bare names data folder, game and BizHawk may lie anywhere. Very long paths do not work, and `problems()` says so.

Both files belong to the judge's version. Jobs that only the search needs are in `search_jobs.py` and `search_jobs.lua`, where a change voids no verdict: `at_go(emulator, state, patterns)` gives the kart's memory at GO for many countdowns.

## JSON

`GET` never changes anything. `POST` needs the header `X-Kartsearch: 1`, or the token that the plain pages carry in their forms. The server listens on 127.0.0.1 only and refuses other hosts and origins. Errors are `{"error": {"code": "busy", "text": "sentence for people"}}` with a fitting status (409 when the emulator or the card is taken). Lists take `?limit=` and `?after=`. Everything in `app/static/` is served under `/static/`, so that a richer page needs no second server.

| Address | |
|---|---|
| `GET /api` | Version of the tool and of this list |
| `GET /api/setup`, `POST /api/setup` | Paths and limits; what is missing; the card |
| `POST /api/setup/choose` | Opens a window of Windows to choose the ROM or the emulator |
| `POST /api/setup/sample` | Judges the sample run. Gives a job |
| `POST /api/setup/gpu-check` | Tests the graphics card. Gives a job |
| `POST /api/maps/check` | Compares our copy of the rules with the game on a map (`map`, `driver`, `drives` from 1 to 200, `seed`). Gives a job |
| `GET /api/choices` | Maps with how well the tool knows them, drivers with their kinds |
| `GET /api/projects`, `POST /api/projects` | All projects; a new one (`map`, `driver`, `laps`) |
| `GET /api/projects/<id>` | Its facts, best run, status, control |
| `POST /api/projects/<id>/search` | `want` (run, pause, stop), `share`, `minutes` |
| `GET /api/projects/<id>/runs`, `/runs/<run>` | Runs with times, laps, origin and verdict |
| `GET /api/projects/<id>/runs/picker?q=&ready_only=&limit=&after=` | Finds runs by text, and says which can be compared |
| `POST /api/projects/<id>/runs` | Upload: a run file or a BizHawk movie |
| `POST /api/projects/<id>/drive` | Opens the emulator for the user. Gives a job |
| `POST /api/projects/<id>/runs/<run>/check`, `/watch` | Judge it; show it. Gives a job |
| `GET /api/projects/<id>/runs/<run>/file`, `/movie`, `/path` | Run file, BizHawk movie, the way as numbers |
| `GET`, `POST /api/projects/<id>/runs/<run>/video`; `GET .../video.mp4`; `POST .../video/show` | Videos of a run, with or without the controller and lap times: where they are, make one (a job), the file, show it in the Explorer |
| `GET /api/projects/<id>/compare?a=&b=` | Time between two runs along the way |
| `GET /api/projects/<id>/map.png`, `/lines`, `/log` | The map with its Thwomps (1024 × 1024 pixels, the unit of all positions), the lines being tried now, what happened |
| `GET /api/projects/<id>/potential` | Time left: the fastest tenths of a lap over all verified runs, against the best run. An estimate |
| `GET /api/projects/<id>/shortcuts` | Places where a shorter way might exist, and what the search found there |
| `GET /api/queue`, `POST /api/queue`, `/api/queue/items`, `/api/queue/items/<id>` | Projects that the search works through one after the other, each with its minutes (`queue.json` in the data folder) |
| `GET /api/drivers`, `POST /api/drivers` | Compare the four kinds of drivers on a map with the same minutes |
| `GET /api/jobs`, `/api/jobs/<id>`, `POST /api/jobs/<id>/cancel` | Work that takes a while: state, progress, result, error |

The pages under `/` show the same data and submit to the same form routes with or without JavaScript. The local stylesheet and script support the interface, including live updates and run comparison.

## Tests

`python -m pytest tests` runs what needs no card, no emulator and no ROM. `--card` and `--emulator` add the rest. Every rule of the judge has a false run that only this rule catches.
