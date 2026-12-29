"""Starts the tool: python -m kartsearch.app [--port 8642] [--no-browser]

It serves the pages on this computer only and opens the browser. Closing the window of this program ends the searches that it has started."""
from __future__ import annotations

import argparse
import signal
import sys
import webbrowser

from kartsearch import APP_NAME
from kartsearch.app.server import PORT, listen
from kartsearch.app.service import Tool


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="mariokart-tas-improver", description=f"The local server of {APP_NAME}")
    parser.add_argument("--port", type=int, default=PORT, help="first port to try (default %(default)s)")
    parser.add_argument("--no-browser", action="store_true", help="do not open the browser")
    args = parser.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    tool = Tool()
    server, url = listen(tool, args.port)
    if server is None:
        print(f"The tool runs already: {url}", flush=True)
        if not args.no_browser:
            webbrowser.open(url)
        return 0
    print(f"{APP_NAME} is running. Open {url}\nData folder: {tool.data}\nClose this window (or press Ctrl+C) to stop it.", flush=True)
    for name in ("SIGTERM", "SIGBREAK"):
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), lambda *_: sys.exit(0))
    if not args.no_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except (KeyboardInterrupt, SystemExit):
        print("Stopping ...", flush=True)
    finally:
        server.server_close()
        tool.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
