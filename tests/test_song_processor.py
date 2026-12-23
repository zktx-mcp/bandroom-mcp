"""The playback the studio's song processor is given. The song processor itself, the actual worklet.js over the vendored
engine driven as the page drives it, is checked where the engine runs (``tests/waiting/song_processor.py``); what is
here waits on nothing: the answer refused before any engine run."""

from __future__ import annotations

from bandroom.studio import server as studio_server

from .authority_support import DEFAULT, SOUNDS, ask, install, start, studio, write
from .conftest import soundfont_file


def test_a_soundfont_lost_between_the_two_reads_of_one_answer_refuses_its_playback(empty, monkeypatch):
    monkeypatch.setattr("bandroom.engine._RUNS", {})  # no run of this performance kept from another test
    folder = install(empty)
    start(empty)
    ask(empty, "create_track", track="Lead", instrument=73)
    write(empty)
    decide = studio_server.performance

    def decided_then_replaced(ws, state):
        played = decide(ws, state)
        (folder / DEFAULT).write_bytes(soundfont_file([("Sea Flute" if p == 73 else name, p, b) for name, p, b in SOUNDS]))
        return played

    monkeypatch.setattr(studio_server, "performance", decided_then_replaced)
    song = studio(empty)  # the engine is not started: the soundfont is found changed as the run loads it
    assert song["held_unavailable"]["code"] == song["playback"]["unavailable"]["code"] == "SOUNDFONT_CHANGED"
    assert "schedule" not in song["playback"]
