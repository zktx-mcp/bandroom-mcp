"""The studio's renders of vocal tracks: one at a time, made by the singing engine beside the requests the server answers.

A page starts one (``Renderings.start``, for the person's Sing or for an agent's sing request it claimed), and asks how
it goes (``told``). From then on it is the server's: what the engine wrote is taken when the host tells of it
(``advance``), whether a page is open or not, and the render is kept, or the request finished with why it was not, once.

A render is of the project, the work and the track as they were when it was asked for. The files the engine will read
are told before it sings (``core.singing.known``): when they are not the ones the track was rendered with for the same
choices, nothing is rendered, and the outcome is ``confirmation_needed`` with what changed and the ``files`` to confirm:
the page asks the person, and starts again with those confirmed. The render is kept only while the track is still what
was asked for, in one write with the sing request it finishes (``engine.keep_render``), in place of the one the track
kept, which stays whenever anything fails. Each work’s latest outcome is available until its next render starts.
"""

from __future__ import annotations

import json
import logging
import sys
import traceback
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from time import monotonic
from typing import Any

from bandroom.core import singing
from bandroom.core.events import EventStore, utc_now
from bandroom.core.inputs import track_named
from bandroom.core.rules import require_sings, require_unlocked
from bandroom.core.vocals import CLAIMED, FINISHED
from bandroom.engine import TIMEOUT_S, keep_render, sing_step, sing_steps, work_read
from bandroom.engine.vocal import Singer
from bandroom.errors import BandroomError
from bandroom.host import HostError
from bandroom.jsonutil import sha256_hex
from bandroom.workspace import Workspace, gate

# How many times a write to the work is decided again when the song moved on while it was kept (``kept_work``).
WORK_TRIES = 3


def kept_work(keep: Callable[[], int | None]) -> int:
    """A write to the work (``keep``: decide it from the song as it is now and keep it at that revision, None when the
    song moved on meanwhile), decided again a few times; WORK_CONFLICT when it never holds, with nothing kept."""
    for _ in range(WORK_TRIES):
        kept = keep()
        if kept is not None:
            return kept
    raise BandroomError("WORK_CONFLICT", "The song kept changing while this was being kept", hint="Nothing was kept. Do it again.")


@dataclass
class Rendering:
    """The active render. The page gets only progress or the final outcome."""

    project: dict[str, Any]  # the project and work it was asked for in
    line: singing.Line
    request: int | None  # the sing request it answers
    confirmed: str | None  # the files the person confirmed (``files``)
    singer: Singer
    files: list[dict[str, str]] = field(default_factory=list)
    stage: str = "files"
    percent: float = 0.0

    def told(self, ended: dict[str, Any] | None = None) -> dict[str, Any]:
        return {"id": self.singer.folder.name, "track": self.line.track, "name": self.line.name, "request": self.request,
                **(ended or {"stage": self.stage, "percent": self.percent})}


