"""Exchange through the tools on a disposable work. Read exported files with an independent SMF reader."""

import hashlib
import io
from pathlib import Path

import mido
import pytest

from bandroom.core.events import EventStore
from bandroom.engine import performance
from bandroom.export.smf import last_build
from .conftest import GOLDEN, call, error, payload, post, server_of, serving, tool
from .support import smf


def test_imported_notes_are_locked_editable_score_data_and_replay_without_the_copy(empty):
    source = smf(
        "00 FF03 03 536b79 00 FF51 03 07a120 00 FF58 04 04021808",
        "00 FF03 04 4c656164 00 B0 00 00 00 20 00 00 C0 49 00 90 40 5a 8360 80 40 25",
        "00 FF03 03 4b6974 00 B9 00 00 00 20 00 00 C9 00 78 99 24 50 78 89 24 40",
        ppq=120,
    )
    ws, store = empty["ws"], empty["store"]
    original = Path(ws.references_dir) / "external.mid"
    original.write_bytes(source)
    before = store.latest_revision()
    made = payload(tool(empty, "import_midi", {"path": "references/external.mid"}))
    assert made["revision"] == before + 1 and made["tracks"] == 2
    assert made["sha256"] == hashlib.sha256(source).hexdigest()
    copied = Path(ws.imports_dir) / made["file"]
    assert copied.read_bytes() == original.read_bytes() == source
    copied.unlink()
    assert EventStore.open(ws).state == store.state
    assert payload(tool(empty, "get_state", {"detail": "track", "track": "Kit"}))["drums"]
    edit = {"edits": [{"change": {"track": "Lead", "section": "A", "in": "notes", "position": "1:1:0"}, "set": {"velocity": 71}}]}
    assert error(tool(empty, "patch_midi", edit))["code"] == "NOT_OWNER"
    with serving(ws, store) as studio:
        status, _ = post(studio, "/api/track", {"track": store.state["tracks"]["Lead"]["id"], "owner": "ai.main"})
        assert status == 200
    payload(tool(empty, "patch_midi", edit))
    assert error(tool(empty, "delete_track", {"track": "Kit"}))["code"] == "NOT_OWNER"
    expected = mido.MidiFile(file=io.BytesIO(source))
    for args in ({"at_revision": made["revision"]}, {}):
        if not args:
            expected.tracks[1][4].velocity = 71
        saved = payload(tool(empty, "export_midi", args))
        actual = mido.MidiFile(saved["path"])
        assert (actual.type, actual.ticks_per_beat, actual.tracks) == (expected.type, expected.ticks_per_beat, expected.tracks)


def test_a_locked_work_allows_preview_but_no_import_or_published_copy(empty):
    ws, store = empty["ws"], empty["store"]
    path = Path(ws.references_dir) / "source.mid"
    data = (GOLDEN / "basic.mid").read_bytes()
    path.write_bytes(data)
    store.append("human", "work_lock_set", {"work_locked": True})
    before = store.state
    assert payload(tool(empty, "import_midi", {"path": str(path), "preview": True}))["tracks"]
    assert error(tool(empty, "import_midi", {"path": str(path)}))["code"] == "WORK_LOCKED"
    assert store.state == before and path.read_bytes() == data and not list(Path(ws.imports_dir).iterdir())


def bring(session, source, *, server=None):
    path = Path(session["ws"].references_dir) / "input.mid"
    path.write_bytes(source)
    return payload(call(server if server is not None else server_of(session), "import_midi", {"path": str(path)}))


def exported_bytes(session, **kwargs):
    return Path(payload(tool(session, "export_midi", kwargs))["path"]).read_bytes()


@pytest.mark.parametrize("source", sorted(GOLDEN.glob("*.mid")), ids=lambda path: path.stem)
def test_bandroom_midi_import_keeps_every_message(empty, source):
    bring(empty, source.read_bytes())
    actual = mido.MidiFile(file=io.BytesIO(exported_bytes(empty)))
    expected = mido.MidiFile(source)
    assert (actual.type, actual.ticks_per_beat, len(actual.tracks)) == (expected.type, expected.ticks_per_beat, len(expected.tracks))
    for a, b in zip(actual.tracks, expected.tracks):
        for i, (left, right) in enumerate(zip(a, b, strict=True)):
            assert left == right, (i, left, right)


def test_mixed_track_keeps_interleaving_and_allows_one_channel_to_be_exported(empty):
    source = smf("00 FF03 03 4d6978 00 FF58 04 04021808 00 FF51 03 07a120 "
                 "00 99 24 40 00 C0 2A 00 90 3C 62 00 B9 07 5A 00 B0 40 7F "
                 "01 A0 3C 60 01 D0 70 01 E0 00 41 01 89 24 40 00 80 3C 10 00 B0 40 00", fmt=0, ppq=960)
    made = bring(empty, source)
    assert made["tracks"] == 2
    before = mido.MidiFile(file=io.BytesIO(source))
    actual = mido.MidiFile(file=io.BytesIO(exported_bytes(empty, at_revision=made["revision"])))
    assert actual.type == 0 and actual.ticks_per_beat == 960 and actual.tracks == before.tracks
    listing = empty["store"].state["tracks"]
    melody, = [name for name, track in listing.items() if track["channel"] == 1]
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "transpose": 2}]}))
    selected = mido.MidiFile(file=io.BytesIO(exported_bytes(empty, tracks=[melody])))
    assert [m.note for m in selected.tracks[0] if m.type == "note_on"] == [62]
    assert all(m.is_meta or m.channel == 0 for m in selected.tracks[0])


def test_independent_patterns_play_in_order_and_export_locally(empty):
    source = smf("00 FF51 03 0f4240 00 FF58 04 03021808 00 90 3C 40 60 80 3C 40",
                 "00 90 3C 40 60 80 3C 40", fmt=2, ppq=96)
    bring(empty, source)
    built = last_build(empty["store"].state)
    assert [(m.tick, m.seconds) for m in built.schedule if m.data[0] == 0x90] == [(0, 0.0), (480, 1.0)]
    assert built.end == (960, 1.5)
    assert exported_bytes(empty) == source


def test_frame_clock_changes_preserve_absolute_times_and_fractional_positions(empty):
    # 25 frames/s * 40 ticks/frame. 1001 ms spans a tempo change at 501 ms.
    source = smf("00 FF51 03 07a120 8375 FF51 03 0f4240",
                 "01 90 30 40 8768 80 30 20", ppq=0xe728)
    bring(empty, source)
    built = last_build(empty["store"].state)
    assert [m.seconds for m in built.schedule if m.data[0] in (0x80, 0x90)] == [0.001, 1.001]
    assert exported_bytes(empty) == source


def test_packet_framing_and_opaque_data_survive_an_edit(empty, engine_not_run):
    source = smf("", "00 FF03 01 E9 00 FF21 01 02 00 FF20 01 01 00 FF05 01 FE "
                 "00 F0 02 41 00 03 F7 01 01 02 F7 02 7F F7 00 F7 02 F8 FC "
                 "01 FF60 03 FF 00 FE 00 81 37 40 01 91 39 5A")
    bring(empty, source)
    name, = empty["store"].state["tracks"]
    rows = performance(empty["ws"], empty["store"].state).rows()
    assert [row["delivery"] for row in rows if "delivery" in row] == [None, None, [240, 65, 0, 1, 127, 247], None]
    view = payload(tool(empty, "get_state", {"detail": "performed", "track": name, "bars": "1"}))
    assert [m[2]["packet"] for m in view["sent"]["messages"] if m[1] == "packet"] == ["start", "continue", "continue", "escape"]
    target, = [row[1] for row in view["written"]["items"] if row[2].get("meta") == 96]
    with serving(empty["ws"], empty["store"]) as studio:
        assert post(studio, "/api/track", {"track": empty["store"].state["tracks"][name]["id"], "owner": "ai.main"})[0] == 200
    payload(tool(empty, "patch_midi", {"edits": [{"change": target, "set": {"data": [255, 2, 254]}}]}))
    assert exported_bytes(empty) == source.replace(b"\xff\x00\xfe", b"\xff\x02\xfe")


def test_mixed_file_tracks_keep_ownership_meter_positions_lyrics_and_parameter_order(empty, engine_not_run):
    source = smf("00 FF03 04 54657374 00 FF51 03 07a120",
                 "00 FF03 03 447570 00 FF21 01 01 00 90 43 40 00 99 26 40 00 FF05 02 6c61 "
                 "01 B0 63 01 00 B0 62 20 00 B0 06 3C 00 B0 26 01 01 FF58 04 03032408 "
                 "02 89 26 40 01 FF51 03 09 27 c0 01 80 43 40",
                 "00 FF03 03 447570 00 FF21 01 01 00 B0 40 7F 03 B0 40 00", ppq=960)
    made = bring(empty, source)
    assert made["bar_count"] == 2 and made["tracks"] == 4
    state = empty["store"].state
    assert len({track["id"] for track in state["tracks"].values()}) == 4
    assert [t["file_track"] for t in state["tracks"].values()] == [1, 1, 1, 2]
    view = payload(tool(empty, "get_state", {"detail": "performed", "track": "Dup", "bars": "1-2"}))
    target, = [row[1] for row in view["written"]["items"] if row[1]["in"] == "parameters"]
    assert target["position"] == "1:1:1/2"
    with serving(empty["ws"], empty["store"]) as studio:
        assert post(studio, "/api/track", {"track": state["tracks"]["Dup"]["id"], "owner": "ai.main"})[0] == 200
    payload(tool(empty, "patch_midi", {"edits": [{"change": target, "set": {"value": 42.5}}]}))
    wanted = mido.MidiFile(file=io.BytesIO(source))
    wanted.tracks[1][7].value = 42
    wanted.tracks[1][8].value = 64
    actual = mido.MidiFile(file=io.BytesIO(exported_bytes(empty)))
    assert actual.tracks == wanted.tracks


