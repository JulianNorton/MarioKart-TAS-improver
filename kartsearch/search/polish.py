"""Improves drives: tens of thousands of copies change their buttons a little, again and again, and only the clock decides (engine/polish.h).

    p = Polisher(track, laps=5)
    p.improve([pads])                       # the whole race, stretch after stretch: [(buttons, frames won)]
    p.improve([pads], start=900, last=None) # one stretch

Every drive has an island of its own: a group of chains that begin with it, are measured against it, and take over good drives only from each other.
A chain that dies counts as lost, but goes on, and is the better the further it comes: on maps with holes or Thwomps most changes kill the kart later on."""
from __future__ import annotations

import numpy as np

from kartsearch.engine.track import LAP_1, STAND, Track, steady
from kartsearch.engine.world import C
from kartsearch.platform import card
from kartsearch.search import worth

B = 16                                  # frames of a block
NONE, LIVES = -1e9, -1e5                # the lead of a drive that is worth nothing; every lead above LIVES is one of a living drive
KEEP, MOVE = 16, 100                    # drives of an island that go on to the next stretch, and frames between two stretches
CYCLES = 2                              # times that a stretch cools down
CUT = .6                                # a try ends when it is so many frames further behind the drive it came from than the heat allows
CALL = .2                               # seconds of one call of the card
LADDER = np.array([.25, 1, 3, .5, 1, 2, .25, 1])        # how hot the chains of an island are, in turn
MARK = np.dtype([(n, "i4") for n in "x y v acc".split()] + [(n, "i2") for n in "vx vy vz z slip turn steer skid".split()] + [(n, "u2") for n in "way head charge keys held tile inwall view".split()]
                + [(n, "u1") for n in "grip row side touch pipe state mode air timer flags lap top".split()] + [("lead", "f4"), ("began", "i4"), ("rel", "i4"), ("free", "i4", 2)])     # the structs of polish.h
RULES = np.dtype([(n, "i4") for n in "chains blocks window final base size iters per need".split()] + [("cut", "f4"), ("turned", "f4"), ("near", "f4")])
ISLE = np.dtype([(n, "i4") for n in "yard given pieces open end_int row rows ahead".split()] + [("other", "i4", 8), ("back", "i4", 4), ("guest", "i4"), ("guests", "i4"), ("end_part", "f4"), ("free", "i4")])
POINT = np.dtype([("x", "i4"), ("y", "i4"), ("left", "f4"), ("way", "i4")])
HEAD = np.dtype([(n, "f4") for n in "lead top hot big".split()] + [(n, "i4") for n in "count ended root tail".split()] + [(n, "u4") for n in "r tries frames taken".split()]
                + [("top_root", "i4"), ("free", "i4"), ("pm", "u8"), ("mm", "u8")], align=True)


def mates(root: np.ndarray, tail: np.ndarray, cuts: np.ndarray) -> np.ndarray:
    """The first chain that begins with the same buttons. The others are copies and are not driven again."""
    key = np.ascontiguousarray(np.stack([np.asarray(root), np.asarray(tail), np.asarray(cuts)], 1))
    packed = key.view(np.dtype((np.void, key.dtype.itemsize * key.shape[1]))).ravel()
    _, first, inv = np.unique(packed, return_index=True, return_inverse=True)
    return first[inv].astype(np.int32)


def ahead_of(yard: np.ndarray, k: np.ndarray, size: int) -> np.ndarray:
    """By how many frames a drive is earlier than another one at the same place, for each of its frames."""
    n, out = min(len(k), size), np.zeros(size)
    y, p = yard[:, [C["x"], C["y"]]] / 65536., k[:n, [C["x"], C["y"]]] / 65536.
    near = np.full(n, 1e18)
    for by in range(-60, 61):
        at = np.clip(np.arange(n) + by, 0, len(y) - 1)
        d = ((y[at] - p) ** 2).sum(1)
        better = d < near
        near[better], out[:n][better] = d[better], by
    out[n:] = out[n - 1]
    return out


