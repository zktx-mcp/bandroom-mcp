import json
import re
from pathlib import Path

import pytest

from bandroom import host, soundfont, works
from bandroom.core.events import EventStore
from bandroom.core.exports import export_project
from bandroom.core.project import create_project
from bandroom.manuals import GUIDE_BEGIN, GUIDE_END, project_guide
from bandroom.errors import BandroomError
from bandroom.workspace import MAIN_AGENT_ID, Workspace, command, project_in

from .conftest import FAKE_SERVER, REAL_DOWNLOADS, fake_download, finished, resources


def made(root):
    """A new project in ``root``, as ``bandroom-mcp init`` makes it (``create_project``, run to its end)."""
    return finished(create_project(root))


def _file(path) -> Path:
    """A path of the project as this computer's file."""
    return Path(str(path))


def test_init_creates_the_project_folder(project):
    ws = project.workspace
    for path in (ws.works_dir / works.FIRST_FILE, ws.agent_guide):
        assert _file(path).is_file(), path
    assert _file(ws.exports_dir).is_dir() and _file(ws.cache_dir).is_dir() and _file(ws.references_dir).is_dir()
    assert not _file(ws.exports_dir / "song.mid").exists()  # written only when an export is asked for
    assert not (_file(ws.root) / ".mcp.json").exists()  # the AI app starts Bandroom as it is installed there, from any folder

    state = EventStore.open(ws).state
    assert state["song"]["title"] == "Test Song"
    assert state["library"][MAIN_AGENT_ID]["kind"] == "agent"


def test_init_refuses_an_existing_project(project):
    with pytest.raises(BandroomError) as exc:
        made(project.workspace.root)
    assert exc.value.code == "PROJECT_EXISTS"


def test_a_project_and_the_folders_that_hold_it_may_be_named_in_any_script(tmp_path):
    ws = made(tmp_path / "きょく" / "うた").workspace
    assert project_in(tmp_path / "きょく" / "うた") == ws
    assert EventStore.open(ws).state["song"]["title"] == "うた"  # the folder's name, as for any folder
    # the project's own names are the same in every project, and it still ends at its folder
    assert sorted(p.name for p in _file(ws.root).iterdir()) == [".bandroom", "AGENTS.md", "exports", "references", "resources", "skills", "works"]
    assert ws.contains(ws.exports_dir / "ピアノ.mid") and not ws.contains(tmp_path / "きょく" / "ピアノ.mid")


def test_init_leaves_the_person_s_mcp_json_and_keeps_existing_guidance(tmp_path):
    root = tmp_path / "song"
    root.mkdir()
    servers = json.dumps({"mcpServers": {"other": {"type": "stdio", "command": "x"}}})
    (root / ".mcp.json").write_text(servers, encoding="utf-8")
    # the markers mentioned within the person's lines are not the section's: they mark nothing
    notes = f"# My notes\n\nKeep `{GUIDE_BEGIN}` above the generated instructions.\nProtect the score in this folder.\nKeep `{GUIDE_END}` below them.\n"
    (root / "AGENTS.md").write_text(notes, encoding="utf-8")
    made(root)

    assert (root / ".mcp.json").read_text(encoding="utf-8") == servers  # the person's file, as it was
    guide = (root / "AGENTS.md").read_text(encoding="utf-8")
    assert guide.startswith(notes)
    assert guide.splitlines().count(GUIDE_BEGIN) == 1 and guide.splitlines().count(GUIDE_END) == 1
    item = project_guide(Workspace(root))
    assert item.before + item.supplied + item.after == guide


def test_init_replaces_an_earlier_bandroom_section_and_keeps_the_rest(tmp_path):
    root = tmp_path / "song"
    root.mkdir()
    before = f"# My notes on `{GUIDE_BEGIN}`\n\n"
    (root / "AGENTS.md").write_text(f"{before}{GUIDE_BEGIN}\nan older guide\n{GUIDE_END}\n\nAfter it.\n", encoding="utf-8")
    made(root)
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
        made(root)
    assert exc.value.code == "GUIDE_MARKERS" and exc.value.hint
    assert (root / "AGENTS.md").read_text(encoding="utf-8") == text  # the person's text stays where it is
    assert not Workspace(root).exists()  # no song: once the markers are put right, init runs again


