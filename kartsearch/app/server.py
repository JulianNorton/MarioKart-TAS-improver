"""The local web server: the addresses of DESIGN.md as JSON, and the plain pages of pages.py.

It listens on 127.0.0.1 only. A request must name this computer and this port (Host), may not come from another site (Origin), and may change something only with the
header "X-MarioKart-TAS-Improver: 1" or the token of the plain pages' forms. Nothing from an address reaches the file system unchecked."""
from __future__ import annotations

import json
import re
import secrets
import socket
import sys
import traceback
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from kartsearch import APP_NAME
from kartsearch.app import pages
from kartsearch.app.jobs import Problem

VERSION, PORT = "0.1.0", 8642
WRITE_HEADER = "X-MarioKart-TAS-Improver"
STATIC = Path(__file__).resolve().parent / "static"
SMALL, UPLOAD, DRAIN = 64 << 10, 6 << 20, 32 << 20
TYPES = {".css": "text/css", ".js": "text/javascript", ".html": "text/html; charset=utf-8", ".png": "image/png", ".svg": "image/svg+xml", ".json": "application/json",
         ".txt": "text/plain; charset=utf-8", ".ico": "image/x-icon", ".woff2": "font/woff2"}
ID, RUN, JOB = r"([a-z0-9]{1,8}-[a-z]{1,10}-[1-5])", r"([0-9a-f]{16})", r"([0-9a-f]{1,32})"


class File:
    """data: what is sent, or the path of a large file, which is sent piece by piece."""

    def __init__(self, data: bytes | Path, kind: str, name: str | None = None):
        self.data, self.kind, self.name = data, kind, name


class Request:
    """fields: text fields of the body; files: uploaded files; raw: the whole body; query: what stands after the question mark."""

    def __init__(self, query, fields, files, raw):
        self.query, self.fields, self.files, self.raw = query, fields, files, raw

    def number(self, name: str, default: int, most: int) -> int:
        text = self.query.get(name, "")
        if text == "":
            return default
        if not re.fullmatch(r"\d{1,6}", text) or not 1 <= int(text) <= most:
            raise Problem("bad-request", f"{name} is a number from 1 to {most}")
        return int(text)


def _upload(tool, r: Request, id_: str):
    source, data = str(r.fields.get("from") or ""), r.files.get("file")
    if not data and not source:
        data = r.raw if not r.fields and not r.files else b""
    if not data and source:
        got = re.fullmatch(f"{ID}/{RUN}", source)
        if not got:
            raise Problem("bad-request", "'from' is <project>/<run>")
        return tool.take(id_, got[1], got[2])
    return tool.upload(id_, data or b"")


def _download(name_data, kind):
    name, data = name_data
    return File(data, kind, name)


