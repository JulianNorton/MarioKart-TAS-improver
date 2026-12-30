"""Server-rendered pages. Forms and navigation work without JavaScript."""
from __future__ import annotations

import html
import re
import time
from decimal import Decimal
from math import ceil
from urllib.parse import urlencode

from kartsearch import APP_NAME
from kartsearch.app.jobs import Problem
from kartsearch.app.progress import last_half_hour, sparkline
from kartsearch.core import maps, times

STEPS = (("/setup", "Set up"), ("/choose", "Choose"), ("/first", "First run"), ("/improve", "Improve"), ("/results", "Results"))
KEYS = ("Your own key settings from BizHawk are used, if you have some. If not: Z accelerate, arrow keys left and right steer, W or E hop and drift, A brake, X use an item "
        "(these are BizHawk's usual keys).")
BUILDING = ("The first time, the search builds its programs for your card, and this takes a while: please do not stop it. Measured on the computer where the tool was built "
            "(GeForce RTX 4080 SUPER, card at half, nothing built before): the first run after 41 to 91 s in four starts. "
            "While other programs kept the card busy, the first run once took 188 s. A slower computer takes longer.")
SEARCH = dict(stopped="The search is not running.", starting="Starting the search process.", running="Searching for a faster run.",
              pausing="Waiting for the current work to pause.", paused="Resume when you’re ready to continue.",
              stopping="Waiting for the search to stop.", error="The search stopped because of an error.", died="The search process ended unexpectedly.")
STARTUP_PHASES = dict(launching="Launching search", compiling="Compiling GPU programs", **{"loading-start": "Preparing the race start"})
ACTIVE_SEARCH = ("starting", "running", "pausing", "paused", "stopping")
GPU_JOBS = ("gpu-check", "map-check")
PROJECT_ID = r"[a-z0-9]{1,8}-[a-z]{1,10}-[1-5]"
RUN_ID = r"[0-9a-f]{16}"
JOB_ID = r"[0-9a-f]{1,32}"
CLOCK_MARKS = str.maketrans({"'": "′", '"': "″"})


MORE = (("/queue", "Queue"), ("/drivers", "Compare drivers"))
STATES = dict(stopped="Stopped", starting="Starting", running="Running", pausing="Pausing", paused="Paused", stopping="Stopping",
              error="Error", died="Interrupted", done="Complete", cancelling="Cancelling", cancelled="Cancelled",
              waiting="Waiting", skipped="Skipped", failed="Failed")
# the search's own words for what a page says in plain ones; the JSON keeps the names
WORDS = ((r"Families", "Lines"), (r"families", "lines"), (r"Family", "Line"), (r"family", "line"), (r"stretches", "parts"), (r"stretch", "part"))


def plain(text) -> str:
    text = "" if text is None else str(text)
    for word, said in WORDS:
        text = re.sub(rf"\b{word}\b", said, text)
    return text


def race_time(value: str) -> str:
    return value.translate(CLOCK_MARKS)


def timed(run: dict | None, none: str = "-") -> str:
    """The time of a run as the game shows it, and its frames."""
    return f"{race_time(run['time'])} ({run['frames']:,} frames)" if run and run.get("time") else none


def lap_times(run: dict) -> str:
    frames = run.get("lap_frames") or []
    clocks = map(race_time, run["laps"])
    return ", ".join(f"{clock}\u00a0({frames[i]})" if i < len(frames) else clock for i, clock in enumerate(clocks))


class Html(str):
    """Text that is HTML already."""


def e(value) -> Html:
    """A value as text in a page."""
    return value if isinstance(value, Html) else Html(html.escape("" if value is None else str(value)))


def tag(element: str, *inside, **attributes) -> Html:
    a = "".join(f' {k.rstrip("_").replace("_", "-")}="{html.escape(str(v))}"' for k, v in attributes.items() if v is not None and v is not False)
    return Html(f"<{element}{a}>{''.join(e(i) for i in inside)}</{element}>")


def void(element: str, **attributes) -> Html:
    """A tag without an end: input, img."""
    return Html(tag(element, **attributes)[:-len(element) - 3])


def join(*parts) -> Html:
    return Html("".join(e(p) for p in parts if p is not None))


def p(*inside) -> Html:
    return tag("p", *inside)


def h2(text) -> Html:
    return tag("h2", text)


def a(href: str, text, **attrs) -> Html:
    return tag("a", text, href=href, **attrs)


def button(text, *, href=None, variant=None, type_="submit", **attrs) -> Html:
    classes = f"button {variant}" if variant else "button"
    if href is not None:
        return a(href, text, class_=classes, **attrs)
    return tag("button", text, type=type_, class_=classes, **attrs)


def table(head, rows, *, numeric=()) -> Html:
    def cell(i, text, scope=None):
        return tag("th" if scope else "td", text, scope=scope, class_="numeric" if i in numeric else None)

    headings = tag("thead", tag("tr", *(cell(i, h, "col") for i, h in enumerate(head)))) if head else ""
    body = tag("tbody", *(tag("tr", *(cell(i, c, "row" if not head and i == 0 else None) for i, c in enumerate(row))) for row in rows))
    return tag("div", tag("table", headings, body), class_="table-scroll")


def field(label: str, name: str, value="", type_="text", hint=None, **attrs) -> Html:
    control = void("input", name=name, type=type_, value=value, aria_label=label, aria_description=hint, **attrs)
    return tag("label", label, control, tag("small", hint) if hint else None, class_="field")


def gpu_share(share) -> Html:
    return field("GPU share", "share", share, "number", "0.50 uses half the card. Range 0.05 to 1.", min=0.05, max=1, step="any")


def limits(share, minutes="", *, required=False, label="Time limit (minutes)") -> tuple[Html, Html]:
    return (field(label, "minutes", minutes, "number", None if required else "Leave blank for an open-ended search.",
                  min=0.01 if required else 0, max=100000 if required else 10000000, step="any", required=required), gpu_share(share))


def select(label: str, name: str, options, chosen=None) -> Html:
    control = tag("select", *(tag("option", text, value=v, selected="selected" if v == chosen else None) for v, text in options),
                  name=name, aria_label=label)
    return tag("label", label, control, class_="field")


def form(ctx, action: str, label: str, *inside, back: str = "", upload: bool = False, variant=None, disabled=False, **hidden) -> Html:
    """A form that posts to a JSON address. back: the page to come to afterwards."""
    fields = [void("input", type="hidden", name=k, value=v) for k, v in dict(hidden, token=ctx.token, next=back or ctx.path).items()]
    return tag("form", *fields, *inside, button(label, variant=variant, disabled=disabled),
               method="post", action=action, enctype="multipart/form-data" if upload else None, data_form="true")


def card(title: str, *content, id_=None) -> Html:
    return tag("section", h2(title), *content, class_="card", id=id_)


def alert(*content, destructive=False, **attrs) -> Html:
    return tag("div", *content, class_="alert destructive" if destructive else "alert", **attrs)


def details(title: str, *content) -> Html:
    return tag("details", tag("summary", title), *content, class_="details")


def actions(*content) -> Html:
    return tag("div", *content, class_="actions")


def status(text: str, tone="neutral") -> Html:
    return tag("span", text, class_="badge" if tone == "neutral" else f"badge {tone}")


def state_badge(state: str) -> Html:
    tone = {"running": "live", "starting": "live", "done": "good", "paused": "warning", "pausing": "warning",
            "stopping": "warning", "cancelling": "warning", "error": "bad", "died": "bad", "failed": "bad"}.get(state, "neutral")
    return status(STATES.get(state, state.capitalize()), tone)


def live(name: str, *body) -> Html:
    return tag("div", *body, data_live=name)


