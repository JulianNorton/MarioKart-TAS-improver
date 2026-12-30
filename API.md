# The JSON addresses, with one example each

The server listens on 127.0.0.1 only (port 8642, or the next free one). `POST` needs the header `X-Kartsearch: 1`. A request with another `Host`, or with the `Origin` of another site, is refused. `GET` changes nothing. A driver or a map that the search cannot take yet has `search: false` and a sentence in `search_refusal` in `/api/choices` (the project has `search_refusal` too); starting its search is answered with 409 and the code `not-possible`. Files in `kartsearch/app/static/` are served under `/static/`.

The examples are cut short: `...` stands for more of the same. A job is answered with status 202; ask `/api/jobs/<id>` until `state` is not `running`. One emulator job runs at a time; a second gets 409 with the code `busy`.

### GET /api

```
{"name": "kartsearch", "version": "0.1.0", "data": "C:\\kartsearch\\data", "addresses": ["GET /api", "GET /api/setup", "..."]}
```

### POST /api/setup/sample

Judges the sample run. Gives a job. Sent: `{}`. Status 202.

```
{"id": "6b33788202", "kind": "sample", "state": "running", "text": "The real game drives the sample run twice (about a minute)", "project": null, "run": null, "result": null, "error": null, "seconds": 0.0}
```

### GET /api/setup

`sample` is the stored verdict of the sample run; `missing` holds sentences for people.

```
{"share": 0.5, "rom": {"path": "C:\\games\\smk.sfc", "ok": true, "text": "US version of Super Mario Kart"}, "emulator": {"path": "C:\\BizHawk-2.11.1", "ok": true, "problems": [], "facts": {"ok": true, "problems": [], "emulator": "BizHawk 2.11.1", "core": "Snes9x", "folder": "C:\\BizHawk-2.11.1", "...": "..."}}, "card": {"ok": true, "name": "NVIDIA GeForce RTX 4080 SUPER", "memory": 17170825216, "free": 15794700288, "cuda": 12090, "cupy": "14.2.0"}, "packages": {"numpy": "2.3.5", "cupy": "14.2.0"}, "sample": {"map": "Mario Circuit 1", "driver": "Donkey Kong Jr.", "laps": 5, "verdict": "verified", "time": "49\"66", "reason": "The game drove it twice, from the countdown and from power-on, and shows 49\"66"}, "missing": [], "can_judge": true, "ready": true, "data": "C:\\kartsearch\\data"}
```

### POST /api/setup

Empty or missing fields stay as they are. The answer is that of GET /api/setup, plus `note`.

```
Sent: {"rom": "C:\\games\\smk.sfc", "emulator": "C:\\BizHawk-2.11.1", "share": 0.5}
```

### POST /api/setup/choose

Opens a window of Windows on this computer, in which the user chooses the ROM (`rom`) or EmuHawk.exe (`emulator`), and saves the choice. The answer comes when the window is closed; it is that of POST /api/setup.

```
Sent: {"what": "rom"}
```

### POST /api/setup/gpu-check, POST /api/maps/check

Test the graphics card; compare our copy of the rules with the game on a map (`map`, `driver`, `drives` from 1 to 200, `seed`). Both give a job, like the sample check.

### GET /api/choices

```
{"maps": [{"key": "mc1", "name": "Mario Circuit 1", "cup": "Mushroom Cup", "state": "ready", "ready": true}, {"key": "dp1", "name": "Donut Plains 1", "cup": "Mushroom Cup", "state": "not tested yet", "ready": false}, "..."], "drivers": [{"key": "dkjr", "name": "Donkey Kong Jr.", "kind": "heavy", "search": true, "search_state": "ready", "search_refusal": null}, {"key": "bowser", "name": "Bowser", "kind": "heavy", "search": true, "search_state": "ready", "search_refusal": null}, "..."], "laps": [5, 4, "..."]}
```

### POST /api/projects

