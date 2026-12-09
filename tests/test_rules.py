import pytest

from bandroom.errors import BandroomError

from .conftest import build_song

NOTE = {"position": "1:1:0", "pitch": "C4", "duration": "4n"}


def rejected(store, author, type_, payload) -> BandroomError:
    before = store.latest_revision()
    with pytest.raises(BandroomError) as exc:
        store.append(author, type_, payload)
    assert store.latest_revision() == before, "a rejected event must not be recorded"
    return exc.value


def add_player(store, agent_id="ai.second"):
    store.append("human", "library_added", {"item_id": agent_id, "kind": "agent", "body": {"app": "another-app", "invoke": "direct", "role": "player"}})


def test_unknown_author(store):
    assert rejected(store, "ai.ghost", "structure_set", {"sections": [{"name": "A", "bars": 4}]}).code == "UNKNOWN_AGENT"


def test_only_main_or_human_sets_the_structure(store):
    add_player(store)
    err = rejected(store, "ai.second", "structure_set", {"sections": [{"name": "A", "bars": 4}]})
    assert err.code == "NOT_MAIN" and err.hint


def test_only_the_owner_writes_clips(store):
    build_song(store)
    add_player(store)
    err = rejected(store, "ai.second", "clips_written", {"track": "Piano", "clips": [{"section": "A", "kind": "notes", "notes": [NOTE]}]})
    assert err.code == "NOT_OWNER"
    assert "ai.main" in err.hint


def test_missing_library_item(store):
    err = rejected(store, "ai.main", "track_created", {"track": "Keys", "instrument": "keys.rhodes"})
    assert err.code == "LIBRARY_MISSING" and "General MIDI" in err.hint


def test_library_versions_are_pinned_at_write_time(store):
    build_song(store)
    store.append("human", "library_added", {"item_id": "keys.piano", "kind": "instrument", "body": {"program": 1}})
    assert store.state["tracks"]["Piano"]["instrument"] == "keys.piano@1"
    appended = store.append("ai.main", "track_created", {"track": "Piano2", "instrument": "keys.piano"})
    assert appended.payload["instrument"] == "keys.piano@2"


def test_library_kind_cannot_change(store):
    store.append("human", "library_added", {"item_id": "keys.piano", "kind": "instrument", "body": {"program": 0}})
    assert rejected(store, "human", "library_added", {"item_id": "keys.piano", "kind": "motif", "body": {}}).code == "LIBRARY_KIND"


def test_only_one_main(store):
    err = rejected(store, "human", "library_added", {"item_id": "ai.other", "kind": "agent", "body": {"app": "another-app", "invoke": "direct", "role": "main"}})
    assert err.code == "MAIN_EXISTS"


def test_compile_errors_point_at_the_note(store):
    build_song(store)
    err = rejected(
        store,
        "ai.main",
        "clips_written",
        {"track": "Piano", "clips": [{"section": "A", "kind": "notes", "notes": [NOTE, {"position": "2:4:0", "pitch": "C4", "duration": "2n"}]}]},
    )
    assert err.code == "COMPILE_ERROR"
    assert err.where == "Piano@A.notes[1]"
    assert err.hint


def test_unsupported_clip_kinds(store):
    build_song(store)
    err = rejected(store, "ai.main", "clips_written", {"track": "Piano", "clips": [{"section": "A", "kind": "comp"}]})
    assert err.code == "UNSUPPORTED_CLIP_KIND"


def test_unknown_section(store):
    build_song(store)
    err = rejected(store, "ai.main", "clips_written", {"track": "Piano", "clips": [{"section": "C", "kind": "notes", "notes": [NOTE]}]})
    assert err.code == "SECTION_MISSING"


def test_repeated_sections_must_share_a_length(store):
    err = rejected(store, "ai.main", "structure_set", {"sections": [{"name": "A", "bars": 4}, {"name": "A", "bars": 2}]})
    assert err.code == "BAD_SECTION"


def test_structure_change_cannot_break_existing_clips(store):
    build_song(store)
    store.append("ai.main", "clips_written", {"track": "Piano", "clips": [{"section": "A", "kind": "notes", "notes": [{"position": "2:1:0", "pitch": "C4", "duration": "4n"}]}]})
    # Removing section B would orphan the Drums clip.
    assert rejected(store, "ai.main", "structure_set", {"sections": [{"name": "A", "bars": 2}]}).code == "STRUCTURE_CONFLICT"
    # Shrinking A to one bar would cut off the Piano note in bar 2.
    err = rejected(store, "ai.main", "structure_set", {"sections": [{"name": "A", "bars": 1}, {"name": "B", "bars": 1}]})
    assert err.code == "STRUCTURE_CONFLICT" and err.where == "Piano@A.notes[0]"
    store.append("ai.main", "structure_set", {"sections": [{"name": "A", "bars": 4}, {"name": "B", "bars": 2}]})