def page(title: str, *body, ctx=None, intro="", hero_action=None, refresh: int | None = None, step=None) -> str:
    path = ctx.path if ctx else ""
    project_path = re.match(r"/projects/[^/]+", path)
    project_base = project_path[0] if project_path else ""
    active = step or (path[len(project_base):] if project_base else path)
    nav = []
    for index, (href, label_) in enumerate(STEPS, 1):
        target = project_base + href if project_base and index >= 3 else href
        nav.append(tag("li", a(target, join(tag("span", index, class_="step-number", aria_hidden="true"), label_),
                               aria_current="step" if active == href else None)))
    brand = a("/", join(tag("span", class_="brand-icon", aria_hidden="true"), APP_NAME), class_="brand",
              aria_current="page" if path == "/" else None)
    header = tag("header", tag("div", brand, tag("nav", *(a(href, label_, aria_current="page" if path.startswith(href) else None) for href, label_ in MORE),
                                               aria_label="Search tools", class_="tools-nav"), class_="shell topbar"),
                 tag("nav", tag("ol", *nav, class_="steps"), aria_label="Workflow", class_="shell"))
    title_content = tag("div", tag("h1", title), p(intro) if intro else None, hero_action)
    refresh_control = tag("div", tag("span", "Live updates", role="status", data_live_message="true"),
                          button("Pause updates", type_="button", variant="outline", data_live_toggle="true"),
                          hidden=True, class_="live-tools") if refresh else None
    heading = tag("div", title_content, refresh_control, class_="page-heading hero" if hero_action else "page-heading")
    document = tag("main", heading, *body, id="main", class_="shell main", tabindex="-1", data_refresh=refresh)
    meta = f'<noscript><meta http-equiv="refresh" content="{refresh}"></noscript>' if refresh else ""
    return (f'<!doctype html>\n<html lang="en">\n<head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">'
            f'{meta}<title>{e(title)} · {e(APP_NAME)}</title><link rel="stylesheet" href="/static/kartsearch.css">'
            '<script src="/static/kartsearch.js" defer></script></head>\n<body>'
            f'{a("#main", "Skip to content", class_="skip")}{header}{document}</body>\n</html>\n')


def error(text: str, detail=None) -> str:
    detail = detail or {}
    project_id, job_id = detail.get("active_project") or "", detail.get("active_job") or ""
    target = detail.get("href") or ""
    recovery = None
    if detail.get("recovery") == "view-search":
        if re.fullmatch(rf"/projects/{PROJECT_ID}/improve", target):
            recovery = a(target, "View active search")
        elif re.fullmatch(PROJECT_ID, project_id):
            recovery = a(f"/projects/{project_id}/improve", "View active search")
    elif detail.get("recovery") == "view-job":
        if re.fullmatch(rf"/jobs/{JOB_ID}", target):
            recovery = a(target, "View active job")
        elif re.fullmatch(JOB_ID, job_id):
            recovery = a(f"/jobs/{job_id}", "View active job")
    return page("That did not work", alert(p(text), recovery, destructive=True, data_response_message="true"),
                p("Use your browser’s Back button to try again, or return to the ", a("/", "start page"), "."))


def note(text: str, back: str) -> str:
    return page("Note", alert(p(text), data_response_message="true"), p(a(back, "Continue")))


class Context:
    def __init__(self, tool, path, query, token):
        self.tool, self.path, self.query, self.token = tool, path, query, token


def label(run: dict) -> str:
    """A run in few words."""
    return f"{timed(run, 'no time yet')}, run {run['id'][:8]}"


def state_words(run: dict) -> str:
    if not run.get("counted", True) and run.get("verdict") != "refused":
        return "does not count: it was made from a run that the game refused. Judge it: it counts if the game verifies it itself"
    if run.get("old_verdict"):
        return f"not judged: it was {run['old_verdict']} by an older version of the judge or with other files. Judge it again"
    return dict(verified="verified by the game", refused="refused by the game",
                trouble="check could not finish").get(run["verdict"], "not judged")


def verdict_badge(run: dict) -> Html:
    label_, tone = {
        "verified": ("Verified", "good"), "refused": ("Refused", "bad"), "trouble": ("Check interrupted", "warning"),
    }.get(run["verdict"], ("Not judged", "neutral"))
    detail = None
    if run.get("old_verdict"):
        label_, tone = "Check again", "warning"
        detail = state_words(run)
    elif not run.get("counted", True) and run["verdict"] != "refused":
        label_, tone = "Excluded", "warning"
        detail = state_words(run)
    attempt = run.get("last_attempt") or {}
    return join(status(label_, tone), tag("small", detail, class_="stacked") if detail else None,
                tag("small", "Latest check interrupted", class_="stacked")
                if attempt.get("outcome") == "trouble" and label_ != "Check interrupted" else None)


def job_link(ctx, job=None) -> Html | None:
    job = job or ctx.tool.jobs.running()
    if not job:
        return None
    title = {"gpu-check": "GPU test in progress", "map-check": "Map check in progress"}.get(job.kind, "Emulator busy")
    cancelling = job.facts().get("cancelling")
    return alert(state_badge("cancelling") if cancelling else status(title, "warning"), p(job.text),
                 a(f"/jobs/{job.id}?back={ctx.path}", "View current job"))


def last_job_link(ctx, kind: str) -> Html | None:
    latest = next((job for job in ctx.tool.all_jobs()["items"] if job["kind"] == kind), None)
    if not latest or latest["state"] == "running":
        return None
    return p(a(f"/jobs/{latest['id']}?back={ctx.path}", "View latest test" if kind == "gpu-check" else "View latest map check"))


# ---- pages
def start(ctx) -> str:
    setup = ctx.tool.setup()
    projects = ctx.tool.projects(1000)["items"]
    checked = setup["sample"].get("verdict") == "verified"
    active = next((q for q in projects if q["search"]["state"] in ACTIVE_SEARCH), None)
    if active:
        next_url, next_label = f"/projects/{active['id']}/improve", "Open active search"
    elif not setup["can_judge"] or not checked:
        next_url, next_label = "/setup", "Review setup" if setup["can_judge"] else "Set up on this PC"
    else:
        next_url, next_label = "/choose", "Create a project"
    return page("Time trial workshop",
                job_link(ctx), card("Your projects", project_table(projects) if projects else
                                    p("Projects keep your runs and results together for one map, driver and lap count.")),
                ctx=ctx, intro="Find faster Super Mario Kart time trials on your PC. Search with your Nvidia GPU and verify runs in BizHawk.",
                hero_action=actions(button(next_label, href=next_url),
                                    button("Create a project", href="/choose", variant="outline") if next_url != "/choose" else None))


def project_table(projects) -> Html:
    return table(["Project", "Laps", "Best run", "Best verified", "Runs", "Search"],
                 [[a(f"/projects/{q['id']}", join(tag("strong", q["map_name"]), tag("small", q["driver_name"], class_="stacked"))),
                   q["laps"], timed(q["best"]), timed(q["best_verified"]), q["runs"],
                   a(f"/projects/{q['id']}/improve", state_badge(q["search"]["state"]))] for q in projects])


def setup(ctx) -> str:
    s = ctx.tool.setup()
    gpu_info = s["card"]
    rows = [["US game ROM", s["rom"]["ok"], "File recognized" if s["rom"]["ok"] else s["rom"]["text"]],
            ["BizHawk 2.11.1", s["emulator"]["ok"], "Folder recognized" if s["emulator"]["ok"] else " · ".join(s["emulator"]["problems"])],
            ["Nvidia graphics card", gpu_info.get("ok"), f"{gpu_info.get('name', 'Nvidia')} · {gpu_info.get('memory', 0) / 2 ** 30:.0f} GB"
             if gpu_info.get("ok") else gpu_info.get("error", "No usable card found")],
            ["Python packages", all(s["packages"].values()), "Installed" if all(s["packages"].values()) else "Run start.cmd to install the required packages."]]
    sample, running = s["sample"], ctx.tool.jobs.running()
    verified = sample.get("verdict") == "verified"
    checklist = tag("ul", *(tag("li", tag("strong", name), status("Ready" if ok else "Needs attention", "good" if ok else "warning"),
                                 tag("small", message)) for name, ok, message in rows), class_="checklist")
    paths = card("Game and emulator",
                  p("Use your own unzipped US ROM and the Windows ZIP of ", a("https://github.com/TASEmulators/BizHawk/releases/tag/2.11.1", "BizHawk 2.11.1"), "."),
                  actions(form(ctx, "/api/setup/choose", "Choose the ROM file…", what="rom", variant="outline"),
                          form(ctx, "/api/setup/choose", "Choose EmuHawk.exe…", what="emulator", variant="outline")),
                  p("The chooser opens in Windows. You can also paste paths below."),
                  form(ctx, "/api/setup", "Save settings",
                       field("ROM path", "rom", s["rom"]["path"], hint=".sfc or .smc"),
                       field("BizHawk folder path", "emulator", s["emulator"]["path"], hint="The folder containing EmuHawk.exe"),
                       gpu_share(s["share"])))
    check = card("Sample check",
                  status("Verified" if verified else (sample.get("verdict") or "Not checked").capitalize(), "good" if verified else "neutral"),
                  p(f"BizHawk replays {sample['map']} with {sample['driver']} twice. Its window opens minimized.") if sample.get("map") else None,
                  p(tag("strong", race_time(sample["time"]), class_="race-clock")) if sample.get("time") else None,
                  p(sample.get("error") or sample["reason"]) if sample.get("error") or (not verified and sample.get("reason")) else None,
                  p("Choose the ROM and BizHawk before running the sample.") if not s["can_judge"] else None,
                  actions(button("Choose a map and driver", href="/choose") if verified else None,
                          form(ctx, "/api/setup/sample", "Recheck sample" if verified else "Run the sample check",
                               variant="outline" if verified else None, disabled=not s["can_judge"] or running is not None)))
    gpu = card("GPU test", p("Compile and run a small CUDA program to check that the GPU can execute it."),
                form(ctx, "/api/setup/gpu-check", "Test GPU", variant="outline", disabled=running is not None),
                last_job_link(ctx, "gpu-check"))
    return page("Set up", job_link(ctx), tag("div", paths, tag("div", card("System checks", checklist), gpu, check, class_="stack"), class_="split"),
                details("Local data folder", p(tag("code", s["data"]))), ctx=ctx, intro="Connect your game and emulator, then verify the sample race.")


