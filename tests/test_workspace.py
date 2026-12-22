import io
import json
import os
import re
import stat
import sys

import pytest

from bandroom.core.events import EventStore
from bandroom.core.project import GUIDE_BEGIN, GUIDE_END, create_project, write_guide
from bandroom.errors import BandroomError
from bandroom.workspace import MAIN_AGENT_ID, TOKEN_ENV, Workspace, find_workspace, load_config

from .conftest import REAL_DOWNLOADS, fake_fetch


def test_init_creates_the_project_folder(project):
    ws = project.workspace
    for path in (ws.db_path, ws.config_path, ws.mcp_json, ws.agent_guide):
        assert path.is_file(), path
    assert ws.exports_dir.is_dir() and ws.cache_dir.is_dir()
    assert not ws.common_mid.exists()  # written only when an export is asked for

    config = load_config(ws)
    token = config["agents"][MAIN_AGENT_ID]["token"]
    entry = json.loads(ws.mcp_json.read_text(encoding="utf-8"))["mcpServers"]["bandroom"]
    assert entry == {
        "type": "stdio",
        "command": sys.executable,
        "args": ["-m", "bandroom", "mcp", "--project", str(ws.root)],
        "env": {TOKEN_ENV: token},
    }
    assert stat.S_IMODE(ws.config_path.stat().st_mode) == 0o600
    assert stat.S_IMODE(ws.mcp_json.stat().st_mode) == 0o600

    store = EventStore.open(ws.db_path)
    try:
        state = store.state
    finally:
        store.close()
    assert state["song"]["title"] == "Test Song"
    assert state["library"][MAIN_AGENT_ID]["kind"] == "agent"
    db_bytes = b"".join(p.read_bytes() for p in ws.dot.glob("project.db*"))
    assert token.encode() not in db_bytes  # tokens never enter the event log


def test_init_refuses_an_existing_project(project):
    with pytest.raises(BandroomError) as exc:
        create_project(project.workspace.root)
    assert exc.value.code == "PROJECT_EXISTS"


def test_init_rejects_non_ascii_paths(tmp_path):
    with pytest.raises(BandroomError) as exc:
        create_project(tmp_path / "うた")
    assert exc.value.code == "NON_ASCII_PATH"
    assert not (tmp_path / "うた").exists()


def test_non_ascii_anywhere_in_the_path_is_rejected(tmp_path):
    with pytest.raises(BandroomError) as exc:
        create_project(tmp_path / "きょく" / "song")
    assert exc.value.code == "NON_ASCII_PATH"


def test_init_keeps_other_mcp_servers_and_existing_guidance(tmp_path):
    root = tmp_path / "song"
    root.mkdir()
    (root / ".mcp.json").write_text(json.dumps({"mcpServers": {"other": {"type": "stdio", "command": "x"}}}), encoding="utf-8")
    # the markers mentioned within the person's lines are not the section's: they mark nothing
    notes = f"# My notes\n\nKeep `{GUIDE_BEGIN}` above the generated instructions.\nProtect the score in this folder.\nKeep `{GUIDE_END}` below them.\n"
    (root / "AGENTS.md").write_text(notes, encoding="utf-8")
    create_project(root)

    servers = json.loads((root / ".mcp.json").read_text(encoding="utf-8"))["mcpServers"]
    assert set(servers) == {"other", "bandroom"}
    guide = (root / "AGENTS.md").read_text(encoding="utf-8")
    assert guide.startswith(notes)
    assert guide.splitlines().count(GUIDE_BEGIN) == 1 and guide.splitlines().count(GUIDE_END) == 1
    write_guide(Workspace(root))  # as the next init writes it: the section it added is replaced, the notes stay
    assert (root / "AGENTS.md").read_text(encoding="utf-8") == guide


def test_init_replaces_an_earlier_bandroom_section_and_keeps_the_rest(tmp_path):
    root = tmp_path / "song"
    root.mkdir()
    before = f"# My notes on `{GUIDE_BEGIN}`\n\n"
    (root / "AGENTS.md").write_text(f"{before}{GUIDE_BEGIN}\nan older guide\n{GUIDE_END}\n\nAfter it.\n", encoding="utf-8")
    create_project(root)
    guide = (root / "AGENTS.md").read_text(encoding="utf-8")
    assert guide.startswith(f"{before}{GUIDE_BEGIN}\n") and guide.endswith(f"{GUIDE_END}\n\nAfter it.\n")
    assert "an older guide" not in guide and guide.splitlines().count(GUIDE_BEGIN) == 1 and "get_guide" in guide