def test_zero_time_and_non_musical_tracks_are_retained(empty):
    source = smf("00 FF51 03 000000", "00 FF03 00 00 FF01 03 616263", "00 FF03 00 00 C1 42 00 91 30 51 00 81 30 5a")
    bring(empty, source)
    assert exported_bytes(empty) == source


def test_added_simultaneous_part_reports_format_change_and_retains_pattern_timing(empty):
    source = smf("00 FF51 03 0f4240 00 FF58 04 03021808 00 90 3C 40 60 80 3C 40",
                 "00 90 3C 40 60 80 3C 40", fmt=2, ppq=96)
    bring(empty, source)
    payload(tool(empty, "create_track", {"track": "Bass", "instrument": 32}))
    saved = payload(tool(empty, "export_midi"))
    assert any("format 1" in warning and "format 2" in warning for warning in saved["warnings"])
    file = mido.MidiFile(saved["path"])
    assert file.type == 1 and file.length == 1.5


@pytest.mark.parametrize("fmt,selected", [(1, False), (2, False), (2, True)])
def test_tracks_created_before_sections_and_imported_groups_keep_their_own_ends(empty, engine_not_run, fmt, selected):
    payload(tool(empty, "create_track", {"track": "Lead", "instrument": 73}))
    music = ["00 FF59 02 0001 00 FF03 04 50616473 00 91 3e 40 60 81 3e 40", "00 FF03 04 5461696c 00 92 40 40 8268 82 40 40"]
    wanted = smf(*(["00 FF03 03 4d6170"] if fmt == 1 else []), *music, fmt=fmt)
    path = Path(empty["ws"].references_dir) / "arrangement.mid"
    path.write_bytes(smf("00 93 41 40 78 83 41 40", *music, fmt=2) if selected else wanted)
    made = payload(tool(empty, "import_midi", {"path": str(path), **({"tracks": [2, 3]} if selected else {})}))
    # The earlier track remains editable beyond the first imported track's end.
    last = payload(tool(empty, "get_state"))["sections"][-1]["section"]
    edit = payload(tool(empty, "write_clips", {"track": "Lead", "clips": [{"section": last, "kind": "notes",
        "notes": [{"position": "1:1:144", "pitch": 60, "duration": 48, "velocity": 75}]}]}))
    assert "track_ends_unmet" not in edit
    saved = payload(tool(empty, "export_midi"))
    assert any("format 1" in w and "format 2" in w for w in saved.get("warnings", [])) == (fmt == 2)
    file = mido.MidiFile(saved["path"])
    assert file.type == 1 and [part.name for part in file.tracks] == ["Map" if fmt == 1 else "", "Lead", "Pads", "Tail"]
    stop = 360 if fmt == 1 else 456
    assert [sum(m.time for m in part) for part in file.tracks[1:]] == [stop, 96, stop]
    sent = payload(tool(empty, "get_state", {"detail": "performed", "track": "Pads", "bars": "1" if fmt == 1 else "1-2"}))["sent"]
    assert sent["end"] == ("1:1:96" if fmt == 1 else "2:1:0")
    assert [pos for pos, kind, *_ in sent["messages"] if kind == "end_of_track"] == [sent["end"]]
    state = EventStore.open(empty["ws"]).state
    assert [m.tick for m in last_build(state).schedule if m.data[0] >> 4 == 9] == [0, stop - 360, stop - 216]
    assert exported_bytes(empty, at_revision=made["revision"], tracks=["Pads", "Tail"]) == wanted


def test_drop_frame_wrap_and_real_fractional_note_edits(empty):
    source = smf("", "01 90 34 50 8170 80 34 40", ppq=0xe350)
    made = bring(empty, source)
    name, = empty["store"].state["tracks"]
    view = payload(tool(empty, "get_state", {"detail": "clip", "track": name, "section": "A"}))
    note, = view["clip"]["notes"]
    assert note["position"] == "1:1:1001/2500"
    assert exported_bytes(empty, at_revision=made["revision"]) == source
    with serving(empty["ws"], empty["store"]) as studio:
        assert post(studio, "/api/track", {"track": empty["store"].state["tracks"][name]["id"], "owner": "ai.main"})[0] == 200
    payload(tool(empty, "patch_midi", {"edits": [{"change": {"track": name, "section": "A", "in": "notes", "position": note["position"]},
                                                  "set": {"duration": "1001/2500"}}]}))
    assert exported_bytes(empty) == source.replace(bytes.fromhex("8170 80 34 40 00"), bytes.fromhex("01 80 34 40 816f"))


def test_preview_counts_the_next_page_number_only_when_needed(empty):
    from .test_midi_read import vlq

    path = Path(empty["ws"].references_dir) / "preview.mid"

    def preview(name, *extra, first=1):
        title = name.encode()
        path.write_bytes(smf("", f"00 FF03 {vlq(len(title))} {title.hex()} 00 90 3c 50 60 80 3c 40", "00 91 3d 50 60 81 3d 40", *extra))
        reply = tool(empty, "import_midi", {"path": str(path), "preview": True, "first": first})
        return payload(reply), len(reply["content"][0]["text"].encode())

    # Fill the two-part reply exactly with a multibyte track name.
    _, size = preview("é")
    title = "é" + "A" * (2048 - size)
    full, size = preview(title)
    assert size == 2048 and "next" not in full and full["tracks"][0]["track"] == title
    third = "00 92 3e 50 60 82 3e 40"
    page, size = preview(title, third)
    assert size <= 2048 and page["next"] == 2 and page["tracks"] == full["tracks"][:1]
    rest, size = preview(title, third, first=page["next"])
    assert size <= 2048 and "next" not in rest and [p["number"] for p in rest["tracks"]] == [2, 3]


def test_preview_select_split_and_quantize_are_explicit(empty):
    path = Path(empty["ws"].references_dir) / "grid.mid"
    path.write_bytes(smf("00 FF51 03 0f4240 8f00 FF58 04 03021808", "00 FF03 01 41 01 90 3c 60 8f01 80 3c 40 01 90 3e 5a 38 80 3e 40",
                         "00 91 3d 40 40 81 3d 00"))
    prior = empty["store"].latest_revision()
    before = payload(tool(empty, "import_midi", {"path": str(path), "preview": True}))
    assert (before["tempo"], before["bar_count"], before["track_count"]) == (60, 2, 2)
    assert before["tracks"][0]["off_grid"] == 1 and before["tracks"][0]["range"] == [60, 62]
    assert empty["store"].latest_revision() == prior and not list(Path(empty["ws"].imports_dir).iterdir())
    args = {"path": str(path), "tracks": [1], "quantize": "16n", "sections": [{"name": "Start", "bars": 1}, {"name": "End", "bars": 1}]}
    made = payload(tool(empty, "import_midi", args))
    assert made["tracks"] == 1
    state = empty["store"].state
    assert state["structure"]["sections"]["End"]["time_sig"] == "3/4"
    assert [(name, row["clip"]["notes"][0]["position"]) for name, row in sorted(state["clips"]["A"].items())] == [("End", "1:1:0"), ("Start", "1:1:0")]
    assert state["clips"]["A"]["Start"]["clip"]["notes"][0]["duration"] == 1921
    assert [m.tick for m in last_build(state).schedule if m.data[0] == 0x90] == [0, 1920]


def test_overlay_compares_the_effective_meter_and_written_key_at_each_tick(empty, engine_not_run):
    from .authority_support import events

    # G before the file's first written key is outside the comparison. At bar 2 the opening supersedes both closing marks.
    source = smf("00 FF58 04 04021808 00 FF59 02 0100 8360 FF59 02 0000 8b20 FF58 04 03021808 00 FF59 02 0100",
                 "00 90 3c 50 8f00 80 3c 40")
    bring(empty, source)
    made = payload(tool(empty, "set_structure", {"sections": [{"name": "B", "bars": 1, "time_sig": "4/4", "key": "C"}], "order": ["A", "B"]}))
    path = Path(empty["ws"].references_dir) / "overlay.mid"

    def overlay(meter, key):
        path.write_bytes(smf(f"00 FF58 04 {meter} 8360 FF59 02 {key}", "00 91 3d 50 9e00 81 3d 40"))
        return tool(empty, "import_midi", {"path": str(path)})

    click = error(overlay("04021c08", "0000"))
    assert click["code"] == "IMPORT_CONFLICT" and "meter" in click["message"] and "key" not in click["message"]
    key = error(overlay("04021808", "0100"))
    assert key["code"] == "IMPORT_CONFLICT" and "key" in key["message"] and "meter" not in key["message"]
    assert empty["store"].latest_revision() == made["revision"]
    added = payload(overlay("04021808", "0000"))
    assert added["revision"] == made["revision"] + 1
    assert (Path(empty["ws"].imports_dir) / added["file"]).read_bytes() == path.read_bytes()
    assert EventStore.open(empty["ws"]).state == empty["store"].state
    before = events(exported_bytes(empty, at_revision=made["revision"]))
    saved = events(exported_bytes(empty))
    assert [(m.note, m.velocity) for _, m in saved if m.type == "note_on"] == [(60, 80), (61, 80)]
    for rows in (before, saved):
        assert [(tick, m.key) for tick, m in rows if m.type == "key_signature"] == [(0, "G"), (480, "C"), (1920, "G"), (1920, "C")]
    assert payload(tool(empty, "get_state", {"detail": "section", "section": "B"}))["key"] == "C"
    assert payload(tool(empty, "get_state", {"detail": "performed", "bars": "2"}))["bars"][0]["key"] == "C"