def choose(ctx) -> str:
    c = ctx.tool.choices()
    ready = [m for m in c["maps"] if m["ready"]]
    later = [m for m in c["maps"] if not m["ready"] and "not known" not in m["state"]]
    def about(m):
        return ([] if m["ready"] else [m["state"]]) + ([] if m["judge"] else ["races cannot be confirmed there yet"]) + ([] if m["search"] else ["search not possible yet"])
    options = [(m["key"], m["name"] + (f" ({', '.join(about(m))})" if about(m) else "")) for m in ready + later]
    confirmed = " and ".join(m["name"] for m in c["maps"] if m["judge"]) or "no map"
    projects = ctx.tool.projects(1000)["items"]
    setup_ready = ctx.tool.setup()["ready"]
    map_check_form = form(ctx, "/api/maps/check", "Run map check",
                          select("Map", "map", [(m["key"], m["name"]) for m in c["maps"]], "mc1"),
                          select("Driver", "driver", [(d["key"], d["name"]) for d in c["drivers"]], "dkjr"),
                          field("Drives", "drives", 12, "number", "1 to 200. More drives take longer.", min=1, max=200, step=1, required=True),
                          details("Random seed", field("Seed", "seed", 1, "number", "Reuse the seed to repeat the same drive selection.", min=0, step=1)),
                          disabled=not setup_ready or ctx.tool.jobs.running() is not None, variant="outline")
    return page("Choose a race",
                tag("div", card("Project settings",
                                 form(ctx, "/api/projects", "Open project", select("Map", "map", options),
                                      select("Driver", "driver", [(d["key"], f"{d['name']} ({d['kind']})" + ("" if d["search"] else f", {d['search_state']}")) for d in c["drivers"]]),
                                      select("Laps", "laps", [(str(n), str(n)) for n in c["laps"]], "5"), back="/projects/{id}/first"),
                                 p("Matching projects reopen with their runs intact.")),
                    card("Map and driver support",
                          p(f"The judge can confirm races on {confirmed}."),
                          p("Choose five laps for a full time trial. Shorter projects record the opening laps."),
                          p("Drivers of the same class handle the same way."),
                          *(p(d["search_refusal"], ". Its runs can still be driven, watched and compared.") for d in c["drivers"] if not d["search"]),
                          *(p(m["search_refusal"], ". Runs there can still be driven, watched and compared.") for m in c["maps"] if m["open"] and not m["search"])),
                    class_="split"),
                details("All maps and availability", map_table(c["maps"])),
                details("Check a map against BizHawk",
                        p("Run the same drives in BizHawk and on the GPU to find where they disagree."),
                        job_link(ctx), p(a("/setup", "Complete setup to run a map check.")) if not setup_ready else None,
                        map_check_form, last_job_link(ctx, "map-check")),
                card("Your projects", project_table(projects)) if projects else None, ctx=ctx)


def map_check(found: dict | None) -> str:
    """What tools/check_map.py found on this computer."""
    if not found:
        return "-"
    if found["equal"] is True:
        return f"our rules and the game drove the same in {found['frames']} frames ({found['driver']}, {found['made']}); this speaks only about those drives"
    if found["equal"] is False:
        first = found.get("first") or {}
        return f"our rules part from the game: {first.get('value', '?')} in frame {first.get('frame', '?')}"
    return f"nothing was compared: {found.get('why') or 'no reason given'}"


def map_table(maps_: list) -> Html:
    checked = any(m["check"] for m in maps_)
    return table(["Map", "Cup", "How well the tool knows it"] + (["Compared with the game"] if checked else []),
                 [[m["name"], m["cup"], m["state"] + ("; the judge cannot confirm races there yet" if m["open"] and not m["judge"] else "")]
                  + ([map_check(m["check"])] if checked else []) for m in maps_])


def which(ctx, step: str, title: str) -> str:
    projects = ctx.tool.projects(1000)["items"]
    if not projects:
        return page(title, card("Create a project first", p("Choose the race you want to work on."),
                                button("Choose a map and driver", href="/choose")), ctx=ctx)
    return page(title, card("Select a project",
                tag("ul", *(tag("li", a(f"/projects/{q['id']}/{step}", join(tag("strong", q["map_name"]),
                       tag("small", f"{q['driver_name']} · {q['laps']} {'lap' if q['laps'] == 1 else 'laps'}")), class_="project-choice"),
                       state_badge(q["search"]["state"])) for q in projects), class_="project-list")), ctx=ctx)


def _whole(value) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def duration(seconds: float) -> str:
    minutes, seconds = divmod(ceil(max(seconds, 0)), 60)
    hours, minutes = divmod(minutes, 60)
    if hours:
        return f"{hours} h {minutes:02d} min"
    return f"{minutes} min {seconds:02d} s" if minutes else f"{seconds} s"


def counters(items, class_="counters") -> Html:
    def one(row):
        label_, value, *more = row
        return tag("div", tag("dt", label_), tag("dd", value, tag("small", more[0]) if more and more[0] else None))

    return tag("dl", *(one(row) for row in items), class_=class_)


def gain_text(gain: float) -> tuple[str, str]:
    frames = f"{abs(gain):.3f}".rstrip("0").rstrip(".")
    seconds = Decimal(frames) * Decimal(str(times.SECONDS))
    direction = "faster" if gain > 0 else "slower"
    unit = "frame" if abs(gain) == 1 else "frames"
    return f"{seconds:.3f} s {direction}", f"{frames} {unit}"


def session_improvement(id_: str, improvement: dict | None) -> Html | None:
    if improvement is None:
        return None
    baseline = improvement["baseline"]
    base = f"/projects/{id_}/runs"

    def run_time(run, empty):
        if not run:
            return empty
        clock = run.get("time") or times.total(ceil(run["exact"]))
        return a(f"{base}/{run['id']}", race_time(clock), class_="race-clock")

    def record(title, start, latest, gain):
        if not start and not latest:
            difference = status("Waiting for a time")
        elif not start:
            difference = status("No starting time")
        elif gain is None:
            difference = status("Waiting for a time")
        elif gain == 0:
            difference = status("Time unchanged")
        else:
            change, frames = gain_text(gain)
            difference = status(f"{change} ({frames})", "good" if gain > 0 else "warning")
        return tag("div", tag("h4", title), difference,
                   counters([("At start", run_time(start, "—")), ("Latest", run_time(latest, "—"))], "counters session-times"),
                   class_="card session-record")

    return tag("div", tag("h3", "Improvement this search"),
               p(f"Baseline recorded at {baseline['at']}.") if baseline.get("at") else None,
               tag("div", record("Best run", baseline.get("best"), improvement.get("latest_best"), improvement.get("gain_frames")),
                   record("Best verified run", baseline.get("best_verified"), improvement.get("latest_best_verified"),
                          improvement.get("gain_verified_frames")), class_="session-records"),
               class_="search-step")