@pytest.mark.parametrize("text", [
    f"Intro\n{GUIDE_END}\nPersonal text\n{GUIDE_BEGIN}\nEnd notes to keep.\n",  # the end first
    f"Intro\n{GUIDE_BEGIN}\nPersonal text\n",  # an opening alone
    f"Intro\n{GUIDE_END}\nPersonal text\n",  # an end alone
    f"Intro\n{GUIDE_BEGIN}\nPersonal text, then `{GUIDE_END}`\n",  # an opening alone: the end only mentioned
    f"{GUIDE_BEGIN}\nold\n{GUIDE_END}\nPersonal text\n{GUIDE_BEGIN}\nold\n{GUIDE_END}\n",  # two sections
])
def test_init_refuses_bandroom_markers_that_do_not_mark_one_section(tmp_path, text):
    root = tmp_path / "song"
    root.mkdir()
    (root / "AGENTS.md").write_text(text, encoding="utf-8")
    with pytest.raises(BandroomError) as exc:
        create_project(root)
    assert exc.value.code == "GUIDE_MARKERS" and exc.value.hint
    assert (root / "AGENTS.md").read_text(encoding="utf-8") == text  # the person's text stays where it is
    assert not Workspace(root).exists()  # no song: once the markers are put right, init runs again


def test_find_workspace_walks_up(project):
    nested = project.workspace.root / "a" / "b"
    nested.mkdir(parents=True)
    assert find_workspace(nested).root == project.workspace.root


def test_find_workspace_outside_a_project(tmp_path):
    with pytest.raises(BandroomError) as exc:
        find_workspace(tmp_path)
    assert exc.value.code == "NOT_A_PROJECT"


def test_a_bandroom_folder_without_an_event_log_is_not_a_project(tmp_path):
    # Folders under it must not walk up into it.
    home = tmp_path / "parent"
    (home / ".bandroom" / "cache").mkdir(parents=True)
    work = home / "Documents" / "code"
    work.mkdir(parents=True)
    with pytest.raises(BandroomError) as exc:
        find_workspace(work)
    assert exc.value.code == "NOT_A_PROJECT"

    # ...and a song can still be created right there.
    assert create_project(home, title="Parent Song").workspace.root == home.resolve()
    assert find_workspace(work).root == home.resolve()


def test_init_downloads_the_default_soundfont_into_the_project_folder(project, isolated_home):
    fonts = sorted(p.name for p in project.workspace.soundfonts_dir.iterdir())
    assert fonts == ["Default.sf3", "Default_License.md"] and project.soundfont_error is None
    assert list(isolated_home.iterdir()) == []


def test_a_file_that_does_not_match_is_not_kept(tmp_path, monkeypatch):
    from bandroom import soundfont

    item, notice = soundfont.DEFAULT
    monkeypatch.setattr(soundfont, "DEFAULT", (soundfont.Download(item.name, item.url, item.size, "0" * 64), notice))
    result = create_project(tmp_path / "song")  # the song is made all the same
    assert result.soundfont_error.code == "SOUNDFONT_MISMATCH" and "bandroom connect" in result.soundfont_error.hint
    assert list(result.workspace.soundfonts_dir.iterdir()) == []  # no partial or wrong file left behind


def test_no_connection_still_makes_the_song(tmp_path, monkeypatch):
    from bandroom import soundfont

    monkeypatch.setattr(soundfont, "DEFAULT", (soundfont.Download("Gone.sf3", "https://example.test/missing/Gone.sf3", 10, "0" * 64), soundfont.DEFAULT[1]))
    result = create_project(tmp_path / "song")
    assert result.workspace.db_path.is_file()
    assert result.soundfont_error.code == "SOUNDFONT_DOWNLOAD" and "internet" in result.soundfont_error.hint
    assert list(result.workspace.soundfonts_dir.iterdir()) == []  # nor the license, which goes only with that soundfont