def packed(k: np.ndarray, ahead: int = 0) -> np.ndarray:
    """Rows of a kart as Marks."""
    p = np.zeros(len(k), MARK)
    for n, i in C.items():
        if n in MARK.names:
            p[n] = k[:, i] if MARK[n].kind != "u" else k[:, i].astype("i8") & (1 << 8 * MARK[n].itemsize) - 1
    p["flags"] = k[:, C["full"]] | k[:, C["hit"]] << 1 | k[:, C["slow"]] << 2
    p["rel"] = ahead
    return p


class Polisher:
    """tries: how many it has made."""

    def __init__(self, track: Track, laps: int = 5, seed: int = 1, chains: int = 32768, prove: bool = False, say=None):
        """prove: drives everything again after each stretch and compares. say(what, numbers): is told about the progress."""
        self.track, self.laps, self.chains, self.prove, self.say = track, laps, chains, prove, say or (lambda *_: None)
        self.xp, self.card = track.xp, track.program("polish.h")
        self.rng, self.crng, self.tries = np.random.default_rng(seed), track.xp.random.RandomState(seed), 0
        self.keep, self.move, self.turned, self.near, self.elite, self.like = KEEP, MOVE, 0.0, 120.0, False, 3.0
        self.table = worth.table(int(track.world["limit"]), track.xp, self.card.work).ravel()
        self.values = self.table.get()

    def add_value(self, extra: np.ndarray) -> None:
        """Adds a learned residual onto the worth table. The kernel already reads that table."""
        flat = np.asarray(extra, np.float32).ravel()
        if flat.size != self.values.size:
            raise ValueError("The learned value does not match the worth table")
        self.values = np.asarray(self.values, np.float32) + flat
        self.table = self.xp.asarray(self.values)

    def read(self, pads) -> tuple[float, np.ndarray]:
        """When a drive finishes, and its kart at every frame up to there."""
        k = self.track.drive(pads)
        end = self.track.finish(k, self.laps)
        if end is None:
            raise ValueError("The drive does not reach the finish")
        return end, k[:int(end) + 2]

    def improve(self, drives, guests=(), start: int = STAND, window: int = 208, free: int = 168, seconds: float = 4, last: float | None = 8, until: int | None = None, more=(), heat: float = .6, pull: float = .3, big: float = .05, near: float = 120,
                stop=lambda: False, begin: np.ndarray | None = None, finalists: int = 1) -> list[tuple]:
        """Improves each drive for itself, from frame `start` on. guests: other finished drives, of which it may take pieces, as (buttons, rows of Track.drive).

        window: frames of a stretch, at whose end the lead is read; the first `free` of them may change. seconds: of the card, for a stretch.
        last: None: only this one stretch. Else stretch after stretch to the finish, with so many seconds for the last one.
        until: end with the stretch that reaches this frame. The given drives need not finish then, and what comes out need not either.
        more: with one given drive: drives that are the same up to `start` and go on differently, for example what an earlier search has found there. They need not finish.
        heat: frames that a change may cost at first. pull: how far behind another one of its island a chain may be before it probably becomes a copy of it.
        big: share of bigger changes. near: pixels off the given drive that still count. A search for a new line uses more than the usual 120; a long polish keeps 120.
        begin: the kart in frame STAND after another countdown, or one for each drive. The given drives are only the yardstick then, and what comes out begins with this kart.
        finalists: for one window on one run, replay this many distinct promising suffixes to the finish before picking one.
        Gives (the best buttons, their lead over the given drive in frames) of each; the lead is NONE for a drive that did not work out."""
        self.near = near
        xp, rng, crng, call, D, known = self.xp, self.rng, self.crng, self.card.call, len(drives), [self.read(p) for p in drives]
        if finalists > 1 and (D != 1 or last is not None or begin is not None):
            raise ValueError("Finalist replay requires a single window and a shared starting state")
        room = int(card().free() * .6) // ((window + self.move + 160) // B * (2 * MARK.itemsize + 48))           # chains for which the card has memory now
        per = max(min(self.chains, room) // 256 * 256 // D, 8)                  # chains of an island
        N, isle, pos = per * D, np.arange(per * D) // per, np.arange(per * D) % per
        start = STAND if begin is not None else max([start, STAND, *(steady(k) - 1 for _, k in known)])           # before that the rules do not cover how a kart turns: it does there what the given drive does
        ends, karts = np.array([e for e, _ in known]), [k for _, k in known]
        size, ny = int(ends.max()) + 60, max(map(len, karts)) + 1
        if start >= ends.min() - 40:
            raise ValueError("The stretch begins at the finish")
        yard, given, isles, began = np.zeros((D, ny), POINT), np.ones((D, size), "u1"), np.zeros(D, ISLE), []
        for d, k in enumerate(karts):
            n, y, p, lap = len(k), yard[d], np.frombuffer(bytes(drives[d]), "u1")[:size], k[:, C["lap"]]
            given[d, :len(p)] = p
            y["x"][:n], y["y"][:n], y["way"][:n], y["left"][:n] = k[:, C["x"]], k[:, C["y"]], k[:, C["way"]], self.values[worth.index(k)]
            y[n:] = y[n - 1]
            began.append([int(np.argmax(lap >= LAP_1 + i)) for i in range(self.laps)])        # the frames in which its laps begin
            isles[d]["yard"], isles[d]["given"], isles[d]["pieces"], isles[d]["end_int"], isles[d]["end_part"] = d * ny, d * size, n - 1, int(ends[d]), ends[d] - int(ends[d])
        Y, G = xp.asarray(yard.reshape(-1).view("u1")), xp.asarray(given.ravel())
        visits = [k[:int(self.track.finish(k, self.laps)) + 2] for _, k in guests]
        others = np.ones((len(guests), size), "u1")
        for g, (p, _) in enumerate(guests):
            p = np.frombuffer(bytes(p), "u1")[:size]
            others[g, :len(p)] = p
        # the drives that go on, their lead, the kart of each at the start of the stretch, whose they are, and which ones each island begins with
        rows, starts, whose = given.copy(), np.concatenate([packed(k[start:start + 1] if begin is None else np.atleast_2d(begin)[d % len(np.atleast_2d(begin))][None]) for d, k in enumerate(karts)]), np.arange(D)
        for p in more if D == 1 else ():
            p = np.frombuffer(bytes(p), "u1")[:size]
            row = given[:1].copy()
            row[0, start:len(p)] = p[start:]
            rows, starts, whose = np.concatenate([rows, row]), np.concatenate([starts, starts[:1]]), np.append(whose, 0)
        lead0, moved, origin, curves = np.zeros(len(rows)), np.zeros(len(rows), int), np.maximum(np.arange(len(rows)) - D + 1, 0), [np.zeros(size + 1)]
        for r in rows[D:]:                              # by how much each of them is ahead of the given drive, place by place
            curves.append(ahead_of(karts[0], self.track.drive(r.tobytes()), size + 1))
        ladder_c, isle_c, base, lost, history = xp.asarray(LADDER[pos % 8], "f4"), xp.asarray(isle), start, set(), []
        shelter = xp.asarray(pos % 2 == 0)              # lost chains that are not replaced by living ones in the first half of a stretch
        while True:
            ahead = np.array([int(np.floor(lead0[whose == d].max() + .5)) if (whose == d).any() else 0 for d in range(D)])
            history.append((base, ahead))
            final = base + window >= (ends - ahead).min() - 30
            long = size - base if final else window
            nb = (long + B - 1) // B
            if nb > 64:
                raise ValueError("A stretch is longer than 1,024 frames")
            rules = np.zeros(1, RULES)
            for n, v in dict(chains=N, blocks=nb, window=long, final=final, base=base, size=size, per=per, need=LAP_1 + self.laps, cut=CUT, turned=self.turned, near=self.near).items():
                rules[n] = v
            count = np.bincount(whose, minlength=D)
            roots = [np.flatnonzero(whose == d) for d in range(D)]
            isles["row"], isles["rows"], isles["open"], isles["ahead"] = np.cumsum(count) - count, count, (ends - ahead).astype(int) + 1 - base if final else free, ahead
            isles["guest"], isles["guests"] = len(rows), len(guests)
            shift = np.zeros(len(rows) + len(guests), "i4")
            for g, k in enumerate(visits):              # when is a guest where the first given drive is in the middle of this stretch?
                at = min(base + int(ahead[0]) + free // 2, len(karts[0]) - 1)
                lo, hi = max(at - 90, 0), min(at + 90, len(k))
                if lo < hi:
                    off = np.hypot(*((k[lo:hi, i] - karts[0][at, i]) / 65536 for i in (0, 1)))
                    shift[len(rows) + g] = lo + int(off.argmin()) - (base + free // 2) if off.min() < 60 else 0
            for d in range(D):                          # the same place in other laps
                here = base + int(ahead[d])
                l = max(int(np.searchsorted(began[d], here, side="right")) - 1, 0)
                isles[d]["other"] = ([began[d][i] - began[d][l] + int(ahead[d]) for i in range(self.laps) if i != l] + [0] * 8)[:8]
                back = []
                for i in range(1, min(l, 4) + 1):
                    off = began[d][l] - began[d][l - i]
                    then = [int(a[d]) for b, a in history if b <= base - off]
                    if then:
                        back.append(off - (int(ahead[d]) - then[-1]))
                isles[d]["back"] = (back + [0] * 4)[:4]
            # chains: half of them a drive as it is, the others with the given buttons, moved by about its lead, from one of some places on
            h = np.zeros(N, HEAD)
            h["root"] = np.concatenate([(roots[d] if len(roots[d]) else np.array([0]))[np.arange(per) % max(len(roots[d]), 1)] for d in range(D)])
            as_is = (pos < len(rows)) | (rng.random(N) < .5)
            h["tail"] = np.where(as_is, 0, rng.integers(-3, 5, N))
            first = max(free - self.move, 0)
            cuts = np.where(as_is, 1 << 30, rng.choice([first, first, first + 40], N)).astype("i4")
            h["r"], h["hot"], h["big"] = rng.integers(1, 1 << 32, N), heat * LADDER[pos % 8], np.where(pos // 8 % 4 == 3, max(big, .3), big)
            dev, at_of, hs = xp.asarray(h.view("u1").reshape(N, HEAD.itemsize)), {n: HEAD.fields[n][1] for n in HEAD.names}, HEAD.itemsize
            M, P, TP = xp.empty((2 * nb * N, MARK.itemsize), "u1"), xp.empty((2 * nb * N, 4), "u4"), xp.zeros((nb * N, 4), "u4")
            rows_c, shift_c, isles_c, starts_c = xp.asarray(np.concatenate([rows, others])), xp.asarray(shift), xp.asarray(isles.view("u1")), xp.asarray(starts.view("u1").reshape(-1, MARK.itemsize))
            of_heads = lambda name: dev[:, at_of[name]:at_of[name] + 4].copy().view("f4").ravel()

            def run(name, *more, iters=0, threads=N):
                rules["iters"] = iters
                return call(name, threads, xp.asarray(np.frombuffer(rules.tobytes(), "u1")), isles_c, dev, M, P, TP, Y, self.table, rows_c, G, shift_c, *more, group=128)

            def resample(force, all_=True):             # a chain far behind another one of its island becomes a copy of it
                lead = of_heads("lead")
                other = isle_c * per + crng.randint(0, per, N)
                gap, living = lead[other] - lead, lead > LIVES
                gap = xp.where(living | living[other], gap, gap / 10)           # among the lost, ten frames further count as one frame
                go = crng.random_sample(N) > xp.exp(-xp.clip(gap, 0, 50) / force)
                if not all_:
                    go &= ~(shelter & ~living & living[other])
                go &= ~go[other]
                run("copy", xp.where(go, other, -1).astype("i4"))

            root_c, tail_c = h["root"].copy(), h["tail"].copy()

            def drive_begin(active):                # one drive per distinct opening; the copies take its marks and keep their own random numbers
                rep = mates(root_c, tail_c, cuts)
                ident = np.arange(N, dtype=np.int32)
                who = np.where(active, rep, np.int32(-1))
                run("begin", starts_c, xp.asarray(cuts), xp.asarray(who))
                dup = np.where(active & (rep != ident), rep, np.int32(-1))
                if (dup >= 0).any():
                    run("clone", xp.asarray(dup))

            drive_begin(np.ones(N, dtype=bool))
            for turn in range(3):                       # chains that die at once try other places and moves
                dead = (of_heads("lead") < LIVES).get()
                if not dead.any():
                    break
                q, n = dev.get().view(HEAD).ravel(), int(dead.sum())
                q["root"][dead] = h["root"][isle[dead] * per + rng.integers(0, per, n)]
                q["tail"][dead] = rng.integers(-5, 7, n)
                cuts[dead] = rng.integers(0, max(first, 1) + 60, n)
                root_c[dead], tail_c[dead] = q["root"][dead], q["tail"][dead]
                dev[:] = xp.asarray(q.view("u1").reshape(N, hs))
                drive_begin(dead)                       # a chain that still lives is left as it is
            born = float((of_heads("lead") > LIVES).mean())
            resample(pull, False)
            stop_at, iters, used, now = seconds if last is None or not final else last, 60, 0.0, NONE           # used: the time that the card worked
            while used < stop_at * (1 if now > LIVES else 3):   # nobody lives yet: it takes up to three times as long
                part = min(used / stop_at, .999)
                cool = 1 - part * CYCLES % 1
                dev[:, at_of["hot"]:at_of["hot"] + 4] = (heat * ladder_c * cool).astype("f4").view("u1").reshape(N, 4)
                took = run("polish", iters=iters)
                now = float(xp.maximum(of_heads("lead"), of_heads("top")).max())
                resample(max(pull * cool, .02), part >= .5)
                used += max(took, .01)
                iters = int(np.clip(iters * np.clip(min(CALL, stop_at / 10) / max(took, 1e-3), .5, 2), 20, 3000))
            run("settle")
            heads = dev.get().view(HEAD).ravel()
            top = heads["top"].astype("f8")
            bests = top.reshape(D, per).max(1)
            self.tries += int(heads["tries"].astype("i8").sum())
            if self.prove:
                wrong = xp.zeros(N, "i4")
                run("prove", wrong)
                if (wrong > 0).any():
                    raise AssertionError(f"The shortcuts differ from driving everything: {int((wrong > 0).sum())} of {N} drives, {np.bincount(wrong.get())}")

            def report(c):
                points = min(long, 1000) // 4
                out = xp.zeros((len(c), points, 2), "u2")
                call("lines", len(c), xp.asarray(np.frombuffer(rules.tobytes(), "u1")), isles_c, dev, M, P, TP, Y, self.table, rows_c, G, shift_c, starts_c, xp.asarray(np.asarray(c, "i4")),
                     np.int32(len(c)), np.int32(points), out, group=128)
                self.say("stretch", dict(base=base, frames=long, final=bool(final), born=born, alive=float((top > LIVES).mean()), leads=[float(b) for b in bests], tries=self.tries, end=float(ends[0]),
                                         lines=out.get().tolist()))

            def shift_of(c):                            # how many frames earlier than in the drive that it comes from the rest of a drive has to begin
                a = ahead[isle[c]]
                behind = np.array([curves[o][min(base + long, size)] for o in origin[heads["top_root"][c]]])
                return np.round(np.clip(top[c], a - 5, a + 20) - behind).astype(int)

            def pads_of(c):                             # the whole best drives of the given chains
                c = np.asarray(c)
                w = TP.reshape(nb, N, 4)[:, xp.asarray(c)].get().transpose(1, 0, 2).copy().view("u1").reshape(len(c), -1)[:, :long]
                r = heads["top_root"][c]
                p, tail = rows[r].copy(), np.arange(base + long, size)
                p[:, base:base + long] = w
                if len(tail):
                    at = np.clip(tail[None] + (shift_of(c) - moved[r])[:, None], 0, size - 1)
                    p[:, base + long:] = np.take_along_axis(rows[r], at, 1)
                return p

            if final or last is None or stop() or (until and base + window >= until):
                if finalists > 1:
                    candidates = np.flatnonzero(top > LIVES)
                    if not len(candidates):
                        return [(given[0].tobytes(), NONE)]
                    ranked = candidates[np.argsort(-top[candidates], kind="stable")[:8 * finalists]]
                    pads = pads_of(ranked)
                    # Take one copy of each whole continuation. Equal proxy scores keep chain order.
                    suffixes = np.ascontiguousarray(pads[:, base:])
                    keys = suffixes.view(np.dtype((np.void, suffixes.shape[1]))).ravel()
                    first = np.sort(np.unique(keys, return_index=True)[1])[:finalists]
                    ends_exact = base + self.track.finish_suffixes(karts[0][base], suffixes[first], self.laps)
                    winner = int(ends_exact.argmin())
                    lead = ends[0] - ends_exact[winner]
                    report(ranked[first[winner:winner + 1]])
                    return [(pads[first[winner]].tobytes(), float(lead))] if lead > 0 else [(given[0].tobytes(), NONE)]
                c = top.reshape(D, per).argmax(1) + np.arange(D) * per
                report(c)
                p = pads_of(c)
                return [(p[d].tobytes(), NONE if d in lost or bests[d] < LIVES else float(bests[d])) for d in range(D)]
            # the best drives of each island go on, but only one of those that are all but the same when the next stretch begins
            contenders = np.flatnonzero((top > LIVES) & (top >= bests[isle] - self.like)).astype("i4")
            if not len(contenders):
                return [(given[d].tobytes(), NONE) for d in range(D)]
            where = xp.empty((len(contenders), MARK.itemsize), "u1")
            fine = xp.empty(len(contenders), "u1")
            run("advance", starts_c, np.int32(self.move), xp.asarray(contenders), np.int32(len(contenders)), where, fine, threads=len(contenders))
            marks = where.get().view(MARK).ravel()
            ok = np.flatnonzero(fine.get())
            ok = ok[np.argsort(-top[contenders[ok]], kind="stable")]
            k = marks[ok]
            key = np.stack([isle[contenders[ok]], k["x"] >> 14, k["y"] >> 14, (k["v"] >> 16) // 4, k["way"] >> 8, k["state"], k["charge"] // 4, k["timer"] // 2], 1).astype("i4")
            ok = ok[np.sort(np.unique(np.ascontiguousarray(key).view("V32").ravel(), return_index=True)[1])]
            chosen = [ok[isle[contenders[ok]] == d][:self.keep] for d in range(D)]
            lost |= {d for d in range(D) if not len(chosen[d])}         # no chain of its island lives: it is given up
            if len(lost) == D:
                return [(given[d].tobytes(), NONE) for d in range(D)]
            chosen = np.concatenate(chosen)
            starts = marks[chosen]
            chosen = contenders[chosen]
            report(chosen[:8])
            rows, lead0, moved, origin, whose = pads_of(chosen), top[chosen], shift_of(chosen), origin[heads["top_root"][chosen]], isle[chosen]
            if self.elite:
                rows, lead0, moved, origin, whose = np.concatenate([given, rows]), np.append(np.zeros(D), lead0), np.append(np.zeros(D, int), moved), np.append(np.zeros(D, int), origin), np.append(np.arange(D), whose)
                starts = np.concatenate([*(packed(k[base + self.move:base + self.move + 1]) for k in karts), starts])
                order = np.argsort(whose, kind="stable")
                rows, lead0, moved, origin, whose, starts = rows[order], lead0[order], moved[order], origin[order], whose[order], starts[order]
            base += self.move
            del M, P, TP, dev, where, fine