Makes a project or opens it. Sent: `{"map": "rr", "driver": "dkjr", "laps": 5}`. Status 200.

```
{"id": "rr-dkjr-5", "map": "rr", "map_name": "Rainbow Road", "map_state": "ready", "driver": "dkjr", "driver_name": "Donkey Kong Jr.", "driver_kind": "heavy", "laps": 5, "made": "2026-12-29 04:06:27", "runs": 0, "best": null, "best_verified": null, "search": {"state": "stopped", "pid": 48836, "began": 1798535193.583, "job": null, "lines": [], "error": null, "why": "Stopped by the user", "best": null, "best_verified": null, "uncounted": null, "families": [], "jobs": 1, "tries": 1616410044, "spent": 9.137, "at": 1798535227.687, "share": 0.5, "paused": 0.0, "want": "stop", "minutes": 2.0}, "search_refusal": null}
```

### GET /api/projects

`?limit=` and `?after=<id>`; `next` is the value for `after`, or null.

```
{"items": [{"id": "rr-dkjr-5", "map": "rr", "map_name": "Rainbow Road", "map_state": "ready", "driver": "dkjr", "...": "..."}], "next": null}
```

### GET /api/projects/<id>

```
{"id": "rr-dkjr-5", "map": "rr", "map_name": "Rainbow Road", "map_state": "ready", "driver": "dkjr", "driver_name": "Donkey Kong Jr.", "driver_kind": "heavy", "laps": 5, "made": "2026-12-29 04:06:27", "runs": 0, "best": null, "best_verified": null, "search": {"state": "stopped", "pid": 48836, "began": 1798535193.583, "job": null, "lines": [], "error": null, "why": "Stopped by the user", "best": null, "best_verified": null, "uncounted": null, "families": [], "jobs": 1, "tries": 1616410044, "spent": 9.137, "at": 1798535227.687, "share": 0.5, "paused": 0.0, "want": "stop", "minutes": 2.0}, "search_refusal": null}
```

### POST /api/projects/<id>/search

Set `want` to `run` for the standard search, `learn` for learned scoring, or `adaptive` for adaptive window search. Use `pause` or `stop` to control a running search. Starting a paused search resumes its current algorithm. The response includes `way` and `state`. `share` and `minutes` are optional. Sent: `{"want": "run", "share": 0.5, "minutes": 8}`. Status 200.

```
{"state": "starting", "want": "run", "way": "mixture", "share": 0.5, "minutes": 8.0}
```

### GET /api/projects/<id>/lines

`lines`: what is being tried; `best`: the best run; `at`: where a search for a first run is; `thwomps`: where they stand, and the laps in which the best run goes through the place, so that it would touch the Thwomp if it were down. Positions in pixels of map.png.

```
{"state": "running", "lines": [[[88.25, 757.25], [89.75, 742.5], "..."], [[88.25, 757.25], [89.75, 742.5], "..."], "..."], "at": null, "best": [[70.0, 448.0], [70.0, 448.0], "..."], "best_run": "d799b816254c1e4b", "thwomps": [{"at": [604, 60], "laps": [3]}, "..."]}
```

### GET /api/projects/<id>/picture.png

The map with the best run, the lines being tried and the Thwomps drawn into it (pink: in the way of the best run, else grey).

```
<66665 bytes, a file>
```

### GET /api/projects/<id>/map.png

The map with its Thwomps, without any run, 1024 x 1024 pixels.

```
<12182 bytes, a file>
```

### GET /api/projects/<id>/log?limit=

```
{"items": [{"at": "2026-12-29 04:09:07", "what": "best", "text": "1'22\"08 (4945 frames): first run 1", "frames": 4945, "exact": 4944.233, "...": "..."}, {"at": "2026-12-29 04:09:07", "what": "first run", "text": "Family 1 begins with 1'22\"08 (4945 frames)", "frames": 4945, "id": "d799b816254c1e4b"}]}
```