def test_a_file_put_where_the_default_downloads_meanwhile_is_left_as_it_is(tmp_path, monkeypatch):
    from bandroom import soundfont

    ws = Workspace(tmp_path)
    bank, _ = soundfont.DEFAULT
    theirs = b"a soundfont the person put there"

    def meanwhile(url):
        if url == bank.url:
            (ws.soundfonts_dir / bank.name).write_bytes(theirs)  # put there while the download runs
        return fake_fetch(url)

    monkeypatch.setattr(soundfont, "fetch", meanwhile)
    assert soundfont.install_default(ws) == soundfont.Installed(left=(ws.soundfonts_dir / bank.name,))
    assert (ws.soundfonts_dir / bank.name).read_bytes() == theirs
    assert [p.name for p in ws.soundfonts_dir.iterdir()] == [bank.name]  # no temporary file, and no license for their file


def test_connect_downloads_what_init_could_not_of_the_default_and_nothing_for_the_person_s_own(tmp_path, monkeypatch):
    from bandroom import soundfont

    bank, notice = soundfont.DEFAULT
    asked = []

    def without_the_license(url):
        asked.append(url)
        if url == notice.url:
            raise OSError("the connection dropped")
        return fake_fetch(url)

    monkeypatch.setattr(soundfont, "fetch", without_the_license)
    result = create_project(tmp_path / "song")
    fonts = result.workspace.soundfonts_dir
    assert result.soundfonts.written == (fonts / bank.name,) and result.soundfont_error.code == "SOUNDFONT_DOWNLOAD"
    monkeypatch.setattr(soundfont, "fetch", lambda url: asked.append(url) or fake_fetch(url))
    hashed = []
    sha256 = soundfont._sha256
    monkeypatch.setattr(soundfont, "_sha256", lambda f: hashed.append(f.name) or sha256(f))
    (fonts / "A_Grand.sf2").write_bytes(b"the person's own, first by name")  # the default now, before Bandroom's
    assert soundfont.download_if_missing(result.workspace) == soundfont.Installed(written=(fonts / notice.name,))
    assert len(hashed) == 1  # Bandroom's soundfont is still there without its license: told once by its content
    assert soundfont.download_if_missing(result.workspace) == soundfont.Installed()  # both there: nothing more
    assert len(hashed) == 1  # nor read
    # Bandroom's soundfont there without its license, but this computer does not let Bandroom read it: not told apart
    # from another, so nothing is downloaded, and that is said
    (fonts / notice.name).unlink()
    asked.clear()
    (fonts / bank.name).chmod(0)
    try:
        installed = soundfont.download_if_missing(result.workspace)
    finally:
        (fonts / bank.name).chmod(0o600)
    assert installed.failed.code == "BAD_SOUNDFONT" and installed.written == () and asked == [] and len(hashed) == 1
    # a soundfont of the person's own by that name is not the one the license goes with
    (fonts / bank.name).write_bytes(b"a soundfont of the person's own")
    assert soundfont.download_if_missing(result.workspace) == soundfont.Installed() and asked == []
    assert len(hashed) == 1  # its size already tells it apart
    assert sorted(p.name for p in fonts.iterdir()) == sorted(["A_Grand.sf2", bank.name])


def test_a_file_named_soundfonts_is_left_as_it_is_and_the_song_is_made(tmp_path):
    root = tmp_path / "song"
    root.mkdir()
    (root / "soundfonts").write_text("the person's notes", encoding="utf-8")
    result = create_project(root)
    assert result.workspace.db_path.is_file()
    assert result.soundfont_error.code == "SOUNDFONT_NOT_SAVED" and result.soundfonts.written == ()
    assert "bandroom connect" in result.soundfont_error.hint
    assert (root / "soundfonts").read_text(encoding="utf-8") == "the person's notes"

    from bandroom import soundfont

    other = tmp_path / "other"  # soundfonts/ that can be listed but not searched: what is in it is not taken as nothing
    (other / "soundfonts").mkdir(parents=True)
    (other / "soundfonts").chmod(0o400)
    try:
        made = create_project(other)
    finally:
        (other / "soundfonts").chmod(0o700)
    assert made.workspace.db_path.is_file() and made.soundfonts.written == ()
    assert made.soundfont_error.code == "SOUNDFONT_NOT_SAVED" and "look at" in made.soundfont_error.message
    assert list((other / "soundfonts").iterdir()) == []

    (root / "soundfonts").unlink()  # a folder of the person's own where the default soundfont goes: told, and left as it is
    theirs = root / "soundfonts" / soundfont.DEFAULT[0].name
    (theirs / "takes").mkdir(parents=True)
    installed = soundfont.download_if_missing(result.workspace)
    assert installed.failed.code == "SOUNDFONT_NOT_SAVED" and installed.written == ()
    assert [p.name for p in theirs.iterdir()] == ["takes"] and [p.name for p in theirs.parent.iterdir()] == [theirs.name]