def test_matching_keys_do_not_replace_a_locked_raw_key_without_a_file_choice(empty):
    # The extended signature is on a locked track. Both the track and the file say C.
    bring(empty, smf("", "00 FF59 03 0000ee 00 90 3c 50 8f00 80 3c 40"))
    path = Path(empty["ws"].references_dir) / "overlay.mid"
    path.write_bytes(smf("00 FF59 02 0000", "00 91 3d 50 8f00 81 3d 40"))
    args = {"path": str(path)}
    assert error(tool(empty, "import_midi", {**args, "key": "file"}))["code"] == "NOT_OWNER"
    payload(tool(empty, "import_midi", args))
    assert bytes.fromhex("ff59 03 0000ee") in exported_bytes(empty)


def test_overlay_chooses_the_map_and_preserves_existing_ticks(empty):
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2}], "order": ["A"]}))
    payload(tool(empty, "create_track", {"track": "A", "instrument": 0}))
    payload(tool(empty, "write_clips", {"track": "A", "clips": [{"section": "A", "kind": "notes",
        "notes": [{"position": "2:1:0", "pitch": 56, "duration": "8n", "velocity": 64}]}]}))
    path = Path(empty["ws"].references_dir) / "overlay.mid"
    path.write_bytes(smf("00 FF51 03 0f4240 00 FF58 04 03021808", "00 FF03 01 41 8160 91 3d 40 8f00 81 3d 40"))
    args = {"path": str(path)}
    refused = error(tool(empty, "import_midi", args))
    assert refused["code"] == "IMPORT_CONFLICT" and "meter" in refused["message"] and "tempo" in refused["message"]
    assert not list(Path(empty["ws"].imports_dir).iterdir())
    made = payload(tool(empty, "import_midi", {**args, "tempo": "file", "meter": "file"}))
    state = empty["store"].state
    assert made["tracks"] == 1 and state["tracks"]["A 2"]["owner"] == "human"
    assert state["clips"]["A"]["A"]["clip"]["notes"][0]["position"] == "2:2:0"
    assert [(m.tick, m.seconds) for m in last_build(state).schedule if m.data[0] == 0x90] == [(1920, 4.0)]
    assert EventStore.open(empty["ws"]).state == state
    path.write_bytes(smf("", "9e01 91 3d 40 01 81 3d 40"))
    too_long = error(tool(empty, "import_midi", args))
    assert too_long["code"] == "IMPORT_LENGTH" and "4 bars" in too_long["message"]


def test_selected_part_keeps_shared_metadata_port_and_trailing_rest_after_deletion(empty):
    path = Path(empty["ws"].references_dir) / "mixed.mid"
    data = smf("40 FF01 01 78", "00 FF03 01 41 00 FF21 01 02 00 90 3c 40 00 91 3d 40 04 80 3c 40 00 81 3d 40")
    path.write_bytes(data[:-4] + bytes.fromhex("10 ff2f00"))
    bring(empty, path.read_bytes())
    tracks = empty["store"].state["tracks"]
    expected = smf("40 FF01 01 78", "00 FF03 01 41 00 FF21 01 02 00 91 3d 40 04 81 3d 40")
    expected = expected[:-4] + bytes.fromhex("10 ff2f00")
    assert exported_bytes(empty, tracks=["A 2"]) == expected
    with serving(empty["ws"], empty["store"]) as page:
        assert post(page, "/api/track", {"track": tracks["A"]["id"], "owner": "ai.main"})[0] == 200
    payload(tool(empty, "delete_track", {"track": "A"}))
    assert mido.MidiFile(file=io.BytesIO(last_build(empty["store"].state).data)).tracks == mido.MidiFile(file=io.BytesIO(expected)).tracks


def test_selecting_a_sibling_does_not_transfer_an_omitted_soundfont_declaration(empty):
    other = "00 FF04 09 412028422e73663229 00 B0 00 00 00 20 00 00 C0 28 "
    kept = "00 B1 00 00 00 20 00 00 C1 28 01 91 3c 40 78 81 3c 40"
    bring(empty, smf("", other + kept))
    name, = [n for n, track in empty["store"].state["tracks"].items() if track["channel"] == 2]
    assert exported_bytes(empty, tracks=[name]) == smf("", kept)


def test_resource_name_is_used_or_reported_without_substitution(empty):
    path = Path(empty["ws"].references_dir) / "resource.mid"
    path.write_bytes(smf("", "00 FF04 09 412028422e73663229 00 B0 00 00 00 20 00 00 C0 02 00 90 3c 40 10 80 3c 00"))
    made = bring(empty, path.read_bytes())
    assert made["warnings"]
    played = performance(empty["ws"], empty["store"].state)
    missing, = played.lacking
    assert missing["soundfont"] == "B.sf2" and "B.sf2" in missing["message"] and not played.banks
    assert exported_bytes(empty) == path.read_bytes()


def test_imported_gs_part_data_can_be_read_changed_and_copied(empty, engine_not_run):
    source = smf("", "00 F0 0a 41 10 42 12 40 11 1d 30 62 f7 00 90 3c 40 78 80 3c 40")
    bring(empty, source)
    name, = empty["store"].state["tracks"]
    read = payload(tool(empty, "get_state", {"detail": "performed", "bars": "1", "track": name}))
    target, = [item[1] for item in read["written"]["items"] if item[1]["in"] == "system_exclusive"]
    with serving(empty["ws"], empty["store"]) as page:
        assert post(page, "/api/track", {"track": empty["store"].state["tracks"][name]["id"], "owner": "ai.main"})[0] == 200
    payload(tool(empty, "patch_midi", {"edits": [{"change": target, "set": {"data": [65, 16, 66, 18, 64, 17, 29, 60, 86]}},
                                                   {"copy": target, "to": {"section": "A", "position": "1:1:60"}}]}))
    actual = mido.MidiFile(file=io.BytesIO(exported_bytes(empty)))
    messages = [tuple(m.data) for m in actual.tracks[1] if m.type == "sysex"]
    assert messages == [(65, 16, 66, 18, 64, 17, 29, 60, 86), (65, 16, 66, 18, 64, 17, 29, 48, 98)]
    assert all(sum(data[4:]) % 128 == 0 for data in messages)


def test_new_marks_follow_the_pattern_local_clock_after_reordering(empty):
    source = smf("00 90 3c 60 60 80 3c 40", "00 91 40 40 60 81 40 20", fmt=2, ppq=96)
    bring(empty, source)
    payload(tool(empty, "set_structure", {"sections": [{"name": "Pattern 2", "bpm": 60, "time_sig": "3/4", "key": "Am", "marker": "new"}],
                                          "order": ["Pattern 2", "Pattern 1"]}))
    payload(tool(empty, "set_song_info", {"bpm": 80}))
    file = mido.MidiFile(file=io.BytesIO(exported_bytes(empty)))
    assert file.type == 2 and file.ticks_per_beat == 96
    first, second = file.tracks
    assert [(m.type, m.time) for m in first[:4]] == [(kind, 0) for kind in ("time_signature", "key_signature", "set_tempo", "marker")]
    assert first[2].tempo == 1_000_000 and first[4].channel == 1
    assert second[0].tempo == 750_000 and second[1].channel == 0
    assert last_build(empty["store"].state).end == (960, 1.75)


def test_partial_bars_and_fractional_tempo_edit_reach_the_pattern_and_performance(empty):
    source = smf("00 FF58 04 04021808 01 FF58 04 03021808 01 FF51 03 07a120", "00 90 3c 60 04 80 3c 20", ppq=960)
    bring(empty, source)
    section = payload(tool(empty, "get_state", {"detail": "section", "section": "A"}))
    assert section["partial_bars"] == [[1, "1/2"]]
    assert section["file_stop"] == [2, "3/2"]
    payload(tool(empty, "patch_midi", {"edits": [{"change": {"section": "A", "position": "2:1:1/2", "in": "tempo_map"}, "set": {"bpm": 60}}]}))
    assert last_build(empty["store"].state).end == (2, 3/960)
    assert exported_bytes(empty) == source.replace(bytes.fromhex("07a120"), bytes.fromhex("0f4240"))