### GET /api/projects/<id>/runs?limit=&after=

The fastest first. `place` is `runs` (found by the search, or verified) or `uploads` (from outside and not verified). `verdict` is null, verified or refused; `old_verdict` says what an older judge said, which does not count any more; `counted` is false for a refused run and for one made from a refused run. A check that did not work (trouble) is only in the job and the log.

```
{"items": [{"id": "d799b816254c1e4b", "time": "1'22\"08", "frames": 4945, "exact": 4944.233, "laps": ["16\"64", "16\"41", "..."], "...": "..."}], "total": 1, "next": null}
```

### GET /api/projects/<id>/runs/picker?q=&ready_only=&limit=&after=

Finds runs by text. `items` say with `comparable` and `not_comparable_reason` whether a run can be compared.

### POST /api/projects/<id>/runs/<run>/check

Judges the run. Sent: `{}`. Status 202.

```
{"id": "6b3378c603", "kind": "check", "state": "running", "text": "The real game drives the run twice (about a minute or two)", "project": "rr-dkjr-5", "run": "d799b816254c1e4b", "result": null, "error": null, "seconds": 0.0}
```

### GET /api/jobs/<id>

`state`: running, done, error, cancelled. The result of a judging job is `{run, verdict}`.

```
{"id": "6b3378c603", "kind": "check", "state": "done", "text": "The real game drives the run twice (about a minute or two)", "project": "rr-dkjr-5", "run": "d799b816254c1e4b", "result": {"run": "d799b816254c1e4b", "verdict": {"run": "d799b816254c1e4b", "inputs": "a22c0be735fa589deb592a4fcdf9eb2c3e4749c3532ae5849b2fb61fc70d65a0", "verdict": "verified", "kind": null, "reason": "The game drove it twice, from the countdown and from power-on, and shows 1'22\"08", "...": "..."}}, "error": null, "seconds": 20.4}
```

### GET /api/projects/<id>/runs/<run>

`check` is the judge's whole verdict, or null.