def test_clips_replace_by_track_and_section(store):
    build_song(store)
    store.append("ai.main", "clips_written", {"track": "Piano", "clips": [{"section": "B", "kind": "notes", "notes": [NOTE]}]})
    store.append("ai.main", "clips_written", {"track": "Piano", "clips": [{"section": "A", "kind": "notes", "notes": [NOTE, NOTE]}]})
    clips = store.state["clips"]["Piano"]
    assert set(clips) == {"A", "B"}
    assert len(clips["A"]["clip"]["notes"]) == 2


def test_project_is_created_once(store):
    payload = {"title": "x", "key": "C", "bpm": 100, "time_sig": "4/4", "template": None}
    assert rejected(store, "human", "project_created", payload).code == "PROJECT_EXISTS"


@pytest.mark.parametrize(
    ("field", "value", "code"),
    [("key", "H", "BAD_KEY"), ("bpm", 5, "BAD_TEMPO"), ("time_sig", "4/3", "BAD_TIME_SIG")],
)
def test_project_fields_are_validated(tmp_path, field, value, code):
    from bandroom.core.events import EventStore

    s = EventStore.open(tmp_path / "p.db")
    payload = {"title": "x", "key": "C", "bpm": 100, "time_sig": "4/4", "template": None, field: value}
    with pytest.raises(BandroomError) as exc:
        s.append("human", "project_created", payload)
    assert exc.value.code == code
    s.close()


def test_every_declared_library_kind_is_accepted(store):
    from bandroom.core.rules import LIBRARY_KINDS

    assert set(LIBRARY_KINDS) == {"instrument", "groove", "rhythm", "voicing", "bassline", "motif", "progression", "agent"}
    for kind in LIBRARY_KINDS:
        if kind in ("instrument", "agent"):
            continue  # these two have their own body rules, covered above and below
        appended = store.append("human", "library_added", {"item_id": f"{kind}.one", "kind": kind, "body": {"any": "shape"}, "description": "kept as given"})
        assert appended.target == f"{kind}.one@1"
        assert store.state["library"][f"{kind}.one"]["versions"]["1"]["body"] == {"any": "shape"}
    assert rejected(store, "human", "library_added", {"item_id": "x.one", "kind": "sample", "body": {}}).code == "BAD_KIND"


def test_an_instrument_may_carry_its_range_and_soundfont(store):
    body = {"program": 40, "range": ["G3", "A7"], "soundfont": "strings/Solo Violin.sf2"}
    store.append("human", "library_added", {"item_id": "strings.violin", "kind": "instrument", "body": body})
    assert store.state["library"]["strings.violin"]["versions"]["1"]["body"] == body
    for bad in ({"program": 40, "range": ["A7", "G3"]}, {"program": 40, "range": ["G3"]}, {"program": 40, "tuning": 440}, {"program": 40, "soundfont": "../x.sf2"}, {"program": 40, "soundfont": "x.wav"}, {"program": 40, "soundfont": "/x.sf2"}):
        assert rejected(store, "human", "library_added", {"item_id": "strings.viola", "kind": "instrument", "body": bad}).code in ("BAD_PAYLOAD", "BAD_PITCH")


def test_every_declared_way_to_reach_a_agent_is_accepted(store):
    from bandroom.core.rules import INVOKE_METHODS

    assert set(INVOKE_METHODS) == {"direct", "computer_use", "manual"}
    for n, invoke in enumerate(INVOKE_METHODS):
        store.append("human", "library_added", {"item_id": f"ai.p{n}", "kind": "agent", "body": {"app": "another-app", "invoke": invoke, "role": "player"}})
    assert rejected(store, "human", "library_added", {"item_id": "ai.px", "kind": "agent", "body": {"app": "another-app", "invoke": "telepathy", "role": "player"}}).code == "BAD_PAYLOAD"


def test_every_declared_clip_kind_is_known_and_only_notes_is_written(store):
    from bandroom.dsl.compile import CLIP_KINDS, SUPPORTED_KINDS

    assert set(CLIP_KINDS) == {"drums", "comp", "bass", "arp", "melody", "notes"} and SUPPORTED_KINDS == ("notes",)
    build_song(store)
    for kind in CLIP_KINDS:
        if kind in SUPPORTED_KINDS:
            continue
        err = rejected(store, "ai.main", "clips_written", {"track": "Piano", "clips": [{"section": "A", "kind": kind}]})
        assert err.code == "UNSUPPORTED_CLIP_KIND" and err.where == "Piano@A.kind" and "notes" in err.hint
    assert rejected(store, "ai.main", "clips_written", {"track": "Piano", "clips": [{"section": "A", "kind": "riff"}]}).code == "COMPILE_ERROR"


def test_a_project_keeps_its_template_name(tmp_path):
    from bandroom.core.events import EventStore

    s = EventStore.open(tmp_path / "p.db")
    s.append("human", "project_created", {"title": "x", "key": "C", "bpm": 100, "time_sig": "4/4", "template": "ballad"})
    assert s.state["song"]["template"] == "ballad"
    s.close()