def test_init_writes_no_agents_md_through_a_link_and_leaves_it_as_it_is(tmp_path):
    shared = tmp_path / "shared.md"  # a guide the person keeps outside the song folder
    shared.write_text("# Notes for every project\n", encoding="utf-8")
    root = tmp_path / "song"
    root.mkdir()
    (root / "AGENTS.md").symlink_to(shared)
    with pytest.raises(BandroomError) as exc:
        made(root)
    assert exc.value.code == "GUIDE_NOT_A_FILE" and "link" in exc.value.message and "init" in exc.value.hint
    assert (root / "AGENTS.md").is_symlink() and shared.read_text(encoding="utf-8") == "# Notes for every project\n"
    assert [p.name for p in root.iterdir()] == ["AGENTS.md"]  # no song: nothing was written


@pytest.mark.parametrize("kind", ["file", "link to nothing"])
def test_init_refuses_an_exports_that_is_no_folder_before_writing_anything_then_makes_the_project(tmp_path, kind):
    root = tmp_path / "song"
    root.mkdir()
    (root / "AGENTS.md").write_text("# My notes\n", encoding="utf-8")
    exports = root / "exports"
    if kind == "file":
        exports.write_text("the person's list", encoding="utf-8")
    else:
        exports.symlink_to(tmp_path / "gone", target_is_directory=True)
    with pytest.raises(BandroomError) as exc:
        made(root)
    assert exc.value.code == "EXPORTS_NOT_A_FOLDER" and exc.value.where == str(root.resolve() / "exports")
    assert "init" in exc.value.hint and sorted(p.name for p in root.iterdir()) == ["AGENTS.md", "exports"]  # nothing was written
    assert (root / "AGENTS.md").read_text(encoding="utf-8") == "# My notes\n"

    exports.rename(root / "kept")  # moved out of the way, as the hint says: init runs again, to its end
    ws = made(root).workspace
    assert _file(ws.exports_dir).is_dir() and works.entries(ws) == ["song.bandroom"]
    guide = (root / "AGENTS.md").read_text(encoding="utf-8")
    assert guide.startswith("# My notes\n") and GUIDE_BEGIN in guide
    assert kind != "file" or (root / "kept").read_text(encoding="utf-8") == "the person's list"


def test_the_project_is_the_folder_itself_never_one_above_it(project, tmp_path):
    assert project_in(project.workspace.root) == project.workspace
    nested = _file(project.workspace.root) / "a" / "b"
    nested.mkdir(parents=True)
    for folder in (nested, tmp_path):  # inside a project, and outside any
        with pytest.raises(BandroomError) as exc:
            project_in(folder)
        assert exc.value.code == "NOT_A_PROJECT" and exc.value.where == str(folder.resolve()) and "init" in exc.value.hint
    # Nor is a folder whose .bandroom is a link to another project's: that project is not opened through it.
    linked = tmp_path / "linked"
    (linked / "works").mkdir(parents=True)
    (linked / ".bandroom").symlink_to(_file(project.workspace.dot), target_is_directory=True)
    with pytest.raises(BandroomError) as exc:
        project_in(linked)
    assert exc.value.code == "NOT_A_PROJECT"


def test_a_bandroom_folder_without_a_work_folder_is_not_a_project_and_is_left_as_it_is(tmp_path):
    home = tmp_path / "parent"
    (home / ".bandroom" / "cache").mkdir(parents=True)
    (home / "Documents").mkdir()
    with pytest.raises(BandroomError) as exc:
        project_in(home)
    assert exc.value.code == "NOT_A_PROJECT"

    # Nor is a project made over it: it is told for what it is, and nothing is written there.
    with pytest.raises(BandroomError) as exc:
        made(home)
    assert exc.value.code == "PROJECT_EXISTS" and "no Bandroom project" in exc.value.message
    assert "works/" in exc.value.hint
    assert sorted(p.name for p in home.iterdir()) == [".bandroom", "Documents"]
    assert [p.name for p in (home / ".bandroom").iterdir()] == ["cache"] and list((home / ".bandroom" / "cache").iterdir()) == []

    # A folder of its own under it is where a song is made.
    song = home / "Documents" / "song"
    assert str(made(song).workspace.root) == str(song.resolve())

    # A project without a work file is still found and never initialized again.
    (song / "works" / "song.bandroom").unlink()
    assert str(project_in(song).root) == str(song.resolve())
    with pytest.raises(BandroomError) as exc:
        made(song)
    assert exc.value.code == "PROJECT_EXISTS" and "create_work" in exc.value.hint
    assert works.entries(project_in(song)) == []  # nothing was put there


def test_init_downloads_the_default_soundfont_into_the_project_folder(project, isolated_home):
    fonts = sorted(p.name for p in resources(project.workspace).iterdir())
    assert fonts == ["Default.sf3", "Default_License.md"] and project.soundfonts.failed is None
    assert list(isolated_home.iterdir()) == []