```
{"id": "d799b816254c1e4b", "time": "1'22\"08", "frames": 4945, "exact": 4944.233, "laps": ["16\"64", "16\"41", "..."], "source": "first run 1", "made": "2026-12-29 04:09:07", "verdict": "verified", "reason": "The game drove it twice, from the countdown and from power-on, and shows 1'22\"08", "verified": true, "old_verdict": null, "counted": true, "place": "runs", "project": "rr-dkjr-5", "parent": "", "wait": 0, "check": {"run": "d799b816254c1e4b", "inputs": "a22c0be735fa589deb592a4fcdf9eb2c3e4749c3532ae5849b2fb61fc70d65a0", "verdict": "verified", "kind": null, "reason": "The game drove it twice, from the countdown and from power-on, and shows 1'22\"08", "frame": null, "map": "rr", "driver": "dkjr", "of_laps": 5, "frames": 4945, "hundredths": 8208, "time": "1'22\"08", "laps": ["16\"64", "16\"41", "..."], "best_lap": "16\"30", "crossings": [1002.651, 1990.099, "..."], "exact": 4944.233, "replays": [{"way": "countdown", "frames": 4945, "memory": "6bdb105cb9194124e1ebce066652f1447137d78a313cb22e11005fac20caa9f9", "go": {"CARTRAM": "2048 5630E20D5502AF657CB95F4077ADE885B732FBB10409E971E77698FB04147351", "WRAM": "131072 7312A45F9395AF57364855AF88EC7380F810EE1EE54BE793BA81F1D1B2535287", "VRAM": "65536 17E9A3163C59DFC6BC122855F58977B57A3DD040EFFE0F9CB23DD9D113E47CCA", "CARTROM": "524288 2ADA8919688087BE60A6A48CACE8F877ADD60C45D2E5D09E2442FAA55BE62A49"}, "end": {"CARTRAM": "2048 5630E20D5502AF657CB95F4077ADE885B732FBB10409E971E77698FB04147351", "WRAM": "131072 2CD64C1E0A48C4BE6626BAC9BE16095A6BDC4E61D9B61D5D18A2C6B5E31D6EBB", "VRAM": "65536 A2F8F5728C909092FF81292288C769E844D89630A9466EC8F0311B62F3131797", "CARTROM": "524288 2ADA8919688087BE60A6A48CACE8F877ADD60C45D2E5D09E2442FAA55BE62A49"}, "after": {"CARTRAM": "2048 B2CFC96C73C14E46A4203A5930C1EA353F361C3D6DC68B93D7E88EB8C6D0C4D1", "WRAM": "131072 02E498584F27B07924161F1375D992C3B50192DFF17F45D94F5CA73761B8A621", "VRAM": "65536 1AAE4F62606FD4345721EE1FA4414EE511C6F23EF819D07E3EEE31DD16E30489", "CARTROM": "524288 2ADA8919688087BE60A6A48CACE8F877ADD60C45D2E5D09E2442FAA55BE62A49"}}, {"way": "power-on", "frames": 4945, "memory": "6bdb105cb9194124e1ebce066652f1447137d78a313cb22e11005fac20caa9f9", "go": {"CARTRAM": "2048 5630E20D5502AF657CB95F4077ADE885B732FBB10409E971E77698FB04147351", "WRAM": "131072 7312A45F9395AF57364855AF88EC7380F810EE1EE54BE793BA81F1D1B2535287", "VRAM": "65536 17E9A3163C59DFC6BC122855F58977B57A3DD040EFFE0F9CB23DD9D113E47CCA", "CARTROM": "524288 2ADA8919688087BE60A6A48CACE8F877ADD60C45D2E5D09E2442FAA55BE62A49"}, "end": {"CARTRAM": "2048 5630E20D5502AF657CB95F4077ADE885B732FBB10409E971E77698FB04147351", "WRAM": "131072 2CD64C1E0A48C4BE6626BAC9BE16095A6BDC4E61D9B61D5D18A2C6B5E31D6EBB", "VRAM": "65536 A2F8F5728C909092FF81292288C769E844D89630A9466EC8F0311B62F3131797", "CARTROM": "524288 2ADA8919688087BE60A6A48CACE8F877ADD60C45D2E5D09E2442FAA55BE62A49"}, "after": {"CARTRAM": "2048 B2CFC96C73C14E46A4203A5930C1EA353F361C3D6DC68B93D7E88EB8C6D0C4D1", "WRAM": "131072 02E498584F27B07924161F1375D992C3B50192DFF17F45D94F5CA73761B8A621", "VRAM": "65536 1AAE4F62606FD4345721EE1FA4414EE511C6F23EF819D07E3EEE31DD16E30489", "CARTROM": "524288 2ADA8919688087BE60A6A48CACE8F877ADD60C45D2E5D09E2442FAA55BE62A49"}}], "notes": [], "rom": "2ada8919688087be60a6a48cace8f877add60c45d2e5d09e2442faa55be62a49", "emulator": "BizHawk 2.11.1", "core": "Snes9x", "files": "3db4cf346762757b", "judge": "58a31d99b5330fb3", "made": "2026-12-29 04:09:46", "trace": "3abac8be7b14dd1a798b3eb221b1de3389c258da933bda101747d155a20f4a7c"}, "has_way": true}
```

### GET /api/projects/<id>/runs/<run>/file

A download: the run file.

```
{"map": "rr", "driver": "dkjr", "laps": 5, "countdown": "eNpjYCAEGAcaAAAhZACC", "buttons": "eNqtmLFqA0EMRDmIIU5niAuXKVLk/38woGkeDDPobE+16M63Wkkz0vo4hNvga/A9eAD3wd9A60eF3uRv...", "crossings": [1002.651, 1990.099, "..."], "source": "first run 1", "parent": "", "made": "2026-12-29 04:09:07", "wait": 0, "format": 1, "id": "d799b816254c1e4b", "frames": 4945, "time": "1'22\"08", "lap_times": ["16\"64", "16\"41", "..."]}
```