# method, address, what it does, one line for GET /api
ROUTES = [
    ("GET", "/api", lambda t, r: dict(name="kartsearch", version=VERSION, data=str(t.data), addresses=[f"{m} {plain}" for m, plain, _, _ in ROUTES]), ""),
    ("GET", "/api/setup", lambda t, r: t.setup(), ""),
    ("POST", "/api/setup", lambda t, r: t.set_setup(r.fields.get("rom"), r.fields.get("emulator"), r.fields.get("share")), ""),
    ("POST", "/api/setup/choose", lambda t, r: t.choose_file(str(r.fields.get("what", ""))), ""),
    ("POST", "/api/setup/sample", lambda t, r: t.sample_check(), ""),
    ("POST", "/api/setup/gpu-check", lambda t, r: t.gpu_check(), ""),
    ("GET", "/api/choices", lambda t, r: t.choices(), ""),
    ("POST", "/api/maps/check", lambda t, r: t.map_check(str(r.fields.get("map", "")), str(r.fields.get("driver", "dkjr")), r.fields.get("drives", 12), r.fields.get("seed", 1)), ""),
    ("GET", "/api/projects", lambda t, r: t.projects(r.number("limit", 100, 1000), r.query.get("after", "")), ""),
    ("POST", "/api/projects", lambda t, r: t.new_project(str(r.fields.get("map", "")), str(r.fields.get("driver", "")), r.fields.get("laps", 5)), ""),
    ("GET", "/api/projects/<id>", lambda t, r, p: t.project(p), ""),
    ("POST", "/api/projects/<id>/search", lambda t, r, p: t.search(p, str(r.fields.get("want", "")), r.fields.get("share"), r.fields.get("minutes")), ""),
    ("GET", "/api/projects/<id>/runs", lambda t, r, p: t.runs(p, r.number("limit", 50, 500), r.query.get("after", "")), ""),
    ("GET", "/api/projects/<id>/runs/picker", lambda t, r, p: t.runs_picker(p, r.query.get("q", ""), r.query.get("ready_only", ""), r.number("limit", 50, 500), r.query.get("after", "")), ""),
    ("POST", "/api/projects/<id>/runs", _upload, ""),
    ("GET", "/api/projects/<id>/runs/<run>", lambda t, r, p, n: t.run(p, n), ""),
    ("POST", "/api/projects/<id>/drive", lambda t, r, p: t.drive(p, r.fields.get("seconds")), ""),
    ("POST", "/api/projects/<id>/check", lambda t, r, p: t.check_all(p), ""),
    ("POST", "/api/projects/<id>/runs/<run>/check", lambda t, r, p, n: t.check(p, n), ""),
    ("POST", "/api/projects/<id>/runs/<run>/watch", lambda t, r, p, n: t.watch(p, n, r.fields.get("seconds")), ""),
    ("GET", "/api/projects/<id>/runs/<run>/file", lambda t, r, p, n: _download(t.run_file(p, n), "application/json"), ""),
    ("GET", "/api/projects/<id>/runs/<run>/movie", lambda t, r, p, n: _download(t.movie(p, n), "application/octet-stream"), ""),
    ("GET", "/api/projects/<id>/runs/<run>/video", lambda t, r, p, n: t.videos(p, n), ""),
    ("POST", "/api/projects/<id>/runs/<run>/video", lambda t, r, p, n: t.make_video(p, n, r.fields.get("overlay")), ""),
    ("GET", "/api/projects/<id>/runs/<run>/video.mp4", lambda t, r, p, n: File(t.video_file(p, n, r.query.get("overlay")), "video/mp4"), ""),
    ("POST", "/api/projects/<id>/runs/<run>/video/show", lambda t, r, p, n: t.show_video(p, n, r.fields.get("overlay")), ""),
    ("GET", "/api/projects/<id>/runs/<run>/path", lambda t, r, p, n: t.path(p, n), ""),
    ("GET", "/api/projects/<id>/compare", lambda t, r, p: t.compare(p, r.query.get("a", ""), r.query.get("b", "")), ""),
    ("GET", "/api/projects/<id>/map.png", lambda t, r, p: File(t.map_png(p), "image/png"), ""),
    ("GET", "/api/projects/<id>/picture.png", lambda t, r, p: File(t.picture_png(p), "image/png"), ""),
    ("GET", "/api/projects/<id>/lines", lambda t, r, p: t.lines(p), ""),
    ("GET", "/api/projects/<id>/log", lambda t, r, p: t.log(p, r.number("limit", 100, 1000)), ""),
    ("GET", "/api/projects/<id>/potential", lambda t, r, p: t.potential(p), ""),
    ("GET", "/api/projects/<id>/shortcuts", lambda t, r, p: t.shortcuts(p), ""),
    ("GET", "/api/queue", lambda t, r: t.queue_facts(), ""),
    ("POST", "/api/queue", lambda t, r: t.queue_set(str(r.fields.get("want", ""))), ""),
    ("POST", "/api/queue/items", lambda t, r: t.queue_add(str(r.fields.get("project", "")), r.fields.get("minutes"), r.fields.get("share")), ""),
    ("POST", "/api/queue/items/<job>", lambda t, r, i: t.queue_item(i, str(r.fields.get("want", ""))), ""),
    ("GET", "/api/drivers", lambda t, r: t.drivers(r.query.get("map", ""), r.query.get("laps", "5")), ""),
    ("POST", "/api/drivers", lambda t, r: t.drivers_start(str(r.fields.get("map", "")), r.fields.get("laps", 5), r.fields.get("minutes"), r.fields.get("share")), ""),
    ("GET", "/api/jobs", lambda t, r: t.all_jobs(), ""),
    ("GET", "/api/jobs/<job>", lambda t, r, j: t.job(j), ""),
    ("POST", "/api/jobs/<job>/cancel", lambda t, r, j: t.cancel(j), ""),
]
_PATTERNS = [(m, re.compile(plain.replace(".", r"\.").replace("<id>", ID).replace("<run>", RUN).replace("<job>", JOB)), f) for m, plain, f, _ in ROUTES]