def test_import_preserves_the_song_map_and_overlays_each_sequence_at_quarter_positions(empty):
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 1}], "order": ["A"]}))
    payload(tool(empty, "set_song_info", {"bpm": 90}))
    path = Path(empty["ws"].references_dir) / "overlay.mid"
    path.write_bytes(smf("00 FF51 03 0f4240 00 90 3c 40 60 80 3c 40", "00 91 3d 40 60 81 3d 40", fmt=2, ppq=96))
    args = {"path": str(path), "tempo": "song", "meter": "song"}
    payload(tool(empty, "import_midi", args))
    assert [(m.tick, m.seconds) for m in last_build(empty["store"].state).schedule if m.data[0] == 0x91] == [(480, 0.666667)]
    payload(tool(empty, "import_midi", {**args, "tempo": "file"}))
    assert [(m.tick, m.seconds) for m in last_build(empty["store"].state).schedule if m.data[0] == 0x81] == [(960, 1.5)] * 2


def test_bad_source_and_publication_failure_keep_the_work_unchanged(empty, monkeypatch):
    from bandroom import host

    ws, store = empty["ws"], empty["store"]
    before = store.latest_revision()
    path = Path(ws.references_dir) / "input.mid"
    args = {"path": str(path)}
    path.write_bytes(b"invalid")
    assert error(tool(empty, "import_midi", args))["code"] == "BAD_MIDI"
    assert not list(Path(ws.imports_dir).iterdir())

    def cannot_link(src, target):
        raise PermissionError("private detail")

    path.write_bytes(smf("", "00 90 3c 40 01 80 3c 00"))
    monkeypatch.setattr(host, "link", cannot_link)
    refused = error(tool(empty, "import_midi", args))
    assert refused["code"] == "IMPORT_FAILED" and "private detail" not in str(refused)
    assert store.latest_revision() == before and not list(Path(ws.imports_dir).iterdir())


def test_editing_an_imported_meter_keeps_its_source_and_respects_a_shorter_bar(empty):
    source = smf("", "00 FF58 04 04021808 00 90 3c 40 82 60 FF58 04 05021c08 01 80 3c 00")
    bring(empty, source)
    read = {"detail": "section", "section": "A"}
    changes = payload(tool(empty, "get_state", read))["time_sig_changes"]
    changes[0]["time_sig"] = "6/8"
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "time_sig_changes": changes}]}))
    assert exported_bytes(empty) == source.replace(bytes.fromhex("05021c08"), bytes.fromhex("06031c08"))
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "time_sig": "1/32"}]}))
    after = payload(tool(empty, "get_state", read))
    assert "partial_bars" not in after and after["file_stop"] == [2, 1]
    assert last_build(empty["store"].state).end[0] == 61


def test_editing_another_part_cannot_give_the_same_file_track_a_second_end(empty):
    bring(empty, smf("78 FF01 01 61", "00 90 3c 40 00 91 3d 40 04 80 3c 40 00 81 3d 40"))
    track = next(name for name, row in empty["store"].state["tracks"].items() if row["channel"] == 2)
    with serving(empty["ws"], empty["store"]) as page:
        assert post(page, "/api/track", {"track": empty["store"].state["tracks"][track]["id"], "owner": "ai.main"})[0] == 200
    end = {"section": "A", "bar": 1, "tick": 6}
    assert error(tool(empty, "set_track", {"track": track, "track_end": end}))["code"] == "BAD_TRACK_END"
    assert error(tool(empty, "set_track", {"track": track, "texts": [{**end, "text": "past"}]}))["code"] == "BAD_TRACK_END"


def test_failed_bank_install_reports_the_retained_copy_and_commit_uncertainty_is_separate(empty, monkeypatch):
    from bandroom import host
    from .support import chunk, soundfont_file

    ws, store = empty["ws"], empty["store"]
    before = store.latest_revision()
    path = Path(ws.references_dir) / "file.rmi"
    bank = soundfont_file([("Tone", 40, 0)])
    info = chunk(b"LIST", b"INFO" + chunk(b"DBNK", bytes(2)))
    path.write_bytes(chunk(b"RIFF", b"RMID" + chunk(b"data", smf("", "00 90 3c 40 01 80 3c 40")) + info + bank))
    link, script = host.link, host.Db.script

    def refuse_bank(source, target):
        if target.suffix == ".sf2":
            raise PermissionError("fixture detail")
        link(source, target)

    with monkeypatch.context() as patch:
        patch.setattr(host, "link", refuse_bank)
        failed = error(tool(empty, "import_midi", {"path": str(path)}))
    original, = Path(ws.imports_dir).iterdir()
    assert failed["code"] == "IMPORT_FAILED" and original.name in failed["message"]
    assert original.read_bytes() == path.read_bytes() and store.latest_revision() == before
    assert not list((Path(ws.resources_dir) / "imported").iterdir())

    def lose_commit_reply(db, sql):
        script(db, sql)
        if sql == "COMMIT":
            raise host.DbError(None, "fixture detail")

    with monkeypatch.context() as patch:
        patch.setattr(host.Db, "script", lose_commit_reply)
        uncertain = error(tool(empty, "import_midi", {"path": str(path)}))
    assert uncertain["code"] == "IMPORT_UNCONFIRMED" and "fixture detail" not in str(uncertain)
    entry = payload(tool(empty, "get_history"))["changes"][0]
    assert entry["revision"] == before + 1 and entry["type"] == "midi_imported"
    assert entry["target"] in uncertain["message"] and (Path(ws.imports_dir) / entry["target"]).read_bytes() == path.read_bytes()
    kept, = (Path(ws.resources_dir) / "imported").iterdir()
    assert kept.name in uncertain["message"] and kept.read_bytes() == bank


def test_extended_header_and_opaque_chunks_keep_their_locations_across_an_edit(empty):
    data = smf("", "00 90 30 40 10 80 30 40")
    extra = b"Xtra" + bytes.fromhex("00000003 ff00fe")
    input_file = data[:7] + b"\x08" + data[8:14] + b"\x11\x22" + data[14:26] + extra + data[26:] + extra
    bring(empty, input_file)
    uid = empty["store"].state["tracks"]["Track 2"]["id"]
    with serving(empty["ws"], empty["store"]) as page:
        assert post(page, "/api/track", {"track": uid, "owner": "ai.main"})[0] == 200
    target = {"track": "Track 2", "section": "A", "in": "notes", "position": "1:1:0"}
    payload(tool(empty, "patch_midi", {"edits": [{"change": target, "set": {"velocity": 65}}]}))
    assert exported_bytes(empty) == input_file.replace(bytes.fromhex("90 30 40"), bytes.fromhex("90 30 41"))


REOPENED = "Reopened.bandroom"


def reopen_midi(session, data):
    # Selection belongs to the connection. Keep it through confirmation, import and subsequent tool reads.
    server = server_of(session)
    payload(call(server, "create_work", {"file": REOPENED}))
    opened = payload(call(server, "open_work", {"file": REOPENED}))["work"]
    summary = payload(call(server, "get_state"))
    assert (summary["file"], summary["work"]) == (REOPENED, opened["id"])
    return server, bring(session, data, server=server)


def reopened_build(session):
    # Independent replay must name the same file, since it has no MCP connection.
    with EventStore.open(session["ws"], file=REOPENED) as store:
        return last_build(store.state)


@pytest.mark.parametrize("overlay", [False, True])
def test_select_edit_export_and_reopen_leave_out_unselected_tracks(empty, overlay):
    if overlay:
        payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 1}], "order": ["A"]}))
    path = Path(empty["ws"].references_dir) / "parts.mid"
    marks = "00 FF58 04 03021808 00 FF59 02 0001 "
    source = smf("00 FF03 03 4d6170 00 FF51 03 0f4240 00 FF58 04 04021808", marks + "00 90 3c 40 05 FF51 03 07a120 9e00 80 3c 40",
                 marks + "00 91 3e 40 05 FF51 03 07a120 5b 81 3e 40", marks + "00 92 40 40 05 FF51 03 07a120 5b 82 40 40")
    path.write_bytes(source)
    rows = payload(tool(empty, "import_midi", {"path": str(path), "preview": True}))["tracks"]
    number, = [row["number"] for row in rows if row["channel"] == 2]
    made = payload(tool(empty, "import_midi", {"path": str(path), "tempo": "file", "meter": "file", "tracks": [number]}))
    assert made["tracks"] == 1 and (Path(empty["ws"].imports_dir) / made["file"]).read_bytes() == source
    (name, track), = empty["store"].state["tracks"].items()
    assert track["file_track"] == 1
    with serving(empty["ws"], empty["store"]) as page:
        assert post(page, "/api/track", {"track": track["id"], "owner": "ai.main"})[0] == 200
    target = {"track": name, "section": "A", "in": "notes", "position": "1:1:0"}
    edit = payload(tool(empty, "patch_midi", {"edits": [{"change": target, "set": {"velocity": 75}}]}))
    data = exported_bytes(empty)
    assert exported_bytes(empty, at_revision=edit["revision"], tracks=[name]) == data
    midi = mido.MidiFile(file=io.BytesIO(data))
    assert len(midi.tracks) == 2 and midi.type == 1
    assert [(i, m.tempo) for i, part in enumerate(midi.tracks) for m in part if m.type == "set_tempo"] == [(0, 1000000), (0, 500000)]
    assert [(i, m.numerator) for i, part in enumerate(midi.tracks) for m in part if m.type == "time_signature"] == [(0, 3)]
    assert {m.key for part in midi.tracks for m in part if m.type == "key_signature"} == {"Am"}
    assert [(m.channel, m.note, m.velocity) for part in midi.tracks for m in part if m.type == "note_on"] == [(1, 62, 75)]
    assert sum(m.time for m in midi.tracks[1]) == 96
    server, imported = reopen_midi(empty, data)
    assert imported["tracks"] == 1
    summary = payload(call(server, "get_state"))
    assert (summary["bpm"], summary["time_sig"], summary["key"]) == (60, "3/4", "Am")