### GET /api/projects/<id>/runs/<run>/movie

A download: a BizHawk movie (.bk2) from power-on.

```
<2260 bytes, a file>
```

### GET /api/projects/<id>/runs/<run>/path

One entry per frame from GO; x and y in pixels of map.png.

```
{"run": "d799b816254c1e4b", "columns": ["x", "y", "..."], "points": [[70.0, 448.0, "..."], [70.0, 448.0, "..."], "..."]}
```

### GET /api/projects/<id>/compare?a=&b=

`gap`: frames that b is behind a at a tenth of a lap; `change`: what was lost or won inside it.

```
{"a": {"id": "d799b816254c1e4b", "time": "1'22\"08", "frames": 4945, "exact": 4944.233, "laps": ["16\"64", "16\"41", "..."], "source": "first run 1", "made": "2026-12-29 04:09:07", "verdict": "verified", "reason": "The game drove it twice, from the countdown and from power-on, and shows 1'22\"08", "verified": true, "old_verdict": null, "counted": true, "place": ""}, "b": {"id": "d799b816254c1e4b", "time": "1'22\"08", "frames": 4945, "exact": 4944.233, "laps": ["16\"64", "16\"41", "..."], "source": "first run 1", "made": "2026-12-29 04:09:07", "verdict": "verified", "reason": "The game drove it twice, from the countdown and from power-on, and shows 1'22\"08", "verified": true, "old_verdict": null, "counted": true, "place": ""}, "laps": 5, "total": 0.0, "total_seconds": 0.0, "points": [{"lap": 1, "tenth": 1, "frame": 108.63, "gap": 0.0, "seconds": 0.0, "...": "..."}, {"lap": 1, "tenth": 2, "frame": 206.13, "gap": 0.0, "seconds": 0.0, "...": "..."}, "..."], "tenths": [{"tenth": 1, "change": 0.0, "change_seconds": 0.0}, {"tenth": 2, "change": 0.0, "change_seconds": 0.0}, "..."]}
```

### POST /api/projects/<id>/check

Judges every run that has no verdict, one after the other, as one job. Status 409 as here when there is none.

```
{"error": {"code": "nothing", "text": "Every run of this project is judged already"}}
```

### POST /api/projects/<id>/runs/<run>/watch

Shows the run in an emulator window. `seconds` (optional) closes it by itself. Sent: `{"seconds": 5}`. Status 202.

```
{"id": "6b3378db04", "kind": "watch", "state": "running", "text": "Getting the start of the race", "project": "rr-dkjr-5", "run": "d799b816254c1e4b", "result": null, "error": null, "seconds": 0.0}
```

### GET /api/projects/<id>/runs/<run>/video

Where the videos of this run lie: one with the controller and the lap times at the side, one without. `null` where there is none.

```
{"with": {"file": "C:\\kartsearch\\data\\videos\\rr-dkjr-5-1m19s96-4817-81341633999639ba-with-overlay.mp4", "bytes": 258524913}, "without": null}
```

### POST /api/projects/<id>/runs/<run>/video

Makes a video (MP4 with sound). `overlay` (optional) is `with` (as when it is left out) or `without`. Status 202; a job of the kind `video`. Its result has `video` with `file`, `bytes`, `encoder`, `overlay` and `finish` (the frame of the finish).

### GET /api/projects/<id>/runs/<run>/video.mp4

The video itself; `?overlay=without` for the other one. It answers to `Range`, so that a player can jump. Status 404 when there is none.

### POST /api/projects/<id>/runs/<run>/video/show

Opens the folder of the video in the Explorer. `overlay` as above.

### POST /api/projects/<id>/drive

Opens the emulator for your own drive. `seconds` (optional) closes it by itself. Sent: `{"seconds": 8}`. Status 202.