def search_status(s: dict, share: float, improvement: Html | None) -> Html:
    state = s["state"]
    startup = s.get("startup") or {}
    phase = STARTUP_PHASES.get(startup.get("phase"))
    job = s.get("job") or {}
    active = state in ACTIVE_SEARCH
    clock = s.get("remaining_seconds")
    if clock is not None:
        budget = duration(clock)
    elif state == "starting" and s.get("minutes"):
        budget = "Calculating…"
    else:
        budget = "No limit" if not s.get("minutes") else "—"
    stats = []
    if active:
        if state != "stopping":
            stats.append(("Time remaining at pause" if state == "paused" else "Time remaining", budget))
        stats.append(("GPU share", f"{share:.0%}"))
    if "tries" in s:
        total = _whole(s.get("tries"))
        done = max(0, total - _whole(s.get("session_tries"))) if "session_tries" in s else None
        note = None if done is None else f"{done:,} {'drive' if done == 1 else 'drives'} this session"
        stats.append(("Total drives tried", f"{total:,}", note))
    if "jobs" in s:
        stats.append(("Steps finished", s["jobs"]))
    if "spent" in s:
        stats.append(("GPU time", duration(s["spent"])))
    headline = phase or STATES.get(state, state.capitalize())
    description = plain(startup.get("text") or SEARCH.get(state, headline))
    if startup.get("phase") == "compiling":
        description = "The first compilation can take a few minutes."
    elif state in ("stopped", "error") and s.get("why"):
        description = plain(s["why"])
    began = startup.get("since") or s.get("began")
    since_text = p(f"{'Phase started' if startup else 'Search started'} at {time.strftime('%H:%M on %d %B', time.localtime(began))}.") if active and began else None
    part = job.get("part")
    current_step = tag("div", tag("h3", "Current step"), p(plain(job.get("why") or job.get("what"))),
                       tag("label", f"Step progress · {part:.0%}", tag("progress", value=part, max=1), class_="progress-label")
                       if isinstance(part, (int, float)) and 0 <= part <= 1 else None,
                       class_="search-step") if job and state in ("running", "pausing", "paused") else None
    return card("Search status",
                 live("search-status", tag("div", tag("div", tag("div", state_badge(state), tag("strong", phase) if phase else None,
                                                                class_="actions", data_search_state=headline),
                                                      p(description), since_text, class_="search-state"),
                                           counters(stats, "counters search-counters") if stats else None, class_="search-overview"),
                      current_step,
                      p(f"GPU restarts: {s['restarts']}.") if s.get("restarts") else None,
                      alert(p(plain(s["error"])), destructive=True) if s.get("error") else None,
                      details("Search program output", tag("pre", s["output"][-3000:])) if s.get("output") and state in ("died", "error") else None),
                 live("session-improvement", improvement))


def head(ctx, q: dict, *, featured=False, progress=None) -> Html:
    best, sure = q["best"], q["best_verified"]
    base = f"/projects/{q['id']}"
    off = q["search"].get("uncounted")
    def metric(title, race, extra, *, lead=False, improvement=None):
        clock = race.get("time") if race else None
        value = a(f"{base}/runs/{race['id']}", race_time(clock), class_="metric-value race-clock") if clock else tag("span", "—", class_="metric-value")
        return tag("div", tag("dt", title), tag("dd", value, improvement, tag("small", extra)), class_="metric lead" if lead else "metric")

    verified_info = f"{sure['frames']:,} frames" if sure else "Awaiting verification"
    best_info = state_words(best) if best else "Awaiting first run"
    if featured:
        lead = sure or best
        improvement = q["search"].get("improvement") or {}
        latest = improvement.get("latest_best_verified" if sure else "latest_best")
        gain = improvement.get("gain_verified_frames" if sure else "gain_frames")
        change = None
        if lead and latest and gain and (latest["id"], latest["exact"]) == (lead["id"], lead["exact"]):
            text, _ = gain_text(gain)
            change = tag("strong", f"{text} this search", class_="metric-gain good" if gain > 0 else "metric-gain")
        if sure or not best:
            records = [metric("Best verified time", sure, verified_info, lead=True, improvement=change)]
            if sure and best and best["id"] != sure["id"]:
                records.append(metric("Best run", best, best_info))
        else:
            records = [metric("Best run", best, best_info, lead=True, improvement=change),
                       metric("Best verified time", None, verified_info)]
    else:
        records = [metric("Best run", best, best_info), metric("Best verified", sure, verified_info)]

    return join(
        tag("section", tag("div", a(base, q["map_name"], class_="project-name", aria_current="page" if ctx.path == base else None),
                           p(f"{q['driver_name']} · {q['laps']} {'lap' if q['laps'] == 1 else 'laps'}"), class_="project-identity"),
            live("records", tag("dl", *records, class_="records")),
            live("progress", progress) if progress is not None else None,
            class_="project-banner featured" if featured else "project-banner", aria_label="Project summary"),
        alert(p(q["search_refusal"])) if q["search_refusal"] else None,
        alert(p("The judge cannot confirm races on this map yet.")) if not q["judge_can_confirm"] else None,
        live("uncounted", alert(p("Fastest line excluded from results. ", a(f"{base}/runs/{off['id']}", timed(off)), ". ",
                                  off.get("reason") or "No reason reported.")) if off else None))


def project(ctx, id_: str) -> str:
    q = ctx.tool.project(id_)
    base, state = f"/projects/{id_}", q["search"]["state"]
    if state not in ("stopped", "error", "died"):
        next_url, next_label = f"{base}/improve", "View search"
    elif not q["best"]:
        next_url, next_label = f"{base}/first", "Get a first run"
    elif q["search_refusal"]:
        next_url, next_label = f"{base}/results", "View results"
    else:
        next_url, next_label = f"{base}/improve", "Improve this run"
    return page("Project overview", head(ctx, q), actions(button(next_label, href=next_url),
                button("View results", href=f"{base}/results", variant="outline") if q["runs"] and next_label != "View results" else None),
                job_link(ctx), card("Project details", table(None, [["Map status", q["map_state"].capitalize()],
                    ["Driver class", q["driver_kind"].capitalize()], ["Created", q["made"]], ["Saved runs", q["runs"]], ["Search", state_badge(state)]])),
                ctx=ctx)


def first(ctx, id_: str) -> str:
    q, running = ctx.tool.project(id_), ctx.tool.jobs.running()
    instant = q["driver"] == "instant"
    searching = q["search"]["state"] in ACTIVE_SEARCH
    resume = q["search"].get("can_resume")
    earlier, setup_info = ctx.tool.earlier(id_), ctx.tool.setup()
    busy = running is not None or not setup_info["can_judge"]
    gpu_busy = running is not None and running.kind in GPU_JOBS
    url, base = f"/api/projects/{id_}", f"/projects/{id_}"
    take = [[a(f"/projects/{r['project']}/runs/{r['run']}", r["project"]), r["driver"], r["laps"], race_time(r["time"]) if r["time"] else "—",
             form(ctx, f"{url}/runs", "Use run", back=f"{base}/results", variant="outline", disabled=busy,
                  **{"from": f"{r['project']}/{r['run']}"})] for r in earlier]
    search = card("Find a run automatically",
                   p("The search finds a race and keeps improving it within your limits."),
                   button("View search" if searching else "Review saved search", href=f"{base}/improve") if searching or resume else
                   form(ctx, f"{url}/search", "Start the search", *limits(q["search"]["share"]), want="run", back=f"{base}/improve",
                        disabled=not setup_info["ready"] or gpu_busy),
                   p(a("/setup", "Complete setup to enable search.")) if not setup_info["ready"] and not searching else None,
                   details("What happens on the first start?", p(BUILDING))) if not q["search_refusal"] else None
    upload = card("Upload a run",
                    p("Choose an exported run (.json) for this glitch route." if q["driver"] in maps.KARTS else "Choose an exported run (.json) or a BizHawk movie (.bk2) for this race."),
                    form(ctx, f"{url}/runs", "Upload and replay" if q["driver"] in maps.KARTS else "Upload and judge", field("Run file", "file", None, "file", accept=".json" if q["driver"] in maps.KARTS else ".json,.bk2", required=True),
                        upload=True, back=f"{base}/results", disabled=busy, variant="outline"),
                    details("BizHawk movie requirements",
                            p("Use Snes9x and start recording at power-on. Go through the menus to this map and driver, then finish the race without pausing.")) if q["driver"] not in maps.KARTS else None)
    drive = card("Drive it yourself",
                  p("Focus the BizHawk window, then press ", tag("kbd", "Space"), " or your gamepad’s ", tag("kbd", "Start"),
                     " to begin. Finish the race without pausing. The window closes after the finish and the game replays your run." if q["driver"] in maps.KARTS else
                     " to begin. Finish the race without pausing. The window closes after the finish and the judge checks your run."),
                   p("For the instant finish: tap W once as the countdown starts, then hold Z to accelerate through the finish line. W is L and Z is B with the default keys. Use your mapped L and B buttons if you changed them.") if instant else None,
                  form(ctx, f"{url}/drive", "Drive now", back=f"{base}/results", disabled=busy, variant="outline"),
                  details("Driving controls", p(KEYS)))
    return page("First run", head(ctx, q), job_link(ctx, running),
                alert(p(a("/setup", "Connect the ROM and BizHawk"), " to upload, reuse or drive a run.")) if not setup_info["can_judge"] else None,
                alert(p("The search can use a run you add here on its next job.")) if searching else None,
                search, tag("div", upload, drive, class_="columns"),
                card("Use an earlier run", table(["Project", "Driver", "Laps", "Time", "Action"], take) if earlier else
                      p("Runs from another project on this map appear here when the driver is in the same class.")),
                ctx=ctx, intro="Find a starting race, bring one in, or drive it in BizHawk.")