def test_export_selection_uses_the_common_map_in_file_order(empty):
    source = smf("00 FF03 03 4d6170 00 FF51 03 0f4240", "00 FF58 04 04021808 00 90 3c 60 78 80 3c 40",
                 "00 FF51 03 07a120 00 FF58 04 03021808 00 91 3d 40 78 81 3d 40")
    made = bring(empty, source)
    assert exported_bytes(empty) == source
    data = exported_bytes(empty, at_revision=made["revision"], tracks=["Track 2"])
    file = mido.MidiFile(file=io.BytesIO(data))
    assert len(file.tracks) == 2 and [m.tempo for m in file.tracks[0] if m.type == "set_tempo"] == [500000]
    server, imported = reopen_midi(empty, data)
    assert imported["tracks"] == 1
    summary = payload(call(server, "get_state"))
    assert (summary["bpm"], summary["time_sig"]) == (120, "3/4")


def test_explicitly_selected_metadata_track_survives_reopening(empty):
    path = Path(empty["ws"].references_dir) / "text.mid"
    path.write_bytes(smf("", "00 FF03 03 4d6170 10 FF01 02 4869", "00 90 3c 40 60 80 3c 40"))
    payload(tool(empty, "import_midi", {"path": str(path), "tracks": [1]}))
    data = exported_bytes(empty)
    file = mido.MidiFile(file=io.BytesIO(data))
    assert len(file.tracks) == 2 and file.tracks[1].name == "Map"
    assert [(m.time, m.text) for m in file.tracks[1] if m.type == "text"] == [(16, "Hi")]
    _, imported = reopen_midi(empty, data)
    assert imported["tracks"] == 1


def test_full_overlay_keeps_repeated_occurrences_and_explicit_metadata(empty):
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2}], "order": ["A"]}))
    path = Path(empty["ws"].references_dir) / "parts.mid"
    marks = "00 FF59 02 0001 00 FF51 03 07a120 "
    path.write_bytes(smf("00 FF03 03 4d6170", *(marks + f"00 9{i} 3c 40 60 8{i} 3c 40" for i in range(2))))
    made = payload(tool(empty, "import_midi", {"path": str(path), "tempo": "file", "meter": "song"}))
    assert made["tracks"] == 3
    payload(tool(empty, "create_track", {"track": "Later", "instrument": 40}))
    midi = mido.MidiFile(file=io.BytesIO(exported_bytes(empty)))
    assert [m.tempo for m in midi.tracks[0] if m.type == "set_tempo"] == [500000, 500000]
    assert len(midi.tracks) == 5 and midi.tracks[1].name == "Map" and midi.tracks[-1].name == "Later"
    for channel, part in enumerate(midi.tracks[2:-1]):
        assert part[0].key == "Am" and part[1].channel == channel


def test_a_long_omitted_channel_does_not_lengthen_a_selected_part(empty):
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 1}], "order": ["A"]}))
    path = Path(empty["ws"].references_dir) / "mixed.mid"
    path.write_bytes(smf("00 FF58 04 03021808 00 FF58 04 04021808 00 90 3c 60 00 91 3d 40 "
                         "78 80 3c 40 00 90 3d 50 00 80 3d 31 9e00 81 3d 40", fmt=0))
    made = payload(tool(empty, "import_midi", {"path": str(path), "tracks": [1], "tempo": "song", "meter": "song"}))
    assert made["tracks"] == 1
    midi = mido.MidiFile(file=io.BytesIO(exported_bytes(empty)))
    assert len(midi.tracks) == 2 and sum(m.time for m in midi.tracks[1]) == 120
    assert [(m.note, m.velocity) for m in midi.tracks[1] if m.type == "note_off"] == [(60, 64), (61, 49)]


@pytest.mark.parametrize("choice,expected", [("song", "Am"), ("file", "C")])
def test_overlay_requires_a_choice_for_an_explicit_conflicting_key(empty, choice, expected):
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 1}], "order": ["A"]}))
    assert payload(tool(empty, "get_state"))["key"] == "Am"
    path = Path(empty["ws"].references_dir) / "key.mid"
    path.write_bytes(smf("00 FF59 02 0000", "00 90 3c 60 60 80 3c 40"))
    args = {"path": str(path), "tempo": "song", "meter": "song"}
    revision = empty["store"].latest_revision()
    why = error(tool(empty, "import_midi", args))
    assert why["code"] == "IMPORT_CONFLICT" and "Am" in why["message"] and "key" in why["message"]
    assert revision == empty["store"].latest_revision()
    payload(tool(empty, "import_midi", {**args, "key": choice}))
    assert payload(tool(empty, "get_state"))["key"] == expected
    file = mido.MidiFile(file=io.BytesIO(exported_bytes(empty)))
    assert [m.key for track in file.tracks for m in track if m.type == "key_signature"] == [expected]


def test_later_song_marks_stay_at_their_ticks_when_a_shorter_file_redraws_bars(empty):
    payload(tool(empty, "set_structure", {"sections": [
        {"name": "A", "bars": 4, "tempo_map": [{"bar": 2, "bpm": 90}, {"bar": 3, "bpm": 87}],
         "time_sig_changes": [{"bar": 3, "time_sig": "5/4"}], "key_changes": [{"bar": 3, "key": "G"}]},
        {"name": "B", "bars": 1, "time_sig": "6/8", "bpm": 70}], "order": ["A", "B"]}))
    path = Path(empty["ws"].references_dir) / "partial.mid"
    path.write_bytes(smf("00 FF51 03 0f4240 00 FF58 04 03021808 00 FF59 02 0000", "00 90 3c 60 8f00 80 3c 40"))
    payload(tool(empty, "import_midi", {"path": str(path), "tempo": "file", "meter": "file", "key": "file"}))
    file = mido.MidiFile(file=io.BytesIO(exported_bytes(empty)))
    time = 0
    observed = []
    for message in file.tracks[0]:
        time += message.time
        if message.type == "time_signature":
            observed.append((time, message.numerator, message.denominator))
        if message.type == "set_tempo":
            observed.append((time, round(60_000_000 / message.tempo)))
        if message.type == "key_signature":
            observed.append((time, message.key))
    assert observed == [(0, 60), (0, 3, 4), (0, "C"), (1920, 90), (3840, 5, 4), (3840, "G"), (3840, 87),
                        (8640, 6, 8), (8640, 70)]
    assert EventStore.open(empty["ws"]).state == empty["store"].state


@pytest.mark.parametrize("when", ["import", "extend", "shorten_first"])
def test_extending_a_file_completes_only_its_final_bar_and_keeps_the_actual_end(empty, when):
    from bandroom.core.layout import song_layout

    path = Path(empty["ws"].references_dir) / "short.mid"
    source = smf("8360 FF58 04 04021808", "00 90 3c 40 8f00 80 3c 40 00 FF60 01 45")
    path.write_bytes(source)
    sections = [{"name": "A", "bars": 3}]
    payload(tool(empty, "import_midi", {"path": str(path), **({"sections": sections} if when == "import" else {})}))
    if when == "shorten_first":
        payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 1}]}))
    if when != "import":
        payload(tool(empty, "set_structure", {"sections": sections}))
    assert [bar.start for bar in song_layout(empty["store"].state).bars] == [0, 480, 2400]
    assert exported_bytes(empty) == source


def test_appending_a_section_after_a_short_file_keeps_the_new_music_on_the_downbeat(empty):
    bring(empty, smf("", "00 90 3c 40 8b20 80 3c 40"))
    payload(tool(empty, "set_structure", {"sections": [{"name": "B", "bars": 1}], "order": ["A", "B"]}))
    payload(tool(empty, "create_track", {"track": "Later", "instrument": 40}))
    payload(tool(empty, "write_clips", {"track": "Later", "clips": [{"section": "B", "kind": "notes",
        "notes": [{"position": "1:1:0", "pitch": 64, "duration": 120, "velocity": 75}]}]}))
    data = exported_bytes(empty)
    file = mido.MidiFile(file=io.BytesIO(data))
    assert sum(m.time for m in file.tracks[1]) == 1440
    assert next(m.time for m in file.tracks[2] if m.type == "note_on") == 1920
    reopen_midi(empty, data)
    assert [m.tick for m in reopened_build(empty).schedule if m.data[0] >> 4 == 9] == [0, 1920]


def test_check_distinguishes_undelivered_data_from_joined_packets(empty):
    from bandroom.core.checks import midi_checks
    from bandroom.errors import BandroomError

    source = smf("", "00 F0 02 41 00 03 F7 01 01 02 F7 02 7F F7 00 F7 03 90 3c 40 01 F0 09 41 10 42 12 40 00 7f 00 41")
    bring(empty, source)
    checked = midi_checks(empty["store"].state, BandroomError("ENGINE_FAILED", "No engine run"), ())
    found = checked["findings"]["undelivered"]["found"]
    assert [(row["at"], row["why"]) for row in found] == [("1:1:5", "unsupported escape"), ("2:1:0", "incomplete system exclusive")]
    assert exported_bytes(empty) == source


