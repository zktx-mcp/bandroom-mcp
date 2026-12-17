"""The synthesizer engine is one file, the vendored build, for the page and the server, and what it held at each
dispatched tick is what the studio and the AI's reads show."""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

import pytest

from .authority_reads import at, bar, lane
from .authority_support import BAR, Q, ask, events, install, play, start, studio, track_row, write
from .conftest import new_occurrences
from .midi_view import song_bytes

PACKAGE = Path(__file__).parents[1] / "bandroom"
CORE = PACKAGE / "studio/static/vendor/spessasynth_core"


def test_the_audio_processor_does_not_ship_another_engine():
    # This public static method also survives minification in the bundled processor.
    definition = re.compile(rb"static\s+getSampleSoundBankFile\s*\(")
    copies = {p for p in PACKAGE.rglob("*") if p.suffix in {".js", ".cjs", ".mjs"} and definition.search(p.read_bytes())}
    assert copies == {CORE / "index.js"}


def test_engine_is_the_changed_build_its_notice_names():
    # SHA-256 of the two JavaScript modules: index.js as Bandroom changed and built it from spessasynth_core 4.4.16
    # (the release's was b243c2f52da92614142b1e10441c1f6d4ebd83ea85b1c472e382d81fc6446a62), the runtime as released.
    # The vendor notice names the changed file by the same digest.
    notice = (CORE.parent / "README.md").read_text(encoding="utf-8")
    for name, digest in {
        "index.js": "26753e012374e52498969857dd3bc3dd87efc4a0db121b28c5f265569cf28576",
        "rolldown-runtime-D8jQpDG7.js": "a83931411698d3bbecc61f7d68f11b1653219778388942ccee581b460e5417ba",
    }.items():
        assert hashlib.sha256((CORE / name).read_bytes()).hexdigest() == digest
    assert "26753e012374e52498969857dd3bc3dd87efc4a0db121b28c5f265569cf28576" in notice


def test_a_curve_without_notes_still_has_distinct_ticks_in_one_audio_block(empty):
    install(empty)
    start(empty, 3, bpm=120)
    ask(empty, "create_track", track="Lead", instrument=73)
    write(empty, notes=[], controllers=[{"controller": "expression", "shape": "step", "points": [
        ["1:1:0", 40], ["2:1:0", 100], ["2:1:1", 20], ["3:1:0", 105],
    ]}])
    states = play(empty)
    # At 48 kHz and 120 BPM these ticks are 50 frames apart.
    assert [states[t]["cc"][11] for t in (0, BAR, BAR + 1)] == [40, 100, 20]
    assert states[2 * BAR]["cc"][11] == 105
    for reader in (studio, lambda s: bar(s, 2)):
        view = reader(empty)
        line = lane(view, "expression")
        for tick in (BAR, BAR + 1):
            assert at(line, tick) == states[tick]["cc"][11]
    assert at(lane(bar(empty, 3), "expression"), 2 * BAR) == states[2 * BAR]["cc"][11]


@pytest.mark.parametrize("reader", ["studio", "performed"])
def test_the_pedal_lift_and_the_silent_last_bar_are_observed(empty, reader):
    install(empty)
    ask(empty, "set_structure", sections=[{"name": "A", "bars": 3}, {"name": "B", "bars": 1}],
        occurrences=new_occurrences("A", "B"))
    ask(empty, "create_track", track="Lead", instrument=0)
    write(empty, notes=[{"position": "3:1:0", "pitch": 60, "duration": "1n"}])
    end = 3 * BAR  # the last note and its automatic pedal end here; bar 4 is the song's too, and silent
    sent = events(song_bytes(empty), "Lead")
    assert any(t == end and m.type == "control_change" and m.control == 64 and m.value == 0 for t, m in sent)
    states = play(empty)
    # every message at the pedal's tick is held there, and the song goes on to its End of Track
    assert max(states) == 4 * BAR and states[end]["cc"][64] == 0
    view = studio(empty) if reader == "studio" else bar(empty, 4)
    assert at(lane(view, "sustain"), end) == states[end]["cc"][64]
    if reader == "studio":  # the export added the pedal and no clip writes one: the lane says so
        assert next(c for c in track_row(view)["lanes"] if c["name"] == "sustain").get("automatic") is True


