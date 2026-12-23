"""What the synthesizer holds of a curve whose later point lies past where the song now ends, read from the engine:
the lane the studio draws. What is written and exported of the same song is the pytest test of
``tests/test_curve_tempo_graph.py`` (a stored meter change dating both targets past the end)."""

from __future__ import annotations

from .harness import Q, ask, install, project, start, studio, write


async def check_a_curve_cut_at_the_song_end_is_held_on_its_way_to_the_target_past_it():
    async with project() as empty:
        await install(empty)
        await start(empty, 4, bpm=120, time_sig_changes=[{"bar": 3, "time_sig": "3/4"}])
        await ask(empty, "set_structure", occurrence_settings=[{"occurrence": {"last": "A"}, "tempo_map": [{"bar": 4, "bpm": 54, "ramp": True}]}])
        await ask(empty, "create_track", track="Lead", instrument="Violin")
        await write(empty, notes=[{"position": "1:1:0", "pitch": 60, "duration": 12 * Q}],
                    controllers=[{"controller": "expression", "points": [["4:1:0", 106], ["1:1:0", 40]]}])
        await ask(empty, "set_structure", sections=[{"name": "A", "bars": 2}])
        lane = next(c for c in (await studio(empty))["tracks"][0]["lanes"] if c["name"] == "expression")  # as the synthesizer holds it
        # 40 to 106 over the eleven quarters to bar 4 (two 4/4 bars, one 3/4): 52 two quarters in
        assert [value for tick, value in lane["points"] if tick <= 2 * Q][-1] == 52