def _hundredths(text: str) -> int:
    m = re.fullmatch(r"(?:(\d+)')?(\d+)\"(\d\d)", text)
    return int(m[1] or 0) * 6000 + int(m[2]) * 100 + int(m[3])


def _lap_frames(ctx, id_: str, run_id) -> list[int]:
    try:
        return ctx.tool.run(id_, str(run_id))["lap_frames"]
    except (Problem, KeyError):
        return []


def lap_changes(ctx, id_: str, initial: dict | None, latest: dict | None, *, session: bool) -> Html:
    if not initial or not latest or not initial.get("laps") or not latest.get("laps"):
        return p("Lap gains need a starting run and a later timed run." if session else "Lap gains appear when the search records a best run.")
    frames = [] if session else [_lap_frames(ctx, id_, run.get("id")) for run in (initial, latest)]
    headings = ["At start", "Latest"] if session else ["Earlier best (frames)", "Later best (frames)"]
    rows = []
    for i, (before, now) in enumerate(zip(initial["laps"], latest["laps"])):
        saved = (_hundredths(before) - _hundredths(now)) / 100
        before, now = race_time(before), race_time(now)
        change = f"{abs(saved):.2f} s {'faster' if saved > 0 else 'slower'}" if saved else "Unchanged"
        if frames and all(len(f) > i for f in frames):
            change = join(change, f" ({frames[0][i] - frames[1][i]:+d} frames saved)")
            before, now = f"{before} ({frames[0][i]})", f"{now} ({frames[1][i]})"
        rows.append([i + 1, before, now, change])
    a_id, b_id = initial["id"], latest["id"]
    compare_link = p(a(f"/projects/{id_}/compare?a={a_id}&b={b_id}", "Compare runs")) if a_id != b_id else None
    return join(table(["Lap", *headings, "Change"], rows, numeric=(0, 1, 2, 3)), compare_link)


def came_of(id_: str, place: dict) -> Html | str:
    """What came of trying one place. "not found" is never "impossible": it says only that these searches did not find a way."""
    said = place.get("said")
    if said == "worked":
        won = f"worked: {times.gap(place['won'])} won in that lap" if place.get("won") else "worked"
        return join(won, " (", a(f"/projects/{id_}/runs/{place['with']}", "the run"), ")") if re.fullmatch(r"[0-9a-f]{16}", str(place.get("with") or "")) else won
    words = {"too far": "farther than a hop reaches", "already driven": "the runs already go that way", "slower": "a way was found, but it is slower",
             "not found": "no way found by these searches; that does not mean that there is none"}
    if said:
        return words.get(said, str(said))
    return "not tried yet" if place.get("possible") else "farther than a hop reaches"


def shortcut_part(ctx, id_: str) -> Html | None:
    got = ctx.tool.shortcuts(id_)
    if not got["looked"]:
        return None
    if not got["places"]:
        return join(h2("Places where a shortcut might be"), p("The search has looked and lists none on this map."))
    spot = lambda xy: f"{xy[0]}, {xy[1]}" if xy else "-"
    rows = [[spot(x["at"]), spot(x["to"]), x["saves"], times.gap(x["frames"]) if x["frames"] else "-", came_of(id_, x),
             f"{x['searches']} pairs, {x['seconds']:g} s of the card" if x["searches"] else "-"] for x in got["places"]]
    return join(h2("Places where a shortcut might be"),
                p("Places that are near each other on the map and far apart along the lap (positions in pixels of the map picture). The saving is a rough figure for that road at "
                  "full speed. A run that uses one is judged by the game like every other."),
                table(["From", "To", "Road saved, pixels", "About", "What came of it", "Searched"], rows))


def improve(ctx, id_: str) -> str:
    q = ctx.tool.project(id_)
    s, state = q["search"], q["search"]["state"]
    updating = state in ("starting", "running", "pausing", "stopping")
    action, back = f"/api/projects/{id_}/search", f"/projects/{id_}/improve"
    setup_info = ctx.tool.setup()
    running = ctx.tool.jobs.running()
    gpu_busy = running is not None and running.kind in GPU_JOBS
    share = s["share"]
    can_begin = state in ("stopped", "paused", "error", "died") and not q["search_refusal"]
    paused = state == "paused"
    resume = paused or s.get("can_resume")
    resume_way = s.get("way") if resume else None
    primary = {"learn": ("Resume learned search", "learn"), "adaptive": ("Resume adaptive search", "adaptive")}
    start_button, start_want = primary.get(resume_way, ("Resume search" if resume else "Start the search", "run"))
    disabled = not setup_info["ready"] or gpu_busy
    can_stop = state in ("starting", "running", "pausing", "paused")
    summaries = {
        "run": ("Algo 1 · Standard", "Use when the route is uncertain. Explores new racing lines and shortcuts while polishing saved runs."),
        "learn": ("Algo 2 · Learned", "Use after the finder produces a solid first run. Learns from variations of the seed and polishes the whole race."),
        "adaptive": ("Algo 3 · Adaptive windows", "Use as a finishing pass after whole-race polishing. Revisits promising sections and replays the strongest candidates to the finish."),
    }

    def search_option(label: str, want: str) -> Html:
        title, summary = summaries[want]
        seed_note = (p('This project uses the bundled 49"66 run for training when available.')
                     if want == "learn" and (q["map"], q["driver"], q["laps"]) == ("mc1", "dkjr", 5) else None)
        return form(ctx, action, label, p(tag("strong", f"{title}. "), summary), seed_note, *limits(share, s.get("minutes") or ""),
                    want=want, back=back, disabled=disabled)

    controls = live("search-controls", card("Search controls",
                    p("Saved search progress is available.") if s.get("can_resume") else None,
                    job_link(ctx, running) if can_begin and gpu_busy else None,
                    search_option(start_button, start_want) if can_begin else None,
                    search_option("Start standard search", "run") if can_begin and not paused and start_want != "run" else None,
                    search_option("Test learned search", "learn") if can_begin and not paused and start_want != "learn" else None,
                    search_option("Start adaptive window search", "adaptive") if can_begin and not paused and start_want != "adaptive" else None,
                    p(a("/setup", "Complete setup to enable search.")) if can_begin and not setup_info["ready"] else None,
                    actions(form(ctx, action, "Pause search", want="pause", back=back, variant="outline") if state in ("starting", "running") else None,
                            form(ctx, action, "Stop search", want="stop", back=back, variant="destructive")) if can_stop else None)
                    if can_begin or can_stop else None)
    improvement = s.get("improvement")
    entries = ctx.tool.log(id_, 30 if improvement is not None else 1000)["items"]
    if improvement is not None:
        laps = lap_changes(ctx, id_, improvement["baseline"].get("best"), improvement.get("latest_best"), session=True)
    else:
        bests = [x for x in entries if x.get("what") == "best" and x.get("laps")]
        laps = lap_changes(ctx, id_, bests[0] if bests else None, bests[-1] if bests else None, session=False)
    if ctx.tool.has_map(id_):
        picture = f"/api/projects/{id_}/picture.png"
        thwomps = ctx.tool.lines(id_)["thwomps"]
        touched = [f"lap {n}" for n in sorted({n for t in thwomps for n in t["laps"]})]
        keys = [("line-best", "Best run (white)"), ("line-tries", "Trials (yellow)"), ("line-first", "First-run search (red cross)")]
        if thwomps:
            keys += [("thwomp", "Thwomp beside the best run (grey)"),
                     ("thwomp-hit", "Thwomp in its way when it is down (pink)" + (f": {', '.join(touched)}" if touched else ": none"))]
        map_view = join(tag("ul", *(tag("li", tag("span", class_=color, aria_hidden="true"), caption) for color, caption in keys),
                            class_="legend"),
                        tag("div", void("img", src=picture, width=1024, height=1024, alt=f"{q['map_name']} with racing lines", data_live_image="true"),
                            class_="map-picture"),
                        p(a(picture, "Open full-size map (new tab)", target="_blank", rel="noopener")))
    else:
        map_view = tag("div", p("The map appears once the search or judge has course data."), class_="map-placeholder")
    lines = None
    if s.get("families"):
        lines = card("Racing lines in progress", table(["Line", "Steps climbed", "Best time"],
                      [[f["id"], f["step"], join(f"{race_time(times.total(ceil(f['exact'])))} ({ceil(f['exact']):,} frames)",
                       " (not counted)" if f.get("refused") else None)] for f in s["families"]], numeric=(0, 1, 2)))
    log = table(["When", "Event", "Details"], [[x.get("at"), plain(x.get("what")), plain(x.get("text"))] for x in entries[::-1][:30]]) if entries else p("Search events will appear here.")
    now = time.time()
    graph = Html(sparkline(last_half_hour(ctx.tool.best_marks(id_), now, (q["best"] or {}).get("exact")), now=now))
    return page("Improve", head(ctx, q, featured=True, progress=graph), search_status(s, share, session_improvement(id_, improvement)),
                tag("div", tag("div", controls, card("Time won per lap", live("lap-times", laps)), class_="stack"),
                    card("Track map", live("map", map_view)), class_="split search-grid"),
                live("lines", lines), live("shortcuts", shortcut_part(ctx, id_)),
                details("Search activity · newest first", live("log", log)),
                ctx=ctx, refresh=3 if updating else None)


