"""Projects that are searched one after the other, also over night.

data/queue.json holds the list. A search is started the same way as by the button (Tool.search), so that all its rules hold, and only one runs at a time. Whether the queue is
working is not written down: after a restart of the tool it waits until the user starts it again."""
from __future__ import annotations

import secrets
import threading
import time

from kartsearch.app.jobs import Problem
from kartsearch.core import store

TIME_OVER, BY_USER = "The time that the user gave is over", "Stopped by the user"        # what the search says when it ends (search/talk.py)
LIVE = ("starting", "running", "pausing", "paused", "stopping")
LOOK = 1.0              # seconds between two looks
KEEP = 10.0             # seconds between two writes of the time that a search has used


class Queue:
    """Items: id, project, minutes, share, state (waiting, running, done, stopped, skipped, failed), used (minutes that its search has run), text (why it ended so)."""

    def __init__(self, tool, look: float = LOOK):
        self.tool, self.file, self.look = tool, tool.data / "queue.json", look
        self.lock, self.thread, self.over = threading.RLock(), None, threading.Event()
        self.on, self.message, self.kept = False, "", 0.0
        got = store.read(self.file)
        self.items = [i for i in got.get("items", []) if isinstance(i, dict) and "project" in i] if isinstance(got, dict) else []
        for item in self.items:
            if item["state"] == "running":              # the tool ended while it ran: it has used what it has used
                item["state"] = "waiting"

    def save(self) -> None:
        store.write(self.file, dict(items=self.items))
        self.kept = time.time()

    def _item(self, id_: str) -> dict:
        item = next((i for i in self.items if i["id"] == id_), None)
        if item is None:
            raise Problem("unknown-item", "There is no such entry in the queue", 404)
        return item

    def share(self, share: float) -> None:
        """A new share of the card for what is not done yet."""
        with self.lock:
            for item in self.items:
                if item["state"] in ("waiting", "running"):
                    item["share"] = share
            self.save()

    # ---- what the user wants
    def add(self, project: str, minutes, share=None) -> dict:
        self.tool.project_object(project)
        try:
            minutes = float(minutes)
            if not 0.01 <= minutes <= 1e5:
                raise ValueError
        except (TypeError, ValueError):
            raise Problem("choice", "Every entry of the queue needs a number of minutes, or the queue would never get past it") from None
        share = self.tool._share(share) if share not in (None, "") else store.settings(self.tool.data)["share"]
        with self.lock:
            item = dict(id=secrets.token_hex(4), project=project, minutes=minutes, share=share, state="waiting", used=0.0, text="")
            self.items.append(item)
            self.save()
        return item

    def start(self) -> None:
        with self.lock:
            if not any(i["state"] in ("waiting", "running") for i in self.items):
                raise Problem("nothing", "Nothing in the queue waits. Add a project first", 409)
            self.on, self.message = True, ""
            if self.thread is None:
                self.thread = threading.Thread(target=self._work, daemon=True)
                self.thread.start()
        self.step()

    def stop(self) -> None:
        """Ends the queue's search and lets the queue wait. The entry keeps the time that it has used and can go on."""
        with self.lock:
            self.on, self.message = False, "You stopped the queue."
            for item in self.items:
                if item["state"] == "running":
                    self._end_search(item)
                    item["state"] = "waiting"
            self.save()

    def skip(self, id_: str) -> None:
        with self.lock:
            item = self._item(id_)
            if item["state"] not in ("waiting", "running"):
                raise Problem("choice", "Only an entry that waits or runs can be skipped", 409)
            if item["state"] == "running":
                self._end_search(item)
            item["state"], item["text"] = "skipped", "You skipped it"
            self.save()

    def remove(self, id_: str) -> None:
        with self.lock:
            item = self._item(id_)
            if item["state"] == "running":
                self._end_search(item)
            self.items.remove(item)
            self.save()

    def _end_search(self, item: dict) -> None:
        try:
            self._count(item, self.tool.searches.state(self.tool.project_object(item["project"])))
            self.tool.search(item["project"], "stop")
        except Problem:
            pass

    # ---- the work
    def _work(self) -> None:
        while not self.over.wait(self.look):
            try:
                self.step()
            except Exception as error:                  # a full disk or the like: say it, and wait for the user
                self.on, self.message = False, f"The queue had a problem and waits: {type(error).__name__}: {error}"

    def step(self) -> None:
        """One look: watch the search of the entry that runs, or begin the next one."""
        with self.lock:
            if not self.on:
                return
            item = next((i for i in self.items if i["state"] == "running"), None)
            if item:
                return self._watch(item)
            item = next((i for i in self.items if i["state"] == "waiting"), None)
            if item is None:
                self.on, self.message = False, "The queue is done."
                return
            left = item["minutes"] - item["used"]
            if left < 0.01:
                return self._end(item, "done", "")
            if self.tool.searches.running():            # a search that somebody started by hand, or one that is just ending
                self.message = "The queue waits until the other search has ended."
                return
            try:
                self.tool.search(item["project"], "run", item["share"], left)
            except Problem as problem:
                if problem.code == "busy":
                    self.message = problem.text
                elif problem.code == "setup":
                    self.on, self.message = False, f"The queue waits: {problem.text}"
                else:
                    self._end(item, "failed", problem.text)
                return
            item.update(state="running", before=item["used"], text="")
            self.message = ""
            self.save()

    def _count(self, item: dict, s: dict) -> None:
        if "began" in s and "at" in s:
            until = time.time() if s["state"] == "running" else s["at"]        # a search that runs writes only now and then
            ran = max(0.0, (until - s["began"] - s.get("paused", 0)) / 60)
            item["used"] = max(item["used"], item.get("before", 0.0) + ran)

    def _watch(self, item: dict) -> None:
        try:
            s = self.tool.searches.state(self.tool.project_object(item["project"]))
        except Problem as problem:
            return self._end(item, "failed", problem.text)
        self._count(item, s)
        if s["state"] in LIVE:
            if time.time() - self.kept > KEEP:
                self.save()
            return
        why = s.get("why") or ""
        if s["state"] == "stopped" and (why == TIME_OVER or why != BY_USER and item["used"] >= item["minutes"] - 0.05):
            self._end(item, "done", "")
        elif s["state"] == "stopped" and why == BY_USER:
            self.on = False
            self.message = f"You stopped the search of {item['project']} on its page, so the queue waits. Start it again to go on with the next entry."
            self._end(item, "stopped", "Stopped on the page of its project")
        else:
            said = s.get("error") or why or (s.get("output") or "").strip().splitlines()[-1:] or "the search ended without saying why"
            said = said[0] if isinstance(said, list) else said
            self._end(item, "failed", str(said)[:300])
            self.message = f"The search of {item['project']} failed: {str(said)[:300]} The queue goes on with the next entry."

    def _end(self, item: dict, state: str, text: str) -> None:
        item["state"], item["text"] = state, text
        self.save()

    def close(self) -> None:
        """The tool ends: what runs waits for the next time, with the time that it has used."""
        self.over.set()
        if self.thread:
            self.thread.join(5)
        with self.lock:
            if self.on:
                for item in self.items:
                    if item["state"] == "running":
                        try:
                            self._count(item, self.tool.searches.state(self.tool.project_object(item["project"])))
                        except Problem:
                            pass
                        item["state"] = "waiting"
                self.on = False
                self.save()