def _job(result) -> dict | None:
    """The job in an answer, if it is one or holds one. (The "job" of a search says only what the search does.)"""
    if isinstance(result, dict):
        for d in (result, result.get("job")):
            if isinstance(d, dict) and {"id", "kind", "state", "text"} <= set(d):
                return d
    return None


def multipart(body: bytes, boundary: bytes, max_parts: int = 16) -> tuple[dict, dict]:
    """The fields and files of a form with files. Names of files are not used at all."""
    fields, files = {}, {}
    parts = body.split(b"--" + boundary)[1:]
    if len(parts) > max_parts + 1:
        raise Problem("too-large", "This form has too many parts", 413)
    for part in parts:
        if part.startswith(b"--"):
            break
        head, _, data = part.removeprefix(b"\r\n").partition(b"\r\n\r\n")
        data = data.removesuffix(b"\r\n")
        name = re.search(rb'[;\s]name="([^"]*)"', head)
        if not name:
            continue
        key = name[1].decode("utf-8", "replace")
        if re.search(rb'[;\s]filename="', head):
            files[key] = data
        else:
            fields[key] = data.decode("utf-8", "replace")
    return fields, files


class Server(ThreadingHTTPServer):
    daemon_threads, allow_reuse_address = True, False

    def __init__(self, address, tool):
        self.tool, self.token = tool, secrets.token_hex(16)
        super().__init__(address, Handler)
        port = self.server_address[1]
        self.hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
        self.url = f"http://127.0.0.1:{port}/"

    def server_bind(self):
        exclusive = getattr(socket, "SO_EXCLUSIVEADDRUSE", None)        # otherwise Windows lets two programs listen on one port
        if exclusive is not None:
            self.socket.setsockopt(socket.SOL_SOCKET, exclusive, 1)
        super().server_bind()