def results(ctx, id_: str) -> str:
    q = ctx.tool.project(id_)
    after = ctx.query.get("after", "")
    got, running = ctx.tool.runs(id_, 30, after if re.fullmatch(r"[0-9a-f]{16}", after) else ""), ctx.tool.jobs.running()
    can_judge = ctx.tool.setup()["can_judge"]
    emulator_unavailable = running is not None or not can_judge
    base, back = f"/api/projects/{id_}/runs", f"/projects/{id_}/results"
    rows = []
    for r in got["items"]:
        url = f"{base}/{r['id']}"
        run_time = tag("strong", race_time(r["time"]), class_="result-clock race-clock") if r["time"] else "Time pending"
        run_info = f"{r['frames']:,} frames · {r['id'][:8]}" if r["time"] else r["id"][:8]
        rows.append([a(f"/projects/{id_}/runs/{r['id']}", join(run_time, tag("small", run_info, class_="stacked"))),
                     lap_times(r) or "—", plain(r["source"]), verdict_badge(r),
                     actions(form(ctx, url + "/check", "Judge", back=back, variant="outline", disabled=emulator_unavailable),
                             form(ctx, url + "/watch", "Watch", back=back, variant="outline", disabled=emulator_unavailable)),
                     actions(a(url + "/file", "Inputs"), a(url + "/movie", "Movie"),
                             a(f"/projects/{id_}/runs/{r['id']}?play={saved}#video-{saved}", "Play in browser") if (saved := ctx.tool.video_kind(id_, r["id"])) else None,
                             a(f"/projects/{id_}/runs/{r['id']}#video", "Video"))])
    waiting = ctx.tool.unjudged(id_)
    return page("Results", head(ctx, q, featured=True), job_link(ctx),
                alert(p(a("/setup", "Connect the ROM and BizHawk"), " to watch or judge a run.")) if rows and not can_judge else None,
                card("Saved runs", p(f"{got['total']} {'run' if got['total'] == 1 else 'runs'} · fastest first") if rows else
                      p("Find, upload or drive a race and it will appear here."),
                      actions(form(ctx, f"/api/projects/{id_}/check", f"Judge all that are not judged ({waiting})", back=back,
                                   variant="outline", disabled=emulator_unavailable) if waiting else None,
                              button("Compare runs", href=f"/projects/{id_}/compare/pick", variant="outline") if rows else None,
                              button("Explore time left", href=f"/projects/{id_}/left", variant="outline") if rows else
                              button("Get a first run", href=f"/projects/{id_}/first")),
                      table(["Run", "Lap times (frames)", "Source", "Verdict", "Emulator", "Export"], rows, numeric=(0, 1)) if rows else None,
                      actions(button("First page", href=back, variant="outline") if after else None,
                              button("More runs", href=f"{back}?after={got['next']}", variant="outline") if got["next"] else None)),
                details("How to play an exported movie", p("In BizHawk 2.11.1, open the ROM, then choose File → Movie → Play Movie.")) if rows else None,
                ctx=ctx)


def run(ctx, id_: str, run_id: str) -> str:
    r = ctx.tool.run(id_, run_id)
    q = ctx.tool.project(id_)
    url, back = f"/api/projects/{id_}/runs/{run_id}", f"/projects/{id_}/runs/{run_id}"
    v = r["check"] or {}
    facts = [["Time", timed(r, "not known yet")], ["Lap times (frames)", lap_times(r)], ["Where from", plain(r["source"])], ["Made", r["made"]],
             ["Judged", state_words(r)]]
    for key, text in (("reason", "Reason"), ("frame", "First frame concerned"), ("notes", "Notes")):
        if v.get(key) not in (None, "", []):
            facts.append([text, "; ".join(map(str, v[key])) if isinstance(v[key], list) else v[key]])
    can_judge, videos = ctx.tool.setup()["can_judge"], ctx.tool.videos(id_, run_id)
    emulator_unavailable = ctx.tool.jobs.running() is not None or not can_judge
    attempt = r.get("last_attempt")
    return page(f"Run {run_id[:8]}", head(ctx, q), job_link(ctx),
                alert(p(a("/setup", "Connect the ROM and BizHawk"), " to watch or judge this run.")) if not can_judge else None,
                card("Race details", table(None, facts), actions(
                    form(ctx, url + "/watch", "Watch in BizHawk", back=back, disabled=emulator_unavailable),
                    form(ctx, url + "/check", "Judge again" if r["verdict"] else "Judge run", back=back, disabled=emulator_unavailable, variant="outline"))),
                card("Latest judging attempt",
                      status(*{"verified": ("Verified", "good"), "refused": ("Refused", "bad"),
                               "trouble": ("Check interrupted", "warning")}[attempt["outcome"]]),
                      p(attempt["reason"]) if attempt.get("reason") else None,
                      p(f"First relevant frame {attempt['frame']}") if attempt.get("frame") is not None else None,
                      p(attempt["at"]) if attempt.get("at") else None) if attempt else None,
                card("Video", p("An MP4 with the game's sound. BizHawk records the run in a minimized window first; then the video is put together."),
                      form(ctx, url + "/video", "Export video", select("Controller overlay", "overlay",
                           [("with", "With controller and lap times"), ("without", "Without, only the game")]), back=back, disabled=emulator_unavailable),
                      *(part for kind, words in (("with", "With overlay"), ("without", "Without overlay")) if videos[kind] for part in (
                          tag("h3", words),
                           tag("video", id_=f"video-{kind}", src=f"{url}/video.mp4?overlay={kind}", controls="controls", preload="metadata", playsinline="playsinline", class_="run-video"),
                          actions(button("Play in browser", type_="button", data_play_video=f"video-{kind}"),
                                  form(ctx, url + "/video/show", "Show in folder", back=back, variant="outline", overlay=kind)),
                          p("Saved as ", tag("code", videos[kind]["file"]), f" ({videos[kind]['bytes'] / 1e6:.0f} MB)"))), id_="video"),
                card("Exports", actions(button("Download inputs (.json)", href=url + "/file", variant="outline"),
                                        button("Download movie (.bk2)", href=url + "/movie", variant="outline")),
                      p("The inputs file contains only button presses and can be shared.")), ctx=ctx, step="/results")