def test_preview_reports_only_bank_bytes_written_on_a_partial_program_selection(empty):
    path = Path(empty["ws"].references_dir) / "partial.mid"
    path.write_bytes(smf("", "00 B0 00 08 00 C0 19 00 90 3c 40 60 80 3c 40", "00 C1 19 00 91 3c 40 60 81 3c 40"))
    first, second = payload(tool(empty, "import_midi", {"path": str(path), "preview": True}))["tracks"]
    assert first["instrument"] == {"program": 25, "bank": 8, "bank_lsb": None, "drums": False}
    assert second["instrument"] == {**first["instrument"], "bank": None}
    payload(tool(empty, "import_midi", {"path": str(path)}))
    written = payload(tool(empty, "get_state", {"detail": "track", "track": "Track 2"}))
    assert written["instrument_name"] == "Program 25" and written["bank"] == 8 and not written["instrument_at_start"]
    assert exported_bytes(empty) == path.read_bytes()


def test_fractional_overlay_boundary_keeps_the_original_ramp_after_the_file(empty):
    from fractions import Fraction
    from bandroom.core.layout import song_layout
    from bandroom.export.tempo import tempo_points

    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 4, "bpm": 95,
        "tempo_map": [{"bar": 3, "bpm": 85, "ramp": True}, {"bar": 4, "bpm": 110}]}], "order": ["A"]}))
    path = Path(empty["ws"].references_dir) / "ramp.mid"
    path.write_bytes(smf("00 FF51 03 07a120", "00 90 3c 60 8f01 80 3c 40", ppq=960))
    payload(tool(empty, "import_midi", {"path": str(path), "tempo": "file", "meter": "song"}))
    state = EventStore.open(empty["ws"]).state
    points = tempo_points(state, song_layout(state))
    # The old ramp loses 10 BPM over 32 steps. At the join the eighth step still holds.
    assert points[:3] == [(0, 120), (Fraction(1921, 2), 92.5), (1080, 95 - 90 / 32)]
    assert points[-2:] == [(3840, 85), (5760, 110)]
    assert mido.MidiFile(file=io.BytesIO(exported_bytes(empty))).ticks_per_beat == 960


def test_overlay_compares_written_keys_and_leaves_closing_changes_outside_the_passage(empty):
    # Written C sounds in D. Importing D as written would transpose it again, so this needs a choice.
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2, "key": "C", "transpose": 2}], "order": ["A"]}))
    path = Path(empty["ws"].references_dir) / "key.mid"
    path.write_bytes(smf("00 FF59 02 0200 00 90 3c 60 60 80 3c 40 00 FF59 02 0000 00 FF51 03 07a120"))
    args = {"path": str(path), "tempo": "song", "meter": "song"}
    assert error(tool(empty, "import_midi", args))["code"] == "IMPORT_CONFLICT"
    payload(tool(empty, "import_midi", {**args, "key": "song"}))
    assert payload(tool(empty, "get_state"))["key"] == "D"
    file = mido.MidiFile(file=io.BytesIO(exported_bytes(empty)))
    assert [m.key for track in file.tracks for m in track if m.type == "key_signature"] == ["D"]
    assert [m.tempo for track in file.tracks for m in track if m.type == "set_tempo"] == [625000]


@pytest.mark.parametrize("when", ["import", "extend"])
def test_only_the_extended_pattern_completes_its_last_bar(empty, when):
    from bandroom.core.layout import song_layout

    source = smf("00 90 3c 40 8b20 80 3c 40", "00 FF51 03 0f4240 00 91 3d 40 8b20 81 3d 40",
                 "00 92 3e 40 8b20 82 3e 40", fmt=2)
    path = Path(empty["ws"].references_dir) / "short.mid"
    path.write_bytes(source)
    sections = [{"name": f"Pattern {n}", "bars": 2 if n == 2 else 1} for n in range(1, 4)]
    payload(tool(empty, "import_midi", {"path": str(path), **({"sections": sections} if when == "import" else {})}))
    if when == "extend":
        assert [bar.ticks for bar in song_layout(empty["store"].state).bars] == [1440] * 3
        payload(tool(empty, "set_structure", {"sections": [sections[1]]}))
    state = EventStore.open(empty["ws"]).state
    assert [bar.ticks for bar in song_layout(state).bars] == [1440, 1920, 1920, 1440]
    assert [m.tick for m in last_build(state).schedule if m.data[0] >> 4 == 9] == [0, 1440, 5280]
    assert exported_bytes(empty) == source
    if when == "extend":
        with serving(empty["ws"], empty["store"]) as page:
            assert post(page, "/api/track", {"track": state["tracks"]["Track 2"]["id"], "owner": "ai.main"})[0] == 200
        changed = payload(tool(empty, "set_track", {"track": "Track 2", "unset": ["track_end"]}))
        data = exported_bytes(empty, at_revision=changed["revision"])
        file = mido.MidiFile(file=io.BytesIO(data))
        assert [sum(m.time for m in part) for part in file.tracks] == [1440, 3840, 1440]
        reopen_midi(empty, data)
        assert [m.tick for m in reopened_build(empty).schedule if m.data[0] >> 4 == 9] == [0, 1440, 5280]


def test_a_later_patterns_mix_belongs_at_its_own_opening(empty):
    bring(empty, smf("00 90 3c 40 60 80 3c 40", "00 90 3e 50 60 80 3e 40", fmt=2, ppq=96))
    second = empty["store"].state["tracks"]["Track 2"]["id"]
    with serving(empty["ws"], empty["store"]) as page:
        status, _ = post(page, "/api/mix", {"tracks": {str(second): {"volume": 40}}})
        assert status == 200
    built = last_build(empty["store"].state)
    assert [(e.tick, e.origin) for e in built.schedule if e.data == bytes([0xB0, 7, 40])] == [(480, second)]
    assert next(s.before for s in built.setups if s.origin == second) == next(i for i, m in enumerate(built.schedule) if m.origin == second)
    midi = mido.MidiFile(file=io.BytesIO(exported_bytes(empty)))
    assert midi.type == 2 and midi.tracks[1][0] == mido.Message("control_change", control=7, value=40)
    payload(tool(empty, "set_structure", {"order": ["Pattern 2", "Pattern 1"]}))
    assert last_build(empty["store"].state).schedule[0].data == bytes([0xB0, 7, 40])


def test_raw_channel_events_count_in_allocation_sharing_and_export(empty):
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 1}], "order": ["A"]}))
    payload(tool(empty, "create_track", {"track": "Lead", "instrument": 0, "channel": 1}))
    entries = [{"channel": 2, "note_on": 60, "velocity": 90}, {"channel": 2, "note_off": 60, "velocity": 64, "beat": 2},
               {"channel": 3, "controller": 64, "value": 127}, {"channel": 4, "channel_message": "program_change", "data": [17]},
               {"port": 2, "packet": "escape", "data": [248]}]
    payload(tool(empty, "set_track", {"track": "Lead", "file_events": [{"section": "A", "bar": 1, **e} for e in entries]}))
    payload(tool(empty, "create_track", {"track": "Free", "instrument": 40}))
    payload(tool(empty, "create_track", {"track": "Shared", "instrument": 40, "channel": 2}))
    assert payload(tool(empty, "get_state", {"detail": "track", "track": "Free"}))["channel"] == 5
    lead = payload(tool(empty, "get_state", {"detail": "track", "track": "Lead"}))
    assert lead["other_channels"] == [{"port": 1, "channel": n} for n in (2, 3, 4)]
    assert lead["shares_channel"] == {"port 1 channel 2": ["Shared"]}
    assert "port 1 channel 2" in payload(tool(empty, "export_midi", {"tracks": ["Shared"]}))["warnings"][0]


@pytest.mark.parametrize("order,seconds", [(-1, 4.4), (1, 6.0)])
def test_raw_tempo_and_a_named_jump_use_the_order_in_the_file(empty, order, seconds):
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2, "bpm": 120, "tempo_map": [{"bar": 2, "bpm": 100}]}], "order": ["A"]}))
    payload(tool(empty, "set_song_info", {"file_events": [{"section": "A", "bar": 2, "tick_order": order, "meta": 81, "data": [15, 66, 64]}]}))
    data = exported_bytes(empty)
    assert mido.MidiFile(file=io.BytesIO(data)).length == pytest.approx(seconds)
    assert last_build(empty["store"].state).end == (3840, seconds)
    server, _ = reopen_midi(empty, data)
    assert payload(call(server, "get_state"))["seconds"] == seconds


def test_extended_tempo_event_preserves_its_extra_byte_and_governs_the_clock(empty):
    source = smf("00 FF51 03 07a120 60 FF51 04 0f4240ee", "00 90 3c 40 8140 80 3c 40", ppq=96)
    bring(empty, source)
    assert exported_bytes(empty) == source
    assert last_build(empty["store"].state).end == (960, 1.5)