def test_a_file_that_does_not_match_is_not_kept(tmp_path, monkeypatch):
    item, notice = soundfont.DEFAULT
    monkeypatch.setattr(soundfont, "DEFAULT", (soundfont.Download(item.name, item.url, item.size, "0" * 64), notice))
    result = made(tmp_path / "song")  # the song is made all the same
    assert result.soundfonts.failed.code == "SOUNDFONT_MISMATCH" and command("connect") in result.soundfonts.failed.hint
    assert list(resources(result.workspace).iterdir()) == []  # no partial or wrong file left behind


def test_no_connection_still_makes_the_song(tmp_path, monkeypatch):
    monkeypatch.setattr(soundfont, "DEFAULT", (soundfont.Download("Gone.sf3", "https://example.test/missing/Gone.sf3", 10, "0" * 64), soundfont.DEFAULT[1]))
    result = made(tmp_path / "song")
    assert works.entries(result.workspace) == ["song.bandroom"]
    assert result.soundfonts.failed.code == "SOUNDFONT_DOWNLOAD" and "internet" in result.soundfonts.failed.hint
    assert ".sf2" in result.soundfonts.failed.hint  # a soundfont of the person's own can stand in for the default one
    assert list(resources(result.workspace).iterdir()) == []  # nor the license, which goes only with that soundfont


def test_a_file_put_where_the_default_downloads_meanwhile_is_left_as_it_is(tmp_path, monkeypatch):
    ws = Workspace(tmp_path)
    bank, _ = soundfont.DEFAULT
    theirs = b"a soundfont the person put there"

    async def meanwhile(url, folder, name, limit):
        if url == bank.url:
            (_file(folder) / bank.name).write_bytes(theirs)  # put there while the download runs
        return await fake_download(url, folder, name, limit)

    monkeypatch.setattr(host, "download", meanwhile)
    assert finished(soundfont.install_default(ws)) == soundfont.Installed(left=(ws.resources_dir / bank.name,))
    fonts = resources(ws)
    assert (fonts / bank.name).read_bytes() == theirs
    assert [p.name for p in fonts.iterdir()] == [bank.name]  # no temporary file, and no license for their file


def test_connect_downloads_what_init_could_not_of_the_default_and_nothing_for_the_person_s_own(tmp_path, monkeypatch):
    bank, notice = soundfont.DEFAULT
    asked = []

    async def without_the_license(url, folder, name, limit):
        asked.append(url)
        if url == notice.url:
            raise host.NetworkError("the connection dropped")
        return await fake_download(url, folder, name, limit)

    monkeypatch.setattr(host, "download", without_the_license)
    result = made(tmp_path / "song")
    ws = result.workspace
    fonts = ws.resources_dir
    assert result.soundfonts.written == (fonts / bank.name,) and result.soundfonts.failed.code == "SOUNDFONT_DOWNLOAD"
    (_file(fonts) / notice.name).mkdir()  # something else where the license goes
    blocked = finished(soundfont.download_if_missing(ws)).failed
    (_file(fonts) / notice.name).rmdir()
    assert blocked.code == "SOUNDFONT_NOT_SAVED"
    for told in (result.soundfonts.failed, blocked):  # it is the license that is missing, which no other soundfont replaces
        assert notice.name in told.message and command("connect") in told.hint and ".sf2" not in told.hint

    async def counted(url, folder, name, limit):
        asked.append(url)
        return await fake_download(url, folder, name, limit)

    monkeypatch.setattr(host, "download", counted)
    hashed = []
    sha256 = soundfont._sha256

    def hashing(f):
        digest = sha256(f)
        hashed.append(f.path)  # a hash taken: the file read to its end
        return digest

    monkeypatch.setattr(soundfont, "_sha256", hashing)
    here = _file(fonts)
    (here / "A_Grand.sf2").write_bytes(b"the person's own, first by name")  # the default now, before Bandroom's
    assert finished(soundfont.download_if_missing(ws)) == soundfont.Installed(written=(fonts / notice.name,))
    assert len(hashed) == 1  # Bandroom's soundfont is still there without its license: told once by its content
    assert finished(soundfont.download_if_missing(ws)) == soundfont.Installed()  # both there: nothing more
    assert len(hashed) == 1  # nor read
    # Bandroom's soundfont there without its license, but this computer does not let Bandroom read it: not told apart
    # from another, so nothing is downloaded, and that is said
    (here / notice.name).unlink()
    asked.clear()
    (here / bank.name).chmod(0)
    try:
        installed = finished(soundfont.download_if_missing(ws))
    finally:
        (here / bank.name).chmod(0o600)
    assert installed.failed.code == "BAD_SOUNDFONT" and installed.written == () and asked == [] and len(hashed) == 1
    # a soundfont of the person's own by that name is not the one the license goes with
    (here / bank.name).write_bytes(b"a soundfont of the person's own")
    assert finished(soundfont.download_if_missing(ws)) == soundfont.Installed() and asked == []
    assert len(hashed) == 1  # its size already tells it apart
    assert sorted(p.name for p in here.iterdir()) == sorted(["A_Grand.sf2", bank.name])