def compare_picker(ctx, id_: str) -> str:
    q = ctx.tool.project(id_)
    base = f"/projects/{id_}/compare"
    search = ctx.query.get("q", "")[:100].strip()
    ready_only = "1" if ctx.query.get("ready_only") == "1" else ""
    after = ctx.query.get("after", "")
    slots = {key: ctx.query.get(key, "") for key in ("a", "b")}
    slots = {key: value if re.fullmatch(RUN_ID, value) else "" for key, value in slots.items()}
    editing = ctx.query.get("slot")
    slot = editing if editing in slots else "a" if not slots["a"] else "b"
    other = "b" if slot == "a" else "a"
    labels = dict(a="Baseline run", b="Comparison run")
    query_time = search.replace("′", "'").replace("″", '"')
    got = ctx.tool.runs_picker(id_, query_time, ready_only, limit=30, after=after if re.fullmatch(RUN_ID, after) else "")
    visible = {r["id"]: r for r in got["items"]}
    current = {}
    for key, value in slots.items():
        if value:
            current[key] = visible.get(value)
            if not current[key]:
                matches = ctx.tool.runs_picker(id_, value)["items"]
                current[key] = next((r for r in matches if r["id"] == value), None)

    def picker_link(**change):
        params = dict(q=search, ready_only=ready_only, slot=slot, **slots) | change
        query = urlencode({k: v for k, v in params.items() if v})
        return f"{base}/pick?{query}"

    def describe(r):
        return f"{label(r)} · {r['time_kind']} time" if r["time_kind"] else label(r)

    def picked(key):
        run = current.get(key)
        return tag("div", tag("dt", labels[key]), tag("dd", describe(run) if run else "Choose a run below"),
                   p(run["not_comparable_reason"]) if run and not run["comparable"] else None,
                   a(picker_link(slot=key) + "#choose-run", "Change run", aria_label=f"Change {labels[key].lower()}") if run and key != slot else None)

    def run_row(r):
        run_id = r["id"]
        if run_id == slots[slot]:
            action = status("Selected", "good")
        elif run_id == slots[other]:
            action = f"Selected as {labels[other].lower()}"
        elif r["comparable"]:
            next_slot = other if not slots[other] else slot
            action = button(f"Use as {labels[slot].lower()}", href=picker_link(**{slot: run_id, "slot": next_slot}, after=after),
                            variant="outline", aria_label=f"Use {run_id[:8]} as {labels[slot].lower()}")
        else:
            action = r["not_comparable_reason"]
        return [a(f"/projects/{id_}/runs/{run_id}", describe(r)), plain(r["source"]), action]

    can_compare = slots["a"] != slots["b"] and all(current.get(k) and current[k]["comparable"] for k in slots)
    filters = tag("form", *(void("input", type="hidden", name=name, value=value) for name, value in dict(slot=slot, **slots).items()),
                  field("Search runs", "q", search, "search", "Search by time, run ID, source, or verdict.", maxlength=100),
                  tag("label", void("input", type="checkbox", name="ready_only", value="1", checked=bool(ready_only)), "Comparison-ready only",
                      class_="checkbox"),
                  button("Filter runs", variant="outline"), action=f"{base}/pick", method="get",
                  class_="picker-filters")
    return page("Pick runs to compare", head(ctx, q),
                card("Selected runs", tag("dl", *(picked(key) for key in slots), class_="counters run-selection"),
                      button("Open comparison", href=f"{base}?{urlencode(slots)}") if can_compare else
                      p("Choose two different runs with lap times and a saved path.")),
                card(f"Choose the {labels[slot].lower()}", filters, p(f"{got['total']} matching {'run' if got['total'] == 1 else 'runs'}"),
                      table(["Run", "Source", "Selection"], [run_row(r) for r in got["items"]]) if got["items"] else
                      p("Try changing the search or filters."),
                      actions(button("First page", href=picker_link(), variant="outline") if after else None,
                              button("More runs", href=picker_link(after=got["next"]), variant="outline") if got["next"] else None),
                      id_="choose-run"), ctx=ctx, step="/results")


def compare(ctx, id_: str) -> str:
    q = ctx.tool.project(id_)
    c = ctx.tool.compare(id_, ctx.query.get("a", ""), ctx.query.get("b", ""))
    num = lambda v: "-" if v is None else f"{v:+.3f}"
    rows = [[pt["lap"], pt["tenth"], num(pt["seconds"]), num(pt["gap"]), num(pt["change_seconds"]), num(pt["change"])] for pt in c["points"]]
    data = tag("div", table(["Lap", "Tenth", "Gap (s)", "Gap (frames)", "Change (s)", "Change (frames)"], rows, numeric=range(6)), data_compare_rows="true")
    base = f"/projects/{id_}"
    summ = tag("dl", *(tag("div", tag("dt", title), tag("dd", a(f"{base}/runs/{r['id']}", label(r)))) for title, r in
                       (("Baseline", c["a"]), ("Comparison", c["b"]))), class_="counters")
    chart = tag("div", select("Show", "lap", [("all", "All laps"), *((str(n), f"Lap {n}") for n in range(1, c["laps"] + 1))]),
                tag("canvas", aria_hidden="true"), class_="comparison-chart", hidden=True, data_chart="true")
    return page("Compare two runs", head(ctx, q),
                card("Finish gap", p(tag("strong", c["text"])), summ,
                      actions(button("Swap runs", href=f"{base}/compare?a={c['b']['id']}&b={c['a']['id']}", variant="outline"),
                              button("Choose runs", href=f"{base}/compare/pick?a={c['a']['id']}&b={c['b']['id']}", variant="outline"))),
                card("Lap by lap", p("A positive gap means the comparison run is behind. Change shows time gained or lost within that tenth."),
                      chart, details("Timing table", data)),
                details("Timing by tenth across all laps", table(["Tenth", "Change (s)", "Change (frames)"],
                    [[t["tenth"], num(t["change_seconds"]), num(t["change"])] for t in c["tenths"]])),
                ctx=ctx, step="/results")


def left(ctx, id_: str) -> str:
    q = ctx.tool.project(id_)
    got = ctx.tool.potential(id_)
    body = [head(ctx, q), p(tag("strong", got["text"])),
            p(f"Made from what the game did in the {got['runs']} runs of this project that it has verified, never from our copy of its rules. Each lap is cut into ten "
              "pieces by the place on the way round, and for each piece the fastest of all these runs is taken."),
            p("It is no promise: the pieces may not fit together. A fast piece can need a way of entering it that costs time before. It is also a rough figure: where two "
              "runs take different lines, 'the same place' is not exact, a single piece can be several frames off, and picking the fastest of many also picks up such errors, "
              "so the sum leans to the hopeful side.") if got["places"] else None]
    if got["places"]:
        body += [h2("Where the best run loses most"), p("Best run: ", a(f"/projects/{id_}/runs/{got['best']['id']}", label(got["best"])), "."),
                 table(["Lap", "Tenth of the lap", "Lost, seconds", "Lost, frames", "Fastest there"],
                       [[x["lap"], x["tenth"], f"{x['lost_seconds']:.3f}", f"{x['lost_frames']:.2f}",
                         a(f"/projects/{id_}/compare?a={x['fastest_run']}&b={got['best']['id']}", f"run {x['fastest_run'][:8]}: compare")] for x in got["places"]])]
    return page("Time left", *body, ctx=ctx, step="/results")