@pytest.mark.parametrize("delta,first_ticks", [("8300", 1920), ("60", 480)])
def test_closing_map_events_govern_the_extension_of_a_sequence(empty, delta, first_ticks, engine_not_run):
    source = smf(f"00 FF58 04 04021808 00 FF59 02 0000 {delta} FF58 04 03021808 00 FF59 02 0100 00 FF51 03 0f4240",
                 f"00 90 3c 40 {delta} 80 3c 40", ppq=96)
    made = bring(empty, source)
    assert exported_bytes(empty, at_revision=made["revision"]) == source
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 3}]}))
    payload(tool(empty, "set_song_info", {"unset": ["track_end"]}))
    data = exported_bytes(empty)
    file = mido.MidiFile(file=io.BytesIO(data))
    assert [message.key for message in file.tracks[0] if message.type == "key_signature"] == ["C", "G"]
    second = payload(tool(empty, "get_state", {"detail": "performed", "bars": "2"}))["bars"][0]
    assert (second["key"], second["time_sig"], second["tempo"]) == ("G", "3/4", 60)
    end = (first_ticks + 2 * 1440, first_ticks / 960 + 6)
    assert last_build(empty["store"].state).end == end
    assert file.length == pytest.approx(end[1])
    server, _ = reopen_midi(empty, data)
    assert payload(call(server, "get_state"))["bar_count"] == 3
    assert reopened_build(empty).end == end


def test_file_choice_replaces_only_raw_tempo_within_the_overlay_and_respects_locks(empty):
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2, "bpm": 120}], "order": ["A"]}))
    payload(tool(empty, "create_track", {"track": "Keys", "instrument": 0}))
    slow = {"section": "A", "bar": 1, "meta": 81, "data": [15, 66, 64]}
    payload(tool(empty, "set_song_info", {"file_events": [slow]}))
    # This raw message precedes the named opening at the same tick.
    assert last_build(empty["store"].state).end == (3840, 4.0)
    assert mido.MidiFile(file=io.BytesIO(exported_bytes(empty))).length == 4.0
    late = {**slow, "bar": 2}
    payload(tool(empty, "set_track", {"track": "Keys", "file_events": [{**slow, "beat": 2}, late]}))
    path = Path(empty["ws"].references_dir) / "overlay.mid"
    path.write_bytes(smf("00 FF51 03 07a120", "00 91 3c 40 8f00 81 3c 40"))
    args = {"path": str(path), "tempo": "file"}
    with serving(empty["ws"], empty["store"]) as page:
        track = empty["store"].state["tracks"]["Keys"]["id"]
        assert post(page, "/api/track", {"track": track, "owner": "human"})[0] == 200
        assert error(tool(empty, "import_midi", args))["code"] == "NOT_OWNER"
        assert post(page, "/api/track", {"track": track, "owner": "ai.main"})[0] == 200
    made = payload(tool(empty, "import_midi", args))
    assert payload(tool(empty, "get_state", {"detail": "track", "track": "Keys"}))["file_events"] == [late]
    assert "file_events" not in payload(tool(empty, "get_state", {"detail": "song"}))
    state = EventStore.open(empty["ws"]).state
    assert last_build(state).end == (3840, 6.0)
    selected = exported_bytes(empty, at_revision=made["revision"], tracks=["Track 2"])
    midi = mido.MidiFile(file=io.BytesIO(selected))
    assert [m.tempo for m in midi.tracks[0] if m.type == "set_tempo"] == [500000, 1000000]


@pytest.mark.parametrize("following", ["authored", "copy", "pattern"])
def test_a_section_opening_follows_the_previous_sections_closing_map(empty, engine_not_run, following):
    opening = "00 FF58 04 04021808 00 FF59 02 0000 00 FF51 03 07a120"
    first = opening + " 60 FF58 04 03021808 00 FF59 02 0100 00 FF51 03 0f4240"
    notes = "00 90 3c 40 60 80 3c 40"
    if following == "pattern":
        source = smf(first, opening + " " + notes, fmt=2, ppq=96)
        path = Path(empty["ws"].references_dir) / "patterns.mid"
        path.write_bytes(source)
        made = payload(tool(empty, "import_midi", {"path": str(path), "sections": [{"name": name, "bars": 1} for name in ("A", "B")]}))
        # Both rows end a source sequence. The first one's closing meter stays there at its original tick.
        assert exported_bytes(empty, at_revision=made["revision"]) == source
    else:
        bring(empty, smf(first, notes, ppq=96))
        section = {"copy_of": "A", "copy_tracks": []} if following == "copy" else {"bars": 1, "time_sig": "4/4", "bpm": 120, "key": "C"}
        payload(tool(empty, "set_structure", {"sections": [{"name": "B", **section}], "order": ["A", "B"]}))
    payload(tool(empty, "create_track", {"track": "New", "instrument": 40}))
    # Joining the map must not change an unrelated part's explicit order for its two note endpoints.
    made = payload(tool(empty, "write_clips", {"track": "New", "clips": [
        {"section": "A", "kind": "notes", "notes": [{"position": "1:1:0", "pitch": 70, "duration": 480, "end_tick_order": 5}]},
        {"section": "B", "kind": "notes", "notes": [{"position": "1:1:0", "pitch": 72, "duration": 120, "tick_order": -1}]}]}))
    seconds = 2.5 if following == "authored" else 1.0
    assert last_build(empty["store"].state).end[1] == seconds
    whole = exported_bytes(empty)
    selected = exported_bytes(empty, at_revision=made["revision"], tracks=["New"])
    for data in (whole, selected):
        file = mido.MidiFile(file=io.BytesIO(data))
        assert file.type == 1 and file.length == seconds
        assert [e.note for e in file.tracks[-1] if e.type in ("note_on", "note_off")] == [70, 72, 70, 72]
        tick, changes = 0, []
        for message in file.tracks[0]:
            tick += message.time
            if tick == 96 and message.type in ("time_signature", "key_signature", "set_tempo"):
                changes.append((message.type, message.bytes()[3:]))
        earlier = [("time_signature", [3, 2, 24, 8]), ("key_signature", [1, 0]), ("set_tempo", [15, 66, 64])]
        later = [("time_signature", [4, 2, 24, 8]), ("key_signature", [0, 0]), ("set_tempo", [7, 161, 32])]
        assert changes == (earlier + later if data is whole else later)
    server, _ = reopen_midi(empty, whole)
    bar = payload(call(server, "get_state", {"detail": "performed", "bars": "2"}))["bars"][0]
    assert (bar["time_sig"], bar["key"], bar["tempo"]) == ("4/4", "C", 120)


def test_rebar_keeps_an_explicit_closing_meter_even_when_it_matches_the_new_meter(empty):
    source = smf("00 FF58 04 04021808 8220 FF58 04 03021808", "00 90 3c 40 8220 80 3c 40", ppq=96)
    bring(empty, source)
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "time_sig": "3/4"}],
                                          "time_sig_resolution": [{"section": "A", "choice": "rebar"}]}))
    assert exported_bytes(empty) == source.replace(bytes.fromhex("04021808"), bytes.fromhex("03021808"))


def test_a_selected_patterns_final_meter_governs_added_bars(empty):
    source = smf("00 90 3c 40 60 80 3c 40 00 FF58 04 03021808", "00 90 3e 60 60 80 3e 40", fmt=2, ppq=96)
    path = Path(empty["ws"].references_dir) / "selected.mid"
    path.write_bytes(source)
    payload(tool(empty, "import_midi", {"path": str(path), "tracks": [1],
                                         "sections": [{"name": "A", "bars": 1}]}))
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 2}]}))
    assert last_build(empty["store"].state).end == (480 + 1440, 2.0)
    assert exported_bytes(empty) == smf("00 90 3c 40 60 80 3c 40 00 FF58 04 03021808", fmt=2, ppq=96)


@pytest.mark.parametrize("split", [False, True])
def test_all_closing_meters_precede_the_next_opening_on_their_original_tracks(empty, engine_not_run, split):
    # The two 3/4 declarations have different metronome clicks. Only the last sets the grid.
    first = "00 FF58 04 04021808 00 FF51 03 07a120 60 FF58 04 03021c08"
    second = "FF58 04 03021808 00 FF59 02 0100"
    source = smf(first if split else first + " 00 " + second, "60 " + second if split else "", ppq=96)
    made = bring(empty, source)
    assert exported_bytes(empty, at_revision=made["revision"]) == source
    payload(tool(empty, "set_structure", {"sections": [{"name": "B", "bars": 1, "time_sig": "4/4", "key": "C", "bpm": 120}],
                                          "order": ["A", "B"]}))
    added = payload(tool(empty, "create_track", {"track": "New", "instrument": 40}))

    def at_join(data):
        for number, part in enumerate(mido.MidiFile(file=io.BytesIO(data)).tracks):
            tick = 0
            for event in part:
                tick += event.time
                if tick == 96 and event.type in ("time_signature", "key_signature", "set_tempo"):
                    yield number, event.type, event.bytes()[3:]

    whole = exported_bytes(empty)
    events = list(at_join(whole))
    last = 1 if split else 0
    assert [(n, data) for n, kind, data in events if kind == "time_signature"] == [
        (0, [3, 2, 28, 8]), (last, [3, 2, 24, 8]), (last, [4, 2, 24, 8])]
    assert [(n, data) for n, kind, data in events if kind == "key_signature"] == [(last, [1, 0]), (last, [0, 0])]
    assert [n for n, kind, _ in events if kind == "set_tempo"] == [0]
    selected = exported_bytes(empty, at_revision=added["revision"], tracks=["New"])
    assert [(n, data) for n, kind, data in at_join(selected) if kind == "time_signature"] == [(0, [4, 2, 24, 8])]
    server, _ = reopen_midi(empty, whole)
    bar = payload(call(server, "get_state", {"detail": "performed", "bars": "2"}))["bars"][0]
    assert (bar["time_sig"], bar["key"], bar["tempo"]) == ("4/4", "C", 120)