def test_pressure_bend_pedal_reset_and_system_reads_are_what_the_engine_held(empty):
    install(empty)
    start(empty, 3, bpm=120)
    ask(empty, "create_track", track="Lead", instrument=0)  # a piano: the automatic pedal plays under its notes
    ask(empty, "set_song_info", system_exclusive=[{"bar": 2, "message": "gm_on"}])
    ask(empty, "set_track", track="Lead", mode_messages=[{"bar": 3, "message": "reset_all_controllers"}])
    write(empty, notes=[{"position": f"{n}:1:0", "pitch": 60, "duration": "2n"} for n in (1, 2, 3)],
          pressure={"shape": "step", "points": [["1:1:0", 30], ["1:3:0", 90]]},
          bend={"shape": "step", "points": [["1:1:0", 0], ["2:1:0", 1.5]]})
    states = play(empty)
    ticks = sorted(states)
    view = studio(empty)
    bend = [(t, round((states[t]["pitch_wheel"] - 8192) / 8192 * states[t]["bend_range"], 3)) for t in ticks]
    for name, expected in (("pressure", [(t, states[t]["pressure"]) for t in ticks]), ("bend", bend),
                           ("sustain", [(t, states[t]["cc"][64]) for t in ticks])):
        line = lane(view, name)
        assert [at(line, t) for t in ticks] == [value for _, value in expected], name
    assert {at(lane(view, "pressure"), t) for t in (0, 2 * Q)} == {30, 90}  # the reads move where the curve moves
    assert at(lane(view, "bend"), 2 * BAR - 1) == 1.5 and at(lane(view, "bend"), 2 * BAR) == 0  # the reset returns it to rest
    assert {value for _, value in lane(view, "sustain")} == {0, 127}  # the automatic pedal goes down and up
    assert all(at(view["systems"], t) == states[t]["system"] for t in ticks)
    assert [system for _, system in view["systems"]] == ["gs", "gm"]  # the engine starts in GS; the message moves it
    assert bar(empty, 2)["synthesizer"]["system"] == states[BAR]["system"] == "gm"


def test_the_studio_shows_every_held_value_the_performed_read_gives(empty):
    # A drum's level set once and held all song, beside an expression that moves, and the master volume lowered in bar 3:
    # the studio and the performed read show one set of values, of the track and of the song, each as a lane; one that
    # never changes has its one point.
    install(empty)
    start(empty, 3, bpm=120)
    ask(empty, "set_song_info", system_exclusive=[{"bar": 3, "data": [127, 127, 4, 1, 0, 64]}])  # master volume
    ask(empty, "create_track", track="Drums", instrument="drums")
    write(empty, track="Drums", notes=[{"position": f"{n}:1:0", "pitch": 42, "duration": "8n"} for n in (1, 2, 3)],
          parameters=[{"nrpn": [26, 42], "points": [["1:1:0", 90]]}],
          controllers=[{"controller": "expression", "shape": "step", "points": [["1:1:0", 100], ["2:1:0", 60]]}])
    view = studio(empty)
    lanes = {c["name"]: c["points"] for c in track_row(view, "Drums")["lanes"]}
    assert lanes["drum 42 level"] == [[0, 90]] and len(lanes["expression"]) == 2
    first = bar(empty, 1)  # the first bar read gives every value
    part, = first["tracks"]["Drums"]["parts"].values()  # of the one part that receives the track's channel
    assert lanes.keys() == part.keys() - {"sound"}
    song = {c["name"]: c["points"] for c in view["synthesizer"]["lanes"]}
    assert len(song["master volume"]) == 2 and len(song["gsReverb level"]) == 1
    assert song.keys() == first["synthesizer"].keys()