def queue(ctx) -> str:
    got, projects = ctx.tool.queue_facts(), ctx.tool.projects(1000)["items"]
    share = ctx.tool.setup()["share"]
    rows = []
    for item in got["items"]:
        url, can = f"/api/queue/items/{item['id']}", item["state"] in ("waiting", "running")
        rows.append([a(f"/projects/{item['project']}/improve", item["name"]), f"{item['minutes']:g}", f"{item['share']:.0%}",
                     state_badge(item["state"]), f"{item['used']:.1f}", plain(item["text"]),
                     actions(form(ctx, url, "Skip", want="skip", back="/queue", variant="outline") if can else None,
                             form(ctx, url, "Remove", want="remove", back="/queue", variant="destructive"))])
    waiting = any(item["state"] in ("waiting", "running") for item in got["items"])
    return page("Queue",
                card("Scheduled searches", live("queue-status", state_badge("running" if got["on"] else "stopped"),
                      p(plain(got["message"])) if got["message"] else None,
                      form(ctx, "/api/queue", "Stop the queue", want="stop", back="/queue", variant="destructive") if got["on"] else
                      form(ctx, "/api/queue", "Start the queue", want="start", back="/queue", disabled=not waiting)),
                      live("queue-items", table(["Project", "Minutes", "GPU share", "State", "Minutes used", "Note", "Actions"], rows) if rows else
                           p("Add a project to schedule your first search."))),
                card("Add a project",
                      form(ctx, "/api/queue/items", "Add to queue", select("Project", "project", [(q["id"], f"{q['map_name']}, {q['driver_name']}, {q['laps']} laps") for q in projects]),
                           *limits(share, "60", required=True), back="/queue")
                      if projects else button("Choose a map and driver", href="/choose")),
                ctx=ctx, refresh=5 if got["on"] else None,
                intro="Search projects one at a time. The queue waits for you to start it after reopening the tool.")


def drivers(ctx, map_: str = "", laps: str = "") -> str:
    c = ctx.tool.choices()
    map_, laps = map_ or ctx.query.get("map", ""), laps or ctx.query.get("laps", "5")
    options = [(m["key"], m["name"] + ("" if m["judge"] else " (races cannot be confirmed there yet)")) for m in c["maps"] if m["open"] and m["search"]]
    numbers = [(str(n), str(n)) for n in c["laps"]]
    body = [tag("div", card("Schedule a comparison",
                 form(ctx, "/api/drivers", "Put the four into the queue", select("Map", "map", options, map_ or None), select("Laps", "laps", numbers, laps),
                      *limits(ctx.tool.setup()["share"], "60", required=True, label="Minutes per driver"), back="/drivers/{id}")),
                card("View existing times",
                      tag("form", select("Map", "map", options, map_ or None), select("Laps", "laps", numbers, laps),
                          button("Show times", variant="outline"), method="get", action="/drivers")),
                class_="columns")]
    if map_:
        got = ctx.tool.drivers(map_, laps)
        rows = [[r["kind"], r["driver_name"], a(f"/projects/{r['project']}", "project") if r["project"] else "-", timed(r["best"]),
                 "-" if r["behind_frames"] is None else "the best" if r["behind_frames"] == 0 else f"{r['behind_seconds']:.2f} s ({r['behind_frames']} frames) behind",
                 r["queue"] or "-", r["searched_seconds"]] for r in got["rows"]]
        body.insert(0, card(f"{got['map_name']} · {got['laps']} laps", live("driver-times",
                     table(["Class", "Driver", "Project", "Best verified time", "Behind the best", "Queue", "GPU seconds"], rows),
                     p(got["text"], " Previously searched projects may have had more time to improve."),
                     None if got["judge_can_confirm"] else p("Verified times are unavailable for this map."),
                     form(ctx, "/api/queue", "Start the queue", want="start", back=f"/drivers/{map_}/{laps}")
                     if not ctx.tool.queue.on and any(r["queue"] == "waiting" for r in got["rows"]) else None)))
    return page("Compare drivers", *body, ctx=ctx, refresh=10 if map_ and ctx.tool.queue.on else None,
                intro="Give each of the four driver classes the same search budget and compare verified times.")


def job(ctx, job_id: str) -> str:
    j = ctx.tool.job(job_id)
    back = ctx.query.get("back", "/")
    if not re.fullmatch(r"/(?!/)[A-Za-z0-9/_.-]*", back):
        back = "/"
    cancelling = j.get("cancelling")
    body = [actions(state_badge("cancelling" if cancelling else j["state"]), tag("span", f"{j['seconds']:.0f} s elapsed", class_="muted"))]
    if cancelling:
        body.append(p("Cancellation requested. Waiting for the job to stop."))
    body.append(p(j["text"]))
    cancel = form(ctx, f"/api/jobs/{job_id}/cancel", "Cancel job", back=back, variant="destructive") if j["state"] == "running" and not cancelling else None
    if j["error"]:
        body.append(alert(p(j["error"]["text"]), destructive=True))
    result = j["result"] or {}
    if j["state"] == "done" and j["kind"] == "map-check":
        equal = result.get("equal")
        summary = {True: ("Drives matched", "good"), False: ("Difference found", "warning"), None: ("No drives compared", "neutral")}
        body.append(status(*summary[equal]))
        course, driver = maps.MAPS.get(result.get("map")), maps.DRIVERS.get(result.get("driver"))
        if course and driver:
            body.append(p(f"{course.name} · {driver.name}"))
        totals = [("Frames compared", f"{result.get('frames', 0):,}")]
        if "drives" in result:
            totals.insert(0, ("Drives compared", len(result["drives"])))
        body.append(counters(totals))
        first = result.get("first")
        if first:
            body.append(p(f"First difference in drive {first['drive']}, frame {first['frame']} ({first['value']})."))
            if "game" in first and "copy" in first:
                body.append(counters([("BizHawk value", first["game"]), ("Search value", first["copy"])]))
        if result.get("why"):
            body.append(p(result["why"]))
    if j["state"] == "done" and j["kind"] == "gpu-check":
        body.append(status("GPU test passed", "good") if result.get("ok") else status("GPU test failed", "bad"))
        if result.get("name"):
            body.append(p(result["name"]))
        measures = [(label_, f"{result[key]:g} s") for label_, key in (("Compile", "compile_seconds"), ("Run", "run_seconds")) if key in result]
        if measures:
            body.append(counters(measures))
        if result.get("error"):
            body.append(p(result["error"]))
    v = result.get("verdict")
    if v:
        frames = f" ({ceil(v['exact'])} frames)" if v.get("exact") else ""
        verdict = v.get("verdict")
        body += [status((verdict or "Unknown").capitalize(), {"verified": "good", "refused": "bad", "trouble": "warning"}.get(verdict, "neutral")),
                 p(v["reason"]) if v.get("reason") else None,
                 p(tag("strong", f"{race_time(v['time'])}{frames}")) if v.get("time") else None]
    if "total" in result:
        body.append(p(f"Of {result['total']} runs: {result['verified']} verified, {result['refused']} refused, {result['trouble']} where the check did not work."))
        body.append(p(a(f"/projects/{j['project']}/results", "Look at the results")))
    if result.get("note"):
        body.append(p(result["note"]))
    if result.get("video"):
        body.append(p("Saved as ", tag("code", result["video"]["file"]), f" ({result['video']['bytes'] / 1e6:.0f} MB)"))
    if result.get("run") and j["project"]:
        body.append(p(a(f"/projects/{j['project']}/runs/{result['run']}", "Look at this run")))
    title = {"gpu-check": "GPU test", "map-check": "Map check"}.get(j["kind"], j["kind"].capitalize() + " job")
    return page(title, card("Job status", live("job", *body), live("job-controls", cancel)), p(a(back, "Back")),
                ctx=Context(ctx.tool, back, ctx.query, ctx.token),
                refresh=2 if j["state"] == "running" else None)


ID = f"({PROJECT_ID})"
PAGES = [(r"/", start), (r"/setup", setup), (r"/choose", choose), (r"/first", lambda c: which(c, "first", "First run")), (r"/improve", lambda c: which(c, "improve", "Improve")),
         (r"/results", lambda c: which(c, "results", "Results")), (rf"/projects/{ID}", project), (rf"/projects/{ID}/first", first), (rf"/projects/{ID}/improve", improve),
         (rf"/projects/{ID}/results", results), (rf"/projects/{ID}/runs/({RUN_ID})", run), (rf"/projects/{ID}/compare", compare),
         (rf"/projects/{ID}/compare/pick", compare_picker), (rf"/jobs/({JOB_ID})", job),
         (rf"/projects/{ID}/left", left), (r"/queue", queue), (r"/drivers", drivers), (r"/drivers/([a-z0-9]{1,8})/([1-5])", drivers)]


def render(tool, path: str, query: dict, token: str) -> tuple[int, str] | None:
    """The page at this address, or None if there is none."""
    for pattern, function in PAGES:
        m = re.fullmatch(pattern, path)
        if m:
            try:
                return 200, function(Context(tool, path, query, token), *m.groups())
            except Problem as problem:
                return problem.status, error(problem.text, problem.detail)
    return None