class Renderings:
    """The renders of the project ``ws`` (its work read through ``store``)."""

    def __init__(self, ws: Workspace, store: EventStore) -> None:
        self.ws, self.store = ws, store
        self.running: Rendering | None = None
        self.outcomes: dict[str, dict[str, Any]] = {}  # only the page reply for each work, never the singer or score

    async def start(self, project: dict[str, Any], track: str, shown: Any, request: int | None, confirmed: str | None) -> dict[str, Any]:
        """Start rendering the vocal track ``track`` of the song the page shows (``project``), only while it is what the
        page was given (``shown``: its ``input``): words, notes or settings changed since are not rendered in its place
        (SUNG_LINE_CHANGED). A sing request the page claimed for it that cannot be started is finished with why."""
        try:
            if self.running is not None:
                which = self.running.line.name if self.running.project == project else "A track of another song"
                raise BandroomError("RENDER_RUNNING", f"{which} is being rendered, and one track is rendered at a time",
                                    where="track", hint="Nothing was started. Sing again when it is done.")
            with gate(self.ws):
                state = self.store.state
                require_unlocked(state)
                line = singing.line(state, track)
                if shown != line.input:
                    raise BandroomError("SUNG_LINE_CHANGED", f"{line.name} is not as the page shows it: it changed since the page read the song",
                                        where="track", hint="Nothing was sung. Look at it again, then Sing.")
                if request is not None:
                    self._claimed(request, line, state)
                try:
                    singer = Singer(self.ws)
                except (OSError, HostError) as exc:
                    raise _stopped("could not be started", exc) from exc
        except BandroomError as exc:
            if self.running is None or (self.running.project, self.running.request) != (project, request):
                self._finish(request, _failed(exc))  # not the one being answered
            raise
        self.outcomes.pop(project["work"], None)
        self.running = run = Rendering(project, line, request, confirmed, singer)
        try:
            await singer.sing(singing.job(line))
        except (OSError, HostError) as exc:
            return self._end(run, _failed(_stopped("could not be started", exc)))
        return run.told()

    def told(self, project: dict[str, Any]) -> dict[str, Any] | None:
        """A different tab may have started rendering before this work polled for its outcome."""
        if self.running is not None and self.running.project == project:
            return self.running.told()
        return self.outcomes.get(project["work"])

    async def advance(self) -> None:
        """Take what the engine wrote. Whatever happens, a render ends once and says how."""
        run = self.running
        if run is None:
            return
        try:
            told = run.singer.child.take()
            for line in told["lines"]:
                with self._its_song(run):
                    await self._heard(run, json.loads(line))
                if self.running is None:
                    return
            if told["ended"]:
                why = told["failed"] or f"exit status {told['status']}"  # what it said of it is in the log already
                raise _stopped("stopped before the track was sung", why)
        except BandroomError as exc:
            self._end(run, _failed(exc))
        except (OSError, HostError) as exc:
            self._end(run, _failed(_stopped("stopped before the track was sung", exc)))
        except Exception:
            traceback.print_exc(file=sys.stderr)
            self._end(run, _failed(BandroomError("INTERNAL_ERROR", "The studio server could not complete the render",
                                                 hint="Nothing was kept. The studio's error output says what went wrong.")))

    def close(self) -> None:
        """The studio is being stopped: the render on its way is not made."""
        if self.running is not None:
            self._end(self.running, _failed(BandroomError("ENGINE_FAILED", "The studio was stopped before the track was sung", hint="Nothing was kept.")))

    @contextmanager
    def _its_song(self, run: Rendering) -> Iterator[None]:
        """Of the project and the work the render was asked for in only (``Handling._made_in``)."""
        with self.store.reads(), self.store.shown_here(run.project, hint="Nothing was kept of the render."):
            yield

    async def _heard(self, run: Rendering, told: dict[str, Any]) -> None:
        [(what, value)] = told.items()
        if what == "progress":
            run.stage, run.percent = value["stage"], value["percent"]
        elif what == "files":
            run.files = value
            part = work_read(self.ws, self.store, monotonic() + TIMEOUT_S).known.get(run.line.track, {})
            build = run.singer.build
            changed, files = singing.changed_from(singing.known(run.line.record, build, value), part), sha256_hex([build, value])  # both confirmed
            if changed and run.confirmed != files:
                self._end(run, {"outcome": "confirmation_needed", "changed_from": changed, "files": files,
                                "message": f"The files {run.line.name} is sung with changed since it was rendered: {', '.join(changed)}"})
                return
            require_unlocked(self.store.state)
            run.stage = "phonemes"
            await run.singer.go()
        elif what == "refused":
            raise singing.refused(run.line, value["message"], value["syllables"], value["notes"], value["words"])
        elif what == "result":
            self._end(run, {"outcome": "kept", "render": self._keep(run, value)})

    def _keep(self, run: Rendering, result: dict[str, Any]) -> int:
        """Keep the render, only while its track is still what was asked for, and with it, in the same write, the sing
        request it finishes, only while that is claimed and its agent may still have it rendered (``_claimed``). While
        the song moves on as it is kept, it is decided again on the song as it is then."""
        ws, store, deadline = self.ws, self.store, monotonic() + TIMEOUT_S
        waveform, made = run.singer.waveform(), utc_now()
        row = {**singing.kept(run.line, run.singer.build, run.files, result, waveform), "made": made}

        def keep() -> int | None:
            state = store.state
            require_unlocked(state)
            now = singing.line(state, track_named(state, run.line.track))  # the same track, whatever it is called now
            if now.input != run.line.input:
                raise BandroomError("SUNG_LINE_CHANGED", f"{now.name} changed while it was rendered", where="track",
                                    hint="Nothing was kept. Render it again.")
            finished = None
            if run.request is not None:
                self._claimed(run.request, now, state)
                finished = {"request": run.request, "detail": {"outcome": "kept"}, "made": utc_now()}
            return keep_render(ws, store, deadline, state["revision"], row, waveform, finished)

        try:
            return kept_work(keep)
        except BandroomError as exc:
            if exc.code != "WORK_UNCONFIRMED":
                raise
            # the work itself says whether it was kept; when it cannot be read either, it stays unknown
            try:
                renders = work_read(ws, store, monotonic() + TIMEOUT_S).renders
            except BandroomError:
                raise exc from None
            for kept in renders:
                if (kept["track"], kept["sha256"], kept["made"]) == (run.line.track, row["sha256"], made):
                    return kept["id"]
            raise BandroomError("ENGINE_FAILED", f"The render of {run.line.name} could not be kept", hint="Nothing was kept. Sing again.") from exc

    def _claimed(self, number: int, line: singing.Line, state: dict[str, Any]) -> None:
        """The sing request ``number`` while it is rendered: claimed and not finished, for this vocal track as it was
        asked, and its agent may still have it rendered (``require_sings``); SING_REQUEST_TAKEN or what refuses it
        otherwise."""
        asked = sing_steps(self.ws, self.store, monotonic() + TIMEOUT_S, number)
        request, steps = asked["request"], asked["steps"]
        if CLAIMED not in steps or FINISHED in steps or (request["track"], request["input"]) != (line.track, line.input):
            raise BandroomError("SING_REQUEST_TAKEN", f"Sing request {number} is not one this studio is singing for {line.name} as it is",
                                where="request", hint="Nothing was kept for it. Read the song again.")
        require_sings(state, request["agent"], line.name)

    def _end(self, run: Rendering, ended: dict[str, Any]) -> dict[str, Any]:
        self.running = None
        reply = self.outcomes[run.project["work"]] = run.told(ended)
        try:
            run.singer.close()
        except (OSError, HostError) as exc:
            logging.getLogger(__name__).error("Could not remove %s", run.singer.folder, exc_info=exc)
        if ended["outcome"] != "kept":
            try:
                with self._its_song(run):
                    self._finish(run.request, ended)
            except BandroomError as exc:
                logging.getLogger(__name__).error("Sing request %s could not be finished: %s", run.request, exc.message)
        return reply

    def _finish(self, request: int | None, ended: dict[str, Any]) -> None:
        """Finish a claimed sing request for which no render was kept with how it ended; one finished meanwhile, by the
        very write whose answer was lost, stays as it is."""
        if request is None:
            return
        detail = {key: ended[key] for key in ("outcome", "message", "error") if key in ended}
        try:
            sing_step(self.ws, self.store, monotonic() + TIMEOUT_S, request, FINISHED, detail, utc_now(), needs=(CLAIMED,), unless=(FINISHED,))
        except BandroomError as exc:
            logging.getLogger(__name__).error("Sing request %s could not be finished: %s", request, exc.message)


def _failed(why: BandroomError) -> dict[str, Any]:
    return {"outcome": "failed", "message": why.message, "error": why.to_dict()}


def _stopped(what: str, why: Any) -> BandroomError:
    """ENGINE_FAILED for an engine that ended by itself: why goes to the log only, as it can hold this computer's paths."""
    logging.getLogger(__name__).error("The singing engine %s: %s", what, why)
    return BandroomError("ENGINE_FAILED", f"The singing engine {what}", hint="Nothing was kept. What went wrong is in the studio's error output.")