def test_selected_format_zero_keeps_the_old_final_events_in_order_before_new_maps(empty, engine_not_run):
    source = smf("00 FF51 03 07a120 00 FF59 02 0000 00 90 3c 40 8300 80 3c 40 "
                 "00 FF01 01 6f 00 FF60 02 aabb 00 FF59 02 0100 00 FF51 04 0f4240ee", fmt=0, ppq=96)
    bring(empty, source)
    payload(tool(empty, "set_structure", {"sections": [{"name": "B", "bars": 1, "bpm": 100, "key": "D"}], "order": ["A", "B"]}))
    made = payload(tool(empty, "set_song_info", {"unset": ["track_end"]}))
    data = exported_bytes(empty, tracks=["Track 1"], at_revision=made["revision"])
    assert exported_bytes(empty) == data
    file = mido.MidiFile(file=io.BytesIO(data))
    assert file.type == 0 and file.length == pytest.approx(4.4)
    assert bytes.fromhex("8300 80 3c 40 00 FF01 01 6f 00 FF60 02 aabb 00 FF59 02 0100 00 FF51 04 0f4240ee") in data
    assert [e.type for e in file.tracks[0][-4:]] == ["key_signature", "set_tempo", "marker", "end_of_track"]
    server, _ = reopen_midi(empty, data)
    second = payload(call(server, "get_state", {"detail": "performed", "bars": "2"}))["bars"][0]
    assert (second["tempo"], second["key"]) == (100, "D")


def test_copied_map_order_uses_the_original_file_track_before_its_local_order(empty, engine_not_run):
    # At the opening the later track wins, even though its local orders are lower. The copy joins
    # earlier closing declarations, so both openings have to be written together for each kind.
    source = smf("00 FF03 01 41 00 FF01 01 61 00 FF01 01 62 00 FF51 03 0f4240 00 FF59 02 0100 00 FF58 04 03021808 "
                 "8300 FF01 01 63 00 FF51 03 0f4240",
                 "00 FF51 03 07a120 00 FF59 02 0000 00 FF58 04 04021808 00 90 40 60 8300 80 40 40 "
                 "00 FF51 03 0927c0 00 FF59 02 0200 00 FF58 04 02021808", ppq=96)
    bring(empty, source)
    with serving(empty["ws"], empty["store"]) as page:
        track, = empty["store"].state["tracks"].values()
        assert post(page, "/api/track", {"track": track["id"], "owner": "ai.main"})[0] == 200
    payload(tool(empty, "set_structure", {"sections": [{"name": "B", "copy_of": "A"}], "order": ["A", "B"]}))
    built = last_build(empty["store"].state)
    assert built.end == (3840, 4.0)
    data = exported_bytes(empty)
    midi = mido.MidiFile(file=io.BytesIO(data))
    assert midi.length == 4.0
    join = []
    for part in midi.tracks:
        tick = 0
        for event in part:
            tick += event.time
            if tick == 384:
                join.append(event)
    assert [e.text for e in join if e.type == "text"] == ["c", "a", "b"]
    assert [e.type for e in join if not e.is_meta] == ["note_off", "note_on"]
    assert [e.tempo for e in join if e.type == "set_tempo"] == [1000000, 600000, 1000000, 500000]
    assert [e.key for e in join if e.type == "key_signature"] == ["D", "G", "C"]
    assert [e.numerator for e in join if e.type == "time_signature"] == [2, 3, 4]
    server, _ = reopen_midi(empty, data)
    bar = payload(call(server, "get_state", {"detail": "performed", "bars": "2"}))["bars"][0]
    assert (bar["time_sig"], bar["tempo"], bar["key"]) == ("4/4", 120, "C")


@pytest.mark.parametrize("note", [False, True])
def test_a_held_bend_follows_the_new_range_even_where_tempo_maps_meet(empty, note):
    bring(empty, smf("00 FF51 03 07a120 00 90 3c 50 8300 80 3c 40 00 FF51 03 0f4240", fmt=0, ppq=96))
    with serving(empty["ws"], empty["store"]) as page:
        track, = empty["store"].state["tracks"].values()
        assert post(page, "/api/track", {"track": track["id"], "owner": "ai.main"})[0] == 200
    payload(tool(empty, "set_structure", {"sections": [{"name": "B", "bars": 1, "bpm": 100}], "order": ["A", "B"]}))
    payload(tool(empty, "set_song_info", {"unset": ["track_end"]}))
    entry = {"section": "B", "bar": 1, "settings": {"bend_range": 4}}
    payload(tool(empty, "set_track", {"track": "Track 1", "system_exclusive": [entry]}))
    clips = [{"section": "A", "kind": "notes", "notes": [], "bend": [{"points": [["1:1:0", 1]]}]}]
    if note:
        clips.append({"section": "B", "kind": "notes", "notes": [{"position": "1:1:0", "pitch": 62, "duration": 120, "velocity": 90}]})
    payload(tool(empty, "write_clips", {"track": "Track 1", "clips": clips}))
    # The six range controls precede the same semitone at a quarter of the wheel, with or without a note to start.
    expected = bytes.fromhex("b06500 b06400 b00604 b02600 b0657f b0647f e00050" + (" 903e5a" if note else ""))
    schedule = last_build(empty["store"].state).schedule
    midi = mido.MidiFile(file=io.BytesIO(exported_bytes(empty)))
    assert [e.tempo for e in midi.tracks[0] if e.type == "set_tempo"] == [500000, 1000000, 600000]
    tick, sent = 0, bytearray()
    for event in midi.tracks[0]:
        tick += event.time
        if tick == 384 and not event.is_meta:
            sent.extend(event.bytes())
    assert sent == expected
    assert b"".join(e.data for e in schedule if e.tick == 1920 and e.data[0] != 0xff) == expected


def test_transcription_origin_maps_each_endpoint_using_the_work_tempo(empty):
    # At 90 BPM the last beat takes 666667 us. Source times .25 and .75 s straddle the jump to 120 BPM.
    source = smf("00 FF51 03 07a120 00 FF58 04 03021808 00 FF59 02 0300",
                 "00 C2 03 6e 92 40 5a 815c 82 40 25", ppq=220)
    ws, store = empty["ws"], empty["store"]
    path = Path(ws.references_dir) / "draft.mid"
    path.write_bytes(source)
    args = {"path": str(path), "transcription_origin": "1:4:0"}
    assert error(tool(empty, "import_midi", args))["code"] == "BAD_ARGUMENT"
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 1, "bpm": 90}, {"name": "B", "bars": 1, "bpm": 120}],
                                           "order": ["A", "B"]}))
    before = store.state
    for extra in ({"tempo": "file"}, {"meter": "file"}, {"key": "file"}, {"sections": []}, {"quantize": "16n"}):
        assert error(tool(empty, "import_midi", {**args, **extra}))["code"] == "BAD_ARGUMENT"
    assert error(tool(empty, "import_midi", {**args, "transcription_origin": "2:4:0"}))["code"] == "IMPORT_LENGTH"
    assert store.state == before
    got = payload(tool(empty, "import_midi", args))
    assert "whole score tick" in got["warnings"][0] and got["owner"] == "human"
    assert path.read_bytes() == source == (Path(ws.imports_dir) / got["file"]).read_bytes()
    state = EventStore.open(ws).state
    assert state["structure"] == before["structure"] and state["song"] == before["song"]
    midi = mido.MidiFile(file=io.BytesIO(exported_bytes(empty)))
    assert midi.ticks_per_beat == 480
    assert [(m.type, m.time) for m in midi.tracks[-1]] == [
        ("program_change", 1440), ("note_on", 180), ("note_off", 380), ("end_of_track", 0)]
    assert midi.tracks[-1][2].velocity == 37


def test_transcription_keeps_merged_source_order_and_checks_the_converted_end(empty):
    # One tick in a 220 PPQ file at 120 BPM is about .545 song ticks at 30 BPM.
    # Both note edges round to tick 1. A later program change must stay after the release.
    source = smf("00 FF51 03 07a120", "01 90 3c 55 01 80 3c 00 00 c0 17", ppq=220)
    path = Path(empty["ws"].references_dir) / "input.mid"
    args = {"path": str(path), "transcription_origin": "1:1:0"}
    payload(tool(empty, "set_structure", {"sections": [{"name": "A", "bars": 1, "bpm": 30}], "order": ["A"]}))
    # A long rest after the last note fits the destination only after elapsed-time placement.
    file = mido.MidiFile(file=io.BytesIO(source))
    file.tracks[1][-1].time = 3600
    file.save(path)
    assert error(tool(empty, "import_midi", args))["code"] == "IMPORT_LENGTH"
    file.tracks[1][-1].time = 2198
    file.save(path)
    got = payload(tool(empty, "import_midi", args))
    assert any("zero ticks" in warning for warning in got["warnings"])
    midi = mido.MidiFile(file=io.BytesIO(exported_bytes(empty)))
    assert [(m.type, m.time) for m in midi.tracks[-1]] == [
        ("note_on", 1), ("note_off", 0), ("program_change", 0), ("end_of_track", 1199)]