```
{"id": "6b3378e105", "kind": "drive", "state": "running", "text": "Getting the start of the race", "project": "rr-dkjr-5", "run": null, "result": null, "error": null, "seconds": 0.0}
```

### POST /api/jobs/<id>/cancel

Sent: `{}`. Status 200.

```
{"id": "6b3378e105", "kind": "drive", "state": "running", "text": "Click into the emulator window and press the space bar (gamepad: Start): then th...", "project": "rr-dkjr-5", "run": null, "result": null, "error": null, "seconds": 0.0}
```

### GET /api/jobs

```
{"items": [{"id": "6b3378e105", "kind": "drive", "state": "cancelled", "text": "Click into the emulator window and press the space bar (gamepad: Start): then th...", "project": "rr-dkjr-5", "...": "..."}, {"id": "6b3378db04", "kind": "watch", "state": "done", "text": "The run plays in the emulator window. Close the window when you have seen enough", "project": "rr-dkjr-5", "...": "..."}, "..."]}
```

### POST /api/projects/<id>/runs

The body is a run file or a BizHawk movie (as it is, or as the field `file` of a form), or `{"from": "<project>/<run>"}` to take an earlier run. A movie answers with `run` null and a job of the kind `movie`; its result has `run`, `verdict`, `movie_frames` (frames driven until the finish in the movie) and `note`. `job` is null if the run was kept but the emulator was busy.

```
{"run": "9f2c...", "job": {"id": "6b33...", "kind": "check", "state": "running", ...}, "note": null}
```

### GET /api/projects/<id>/potential

What would be left if every tenth of a lap were as fast as the fastest in any verified run. `text` says it in a sentence; `places` are the ten where the best run loses most. An estimate, no promise.

```
{"runs": 8, "best": {"id": "ac76f09bf3911a16", "time": "52\"43", "frames": 3159, "exact": 3158.51, "laps": ["10\"87", "10\"42", "..."], "lap_frames": [655, 628, "..."], "source": "first run 1", "made": "2026-12-29 01:07:28", "verdict": "verified", "reason": "The game drove it twice, from the countdown and from power-on, and shows 52\"43", "verified": true, "old_verdict": null, "counted": true, "place": "runs"}, "ideal_frames": 2992.24, "ideal_time": "49\"68", "less_frames": 166.27, "less_seconds": 2.76, "places": [{"lap": 1, "tenth": 4, "lost_frames": 14.41, "lost_seconds": 0.239, "fastest_run": "4cc08aec5fecb48c"}, {"lap": 4, "tenth": 8, "lost_frames": 12.53, "lost_seconds": 0.208, "fastest_run": "4cc08aec5fecb48c"}, "..."], "text": "If every tenth of a lap were as fast as the fastest ever seen: 49\"68, 2.76 s (166 frames) less than the best run."}
```

### POST /api/queue/items

Sent: `{"project": "mc1-dkjr-5", "minutes": 30, "share": 0.5}`. `minutes` is required. The answer is that of GET /api/queue, plus `item`.

```
{"on": false, "message": "You stopped the queue.", "items": [{"id": "a5c3a3a3", "project": "mc1-dkjr-5", "name": "Mario Circuit 1, Donkey Kong Jr., 5 laps", "minutes": 30.0, "share": 0.5, "state": "waiting", "used": 0.0, "text": ""}], "item": "a5c3a3a3"}
```

### GET /api/queue

`state`: waiting, running, done, stopped, skipped, failed. `used`: minutes that the search of this entry has run. After a restart of the tool `on` is false.

```
{"on": false, "message": "You stopped the queue.", "items": [{"id": "a5c3a3a3", "project": "mc1-dkjr-5", "name": "Mario Circuit 1, Donkey Kong Jr., 5 laps", "minutes": 30.0, "share": 0.5, "state": "waiting", "used": 0.0, "text": ""}]}
```

### POST /api/queue