def test_a_file_named_resources_is_left_as_it_is_and_the_song_is_made(tmp_path):
    root = tmp_path / "song"
    root.mkdir()
    (root / "resources").write_text("the person's notes", encoding="utf-8")
    result = made(root)
    assert works.entries(result.workspace) == ["song.bandroom"]
    assert result.soundfonts.failed.code == "SOUNDFONT_NOT_SAVED" and result.soundfonts.written == ()
    assert command("connect") in result.soundfonts.failed.hint
    assert (root / "resources").read_text(encoding="utf-8") == "the person's notes"

    other = tmp_path / "other"  # resources/ that can be listed but not searched: what is in it is not taken as nothing
    (other / "resources").mkdir(parents=True)
    (other / "resources").chmod(0o400)
    try:
        other_made = made(other)
    finally:
        (other / "resources").chmod(0o700)
    assert works.entries(other_made.workspace) == ["song.bandroom"] and other_made.soundfonts.written == ()
    assert other_made.soundfonts.failed.code == "SOUNDFONT_NOT_SAVED" and "look at" in other_made.soundfonts.failed.message
    assert list((other / "resources").iterdir()) == []

    (root / "resources").unlink()  # a folder of the person's own where the default soundfont goes: told, and left as it is
    theirs = root / "resources" / soundfont.DEFAULT[0].name
    (theirs / "takes").mkdir(parents=True)
    installed = finished(soundfont.download_if_missing(result.workspace))
    assert installed.failed.code == "SOUNDFONT_NOT_SAVED" and installed.written == ()
    assert [p.name for p in theirs.iterdir()] == ["takes"] and [p.name for p in theirs.parent.iterdir()] == [theirs.name]


def test_the_default_is_the_mit_licensed_soundfont_from_musescore():
    real = REAL_DOWNLOADS[0]  # the module's own values, not the test stand-in
    assert [d.name for d in real] == ["MuseScore_General.sf3", "MuseScore_General_License.md"]
    assert all(d.url.startswith("https://ftp.osuosl.org/pub/musescore/soundfont/MuseScore_General/") for d in real)
    assert all(d.size > 0 and re.fullmatch(r"[0-9a-f]{64}", d.sha256) for d in real)  # each file pinned; the network check checks the pins


def test_exports_stay_inside_the_project_folder(project, tmp_path):
    store = EventStore.open(project.workspace)
    with pytest.raises(BandroomError) as exc:
        finished(export_project(store, project.workspace, out=tmp_path / "elsewhere.mid"))
    assert exc.value.code == "OUTSIDE_PROJECT"
    inside = finished(export_project(store, project.workspace, out=project.workspace.exports_dir / "mine.mid"))
    assert inside["path"].endswith("exports/mine.mid")


def test_no_code_reads_the_home_folder():
    source = "\n".join(p.read_text(encoding="utf-8") for p in (Path(__file__).parent.parent / "bandroom").rglob("*.py"))
    assert not re.search(r"Path\.home\(|expanduser|environ\.get\(\"HOME", source)


def test_a_download_cut_off_midway_still_makes_the_song(tmp_path, monkeypatch):
    async def cut_off(url, folder, name, limit):
        raise host.NetworkError("the download was cut off")  # as the host tells a download that stopped partway

    monkeypatch.setattr(host, "download", cut_off)
    result = made(tmp_path / "song")
    assert works.entries(result.workspace) == ["song.bandroom"]
    assert result.soundfonts.failed.code == "SOUNDFONT_DOWNLOAD"
    assert list(resources(result.workspace).iterdir()) == []


def test_a_download_longer_than_the_expected_file_is_not_kept(tmp_path, monkeypatch):
    async def longer(url, folder, name, limit):
        sent = (FAKE_SERVER[url.rsplit("/", 1)[-1]] + b"more than was asked for")[:limit + 1]
        return {"staged": host.stage(folder, name, sent), "size": len(sent), "over": True}  # as the host stops one past the limit

    monkeypatch.setattr(host, "download", longer)
    result = made(tmp_path / "song")
    assert works.entries(result.workspace) == ["song.bandroom"]
    assert result.soundfonts.failed.code == "SOUNDFONT_MISMATCH"
    assert list(resources(result.workspace).iterdir()) == []  # neither the file nor a partial one