def test_the_default_is_the_mit_licensed_soundfont_from_musescore():
    real = REAL_DOWNLOADS[0]  # the module's own values, not the test stand-in
    assert [d.name for d in real] == ["MuseScore_General.sf3", "MuseScore_General_License.md"]
    assert all(d.url.startswith("https://ftp.osuosl.org/pub/musescore/soundfont/MuseScore_General/") for d in real)
    assert all(d.size > 0 and re.fullmatch(r"[0-9a-f]{64}", d.sha256) for d in real)  # each file pinned; the network test checks the pins


@pytest.mark.skipif(os.environ.get("BANDROOM_NETWORK_TESTS") != "1", reason="reaches the internet; set BANDROOM_NETWORK_TESTS=1")
def test_the_default_downloads_and_matches(tmp_path, monkeypatch):
    from bandroom import soundfont

    monkeypatch.setattr(soundfont, "DEFAULT", REAL_DOWNLOADS[0])
    monkeypatch.setattr(soundfont, "fetch", REAL_DOWNLOADS[1])
    ws = Workspace(tmp_path)
    installed = soundfont.install_default(ws)
    assert installed.failed is None and [p.name for p in installed.written] == ["MuseScore_General.sf3", "MuseScore_General_License.md"]
    assert "MIT license" in (ws.soundfonts_dir / "MuseScore_General_License.md").read_text(encoding="utf-8")


def test_exports_stay_inside_the_project_folder(project, tmp_path):
    from bandroom.core.exports import export_project

    store = EventStore.open(project.workspace.db_path)
    try:
        with pytest.raises(BandroomError) as exc:
            export_project(store, project.workspace, out=tmp_path / "elsewhere.mid")
        assert exc.value.code == "OUTSIDE_PROJECT"
        inside = export_project(store, project.workspace, out=project.workspace.exports_dir / "mine.mid")
        assert inside["path"].endswith("exports/mine.mid")
    finally:
        store.close()


def test_no_code_reads_the_home_folder():
    import re
    from pathlib import Path as P

    source = "\n".join(p.read_text(encoding="utf-8") for p in (P(__file__).parent.parent / "bandroom").rglob("*.py"))
    assert not re.search(r"Path\.home\(|expanduser|environ\.get\(\"HOME", source)


def test_a_download_cut_off_midway_still_makes_the_song(tmp_path, monkeypatch):
    import http.client

    from bandroom import soundfont

    class CutOff(io.BytesIO):
        def read(self, *args):
            raise http.client.IncompleteRead(b"RIFF", 10)

    monkeypatch.setattr(soundfont, "fetch", lambda url: CutOff())
    result = create_project(tmp_path / "song")
    assert result.workspace.db_path.is_file()
    assert result.soundfont_error.code == "SOUNDFONT_DOWNLOAD"
    assert list(result.workspace.soundfonts_dir.iterdir()) == []


def test_a_download_longer_than_the_expected_file_is_not_kept(tmp_path, monkeypatch):
    from bandroom import soundfont

    monkeypatch.setattr(soundfont, "fetch", lambda url: io.BytesIO(fake_fetch(url).read() + b"more than was asked for"))
    result = create_project(tmp_path / "song")
    assert result.workspace.db_path.is_file()
    assert result.soundfont_error.code == "SOUNDFONT_MISMATCH"
    assert list(result.workspace.soundfonts_dir.iterdir()) == []  # neither the file nor a partial one