Sent: `{"want": "start"}` or `{"want": "stop"}`. The answer is that of GET /api/queue. `start` with nothing waiting is answered with 409 and the code `nothing`.

### POST /api/queue/items/<item>

Sent: `{"want": "skip"}` or `{"want": "remove"}`.

```
{"on": false, "message": "You stopped the queue.", "items": [{"id": "a5c3a3a3", "project": "mc1-dkjr-5", "name": "Mario Circuit 1, Donkey Kong Jr., 5 laps", "minutes": 30.0, "share": 0.5, "state": "skipped", "used": 0.0, "text": "You skipped it"}]}
```

### POST /api/drivers

Sent: `{"map": "mc1", "laps": 5, "minutes": 30, "share": 0.5}`. Makes the projects of the four kinds of drivers and puts them into the queue; it does not start it.

```
{"map": "mc1", "map_name": "Mario Circuit 1", "laps": 5, "judge_can_confirm": true, "rows": [{"kind": "heavy", "driver": "dkjr", "driver_name": "Donkey Kong Jr.", "project": "mc1-dkjr-5", "best": {"id": "ac76f09bf3911a16", "time": "52\"43", "frames": 3159, "exact": 3158.51, "laps": ["10\"87", "10\"42", "..."], "...": "..."}, "behind_frames": 0, "behind_seconds": 0.0, "queue": "waiting", "searched_seconds": 58}, {"kind": "even", "driver": "mario", "driver_name": "Mario", "project": "mc1-mario-5", "best": null, "behind_frames": null, "behind_seconds": null, "queue": "waiting", "searched_seconds": 0}, "..."], "text": "One attempt each does not decide small differences: the search is partly chance, and a second attempt may turn a few frames round.", "id": "mc1/5"}
```

### GET /api/drivers?map=&laps=

`best`: the best verified run of that project, or null.

```
{"map": "mc1", "map_name": "Mario Circuit 1", "laps": 5, "judge_can_confirm": true, "rows": [{"kind": "heavy", "driver": "dkjr", "driver_name": "Donkey Kong Jr.", "project": "mc1-dkjr-5", "best": {"id": "ac76f09bf3911a16", "time": "52\"43", "frames": 3159, "exact": 3158.51, "laps": ["10\"87", "10\"42", "..."], "...": "..."}, "behind_frames": 0, "behind_seconds": 0.0, "queue": "waiting", "searched_seconds": 58}, {"kind": "even", "driver": "mario", "driver_name": "Mario", "project": "mc1-mario-5", "best": null, "behind_frames": null, "behind_seconds": null, "queue": "waiting", "searched_seconds": 0}, "..."], "text": "One attempt each does not decide small differences: the search is partly chance, and a second attempt may turn a few frames round."}
```

### GET /api/projects/<id>/shortcuts

Places where a shortcut might be, and what came of trying them. `looked` is false while no search has looked. `said`: null, "too far", "already driven", "worked", "slower" or "not found" (which does not mean impossible); `won`: frames won in that lap; `with`: the run.

```
{"looked": true, "places": [{"at": [100, 200], "to": [140, 200], "pixels": 40, "saves": 300, "frames": 72.0, "nothing": 8, "possible": true, "said": "worked", "won": 60.0, "with": "0123456789abcdef", "searches": 2, "seconds": 11.0}]}
```

(Made-up values: the shape, not a measurement.)

### An error

Status 400 here. Every error has this shape. Codes, among others: no-start, not-finished, paused, trouble, gpu, sample, choose, not-found, bad-file, bad-movie, no-file, other-race, setup, busy, no-video, packages, disk, choice, share, not-possible, nothing, not-running, no-way, no-map, unknown-project, unknown-run, unknown-job, unknown-item, unknown-address, method, host, origin, token, length, too-large, bad-request, rom, emulator, missing-file, internal.

```
{"error": {"code": "bad-request", "text": "The body is not JSON"}}
```