class Handler(BaseHTTPRequestHandler):
    server_version, sys_version, timeout = "MarioKart-TAS-Improver", "", 60

    def log_message(self, format, *args):
        pass

    def do_GET(self):
        self._serve("GET")

    def do_POST(self):
        self._serve("POST")

    # ---- answers
    def _send(self, status: int, data: bytes, kind: str, name: str | None = None, **headers) -> None:
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(data)))
        for k, v in (("Cache-Control", "no-store"), ("X-Content-Type-Options", "nosniff"), ("X-Frame-Options", "DENY"), ("Referrer-Policy", "same-origin"),
                     ("Content-Security-Policy", "default-src 'self'; img-src 'self' data:; object-src 'none'; base-uri 'none'; frame-ancestors 'none'")):
            self.send_header(k, v)
        if name:
            self.send_header("Content-Disposition", f'attachment; filename="{re.sub(r"[^A-Za-z0-9._-]", "_", name)}"')
        for k, v in headers.items():
            self.send_header(k, v)
        if self.close_connection:
            self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(data)

    def _send_large(self, path: Path, kind: str) -> None:
        """A video: piece by piece, and only the part that is asked for, so that a player can jump in it."""
        with open(path, "rb") as f:
            size = f.seek(0, 2)
            asked = re.fullmatch(r"bytes=(\d*)-(\d*)", self.headers.get("Range", ""))
            begin, end = 0, size - 1
            if asked and (asked[1] or asked[2]):
                begin = int(asked[1]) if asked[1] else max(size - int(asked[2]), 0)
                end = min(int(asked[2]), size - 1) if asked[1] and asked[2] else size - 1
                if begin > end:
                    return self._send(416, b"", kind, **{"Content-Range": f"bytes */{size}"})
            else:
                asked = None
            self.send_response(206 if asked else 200)
            for k, v in (("Content-Type", kind), ("Content-Length", str(end - begin + 1)), ("Accept-Ranges", "bytes"), ("Cache-Control", "no-store"), ("X-Content-Type-Options", "nosniff")):
                self.send_header(k, v)
            if asked:
                self.send_header("Content-Range", f"bytes {begin}-{end}/{size}")
            self.end_headers()
            f.seek(begin)
            left = end - begin + 1
            while left and (piece := f.read(min(left, 1 << 20))):
                try:
                    self.wfile.write(piece)
                except ConnectionError:                 # the player has jumped to another place, or was closed
                    self.close_connection = True
                    return
                left -= len(piece)

    def _json(self, status: int, obj) -> None:
        self._send(status, json.dumps(obj, allow_nan=False, default=str).encode(), "application/json")

    def _fail(self, status: int, code: str, text: str, page: bool, detail: dict | None = None) -> None:
        if page:
            self._send(status, pages.error(text, detail).encode(), "text/html; charset=utf-8")
        else:
            body = dict(code=code, text=text)
            if detail:
                body.update(detail)
            self._json(status, dict(error=body))

    # ---- one request
    def _serve(self, method: str) -> None:
        url = urlsplit(self.path)
        path = url.path
        page = not path.startswith("/api")
        try:
            self._route(method, path, {k: v[-1] for k, v in parse_qs(url.query).items()}, page)
        except Problem as p:
            self._fail(p.status, p.code, p.text, page or getattr(self, "form", False), p.detail)
        except FileNotFoundError as error:
            if error.filename:          # not something that the address names: a file of the tool or of the setup is missing
                traceback.print_exc()
                self._fail(500, "missing-file", f"A file is missing: {error.filename}", page)
            else:
                self._fail(404, "not-found", str(error), page)
        except ValueError as error:
            self._fail(400, "bad-request", str(error), page)
        except (ConnectionError, TimeoutError):
            self.close_connection = True
        except Exception as error:
            traceback.print_exc()
            self._fail(500, "internal", f"The tool made a mistake ({type(error).__name__}). Details are in the window of the program", page)

    def _length(self, method: str) -> int:
        if method != "POST":
            return 0
        text = self.headers.get("Content-Length", "0")
        if self.headers.get("Transfer-Encoding") or not re.fullmatch(r"\d{1,12}", text):
            self.close_connection = True
            raise Problem("length", "Send the body with its length (Content-Length)", 411)
        return int(text)

    def _drain(self, length: int) -> None:
        """Reads what was sent and is not wanted, so that the answer arrives."""
        self.close_connection = True
        left = min(length, DRAIN)
        while left > 0:
            got = self.rfile.read(min(left, 1 << 16))
            if not got:
                break
            left -= len(got)

    def _route(self, method: str, path: str, query: dict, page: bool) -> None:
        server, self.form = self.server, False
        length = self._length(method)
        origin = self.headers.get("Origin")
        if self.headers.get("Host", "").lower() not in server.hosts:
            self._drain(length)
            raise Problem("host", "This server answers only to 127.0.0.1 and localhost", 403)
        if origin is not None and origin.lower() not in {f"http://{h}" for h in server.hosts}:
            self._drain(length)
            raise Problem("origin", "Requests from other web sites are refused", 403)

        route = next(((f, m) for verb, pattern, f in _PATTERNS if verb == method and (m := pattern.fullmatch(path))), None)
        if route is None and any(pattern.fullmatch(path) for _, pattern, _ in _PATTERNS):
            self._drain(length)
            raise Problem("method", "This address does not take this kind of request", 405)
        if method == "GET":
            if route:
                return self._answer(route[0](server.tool, Request(query, {}, {}, b""), *route[1].groups()))
            if path.startswith("/static/"):
                return self._static(path[len("/static/"):])
            got = pages.render(server.tool, path, query, server.token) if page else None
            if got is None:
                raise Problem("unknown-address", "There is nothing at this address", 404)
            return self._send(got[0], got[1].encode(), "text/html; charset=utf-8")

        if route is None:
            self._drain(length)
            raise Problem("unknown-address", "There is nothing at this address", 404)
        limit = UPLOAD if path.endswith("/runs") else SMALL
        if length > limit:
            self._drain(length)
            raise Problem("too-large", f"This is too large: at most {limit >> 10} KB", 413)
        raw = self.rfile.read(length)
        kind = self.headers.get("Content-Type", "")
        fields, files = {}, {}
        if kind.startswith("multipart/form-data") and (b := re.search(r'boundary="?([^";]+)', kind)):
            fields, files = multipart(raw, b[1].encode("latin-1"))
        elif kind.startswith("application/x-www-form-urlencoded"):
            fields = {k: v[-1] for k, v in parse_qs(raw.decode("utf-8", "replace")).items()}
        header = self.headers.get(WRITE_HEADER, self.headers.get("X-Kartsearch")) == "1"
        self.form = not header and "token" in fields
        if not header and not secrets.compare_digest(fields.get("token", "").encode(), server.token.encode()):
            raise Problem("token", f"This request may not change anything: it needs the header '{WRITE_HEADER}: 1'. On a page of the tool: reload the page and try again", 403)
        fields.pop("token", None)
        back = fields.pop("next", "")
        if kind.startswith("application/json") and raw.strip():
            try:
                body = json.loads(raw.decode("utf-8-sig"))
            except (UnicodeDecodeError, json.JSONDecodeError, RecursionError):
                raise Problem("bad-request", "The body is not JSON") from None
            if not isinstance(body, dict):
                raise Problem("bad-request", "The body is a JSON object")
            if "format" not in body:            # a run file sent as it is stays a file
                fields, raw = body, b""
        result = route[0](server.tool, Request(query, fields, files, raw), *route[1].groups())
        if self.form:
            return self._after_form(result, back)
        self._answer(result, 202 if _job(result) and not path.endswith("/cancel") else 200)

    def _after_form(self, result, back: str) -> None:
        """A plain form gets a page to go to, not JSON."""
        if not re.fullmatch(r"/(?!/)[A-Za-z0-9/_.{}-]*", back):
            back = "/"
        job = _job(result)
        back = back.replace("{id}", str(result.get("id") or ""))
        if job:
            return self._send(303, b"", "text/plain", Location=f"/jobs/{job['id']}?back={back}")
        if result.get("note"):
            return self._send(200, pages.note(result["note"], back).encode(), "text/html; charset=utf-8")
        self._send(303, b"", "text/plain", Location=back)

    def _answer(self, result, status: int = 200) -> None:
        if isinstance(result, File) and isinstance(result.data, Path):
            return self._send_large(result.data, result.kind)
        if isinstance(result, File):
            return self._send(status, result.data, result.kind, result.name)
        self._json(status, result)

    def _static(self, name: str) -> None:
        """Files of app/static, for a richer page of one's own. No folders are listed."""
        parts = name.split("/")
        if not all(re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9._-]*", p) for p in parts):
            raise Problem("unknown-address", "There is nothing at this address", 404)
        file = STATIC.joinpath(*parts)
        if not file.is_file() or not file.resolve().is_relative_to(STATIC.resolve()):
            raise Problem("unknown-address", "There is nothing at this address", 404)
        self._send(200, file.read_bytes(), TYPES.get(file.suffix.lower(), "application/octet-stream"))


def ours(port: int, data: Path) -> bool:
    """Does our own server, with the same data folder, listen on this port?"""
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(f"http://127.0.0.1:{port}/api", timeout=3) as r:
            got = json.load(r)
        return got.get("name") in (APP_NAME, "kartsearch") and got.get("data") == str(data)
    except Exception:
        return False


def listen(tool, port: int = PORT, tries: int = 30) -> tuple[Server | None, str]:
    """A server on this port, or on the next free one. If our own server is there already: no server, and its address."""
    for p in range(port, port + tries):
        try:
            server = Server(("127.0.0.1", p), tool)
            return server, server.url
        except OSError:
            if ours(p, tool.data):
                return None, f"http://127.0.0.1:{p}/"
            print(f"Port {p} is taken by another program.", file=sys.stderr)
    raise OSError(f"No free port from {port} to {port + tries - 1}")
