import json
import re
import stat
from pathlib import Path

import pytest

from bandroom import host, soundfont, works
from bandroom.core.events import EventStore
from bandroom.core.exports import export_project
from bandroom.core.project import GUIDE_BEGIN, GUIDE_END, create_project, write_guide
from bandroom.errors import BandroomError
from bandroom.workspace import MAIN_AGENT_ID, TOKEN_ENV, Workspace, find_workspace, load_config, mcp_args

from .conftest import FAKE_SERVER, REAL_DOWNLOADS, fake_download, finished, resources


def made(root):
    """A new project in ``root``, as ``bandroom init`` makes it (``create_project``, run to its end)."""
    return finished(create_project(root))


def _file(path) -> Path:
    """A path of the project as this computer's file."""
    return Path(str(path))


def test_init_creates_the_project_folder(project):
    ws = project.workspace
    for path in (works.active_path(ws), ws.config_path, ws.mcp_json, ws.agent_guide):
        assert _file(path).is_file(), path
    assert _file(ws.exports_dir).is_dir() and _file(ws.cache_dir).is_dir() and _file(ws.library_dir).is_dir()
    assert not _file(ws.common_mid).exists()  # written only when an export is asked for

    config = load_config(ws)
    token = config["agents"][MAIN_AGENT_ID]["token"]
    entry = json.loads(_file(ws.mcp_json).read_text(encoding="utf-8"))["mcpServers"]["bandroom"]
    assert entry == {"type": "stdio", "command": host.node(), "args": mcp_args(ws), "env": {TOKEN_ENV: token}}
    assert stat.S_IMODE(_file(ws.config_path).stat().st_mode) == 0o600
    assert stat.S_IMODE(_file(ws.mcp_json).stat().st_mode) == 0o600

    state = EventStore.open(ws).state
    assert state["song"]["title"] == "Test Song"
    assert state["library"][MAIN_AGENT_ID]["kind"] == "agent"
    work_bytes = b"".join(p.read_bytes() for p in _file(ws.work_dir).glob(f"{works.ACTIVE}*"))
    assert token.encode() not in work_bytes  # tokens never enter the work


def test_init_refuses_an_existing_project(project):
    with pytest.raises(BandroomError) as exc:
        made(project.workspace.root)
    assert exc.value.code == "PROJECT_EXISTS"


def test_init_rejects_non_ascii_paths(tmp_path):
    with pytest.raises(BandroomError) as exc:
        made(tmp_path / "うた")
    assert exc.value.code == "NON_ASCII_PATH"
    assert not (tmp_path / "うた").exists()


def test_non_ascii_anywhere_in_the_path_is_rejected(tmp_path):
    with pytest.raises(BandroomError) as exc:
        made(tmp_path / "きょく" / "song")
    assert exc.value.code == "NON_ASCII_PATH"


def test_init_keeps_other_mcp_servers_and_existing_guidance(tmp_path):
    root = tmp_path / "song"
    root.mkdir()
    (root / ".mcp.json").write_text(json.dumps({"mcpServers": {"other": {"type": "stdio", "command": "x"}}}), encoding="utf-8")
    # the markers mentioned within the person's lines are not the section's: they mark nothing
    notes = f"# My notes\n\nKeep `{GUIDE_BEGIN}` above the generated instructions.\nProtect the score in this folder.\nKeep `{GUIDE_END}` below them.\n"
    (root / "AGENTS.md").write_text(notes, encoding="utf-8")
    made(root)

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


def test_find_workspace_walks_up(project):
    nested = _file(project.workspace.root) / "a" / "b"
    nested.mkdir(parents=True)
    assert find_workspace(nested).root == project.workspace.root


def test_find_workspace_outside_a_project(tmp_path):
    with pytest.raises(BandroomError) as exc:
        find_workspace(tmp_path)
    assert exc.value.code == "NOT_A_PROJECT"


def test_a_bandroom_folder_without_a_work_folder_is_not_a_project_and_is_left_as_it_is(tmp_path):
    # Folders under it do not walk up into it.
    home = tmp_path / "parent"
    (home / ".bandroom" / "cache").mkdir(parents=True)
    work = home / "Documents" / "code"
    work.mkdir(parents=True)
    with pytest.raises(BandroomError) as exc:
        find_workspace(work)
    assert exc.value.code == "NOT_A_PROJECT"

    # Nor is a project made over it: it is told for what it is, and nothing is written there.
    with pytest.raises(BandroomError) as exc:
        made(home)
    assert exc.value.code == "PROJECT_EXISTS" and "no Bandroom project" in exc.value.message
    assert sorted(p.name for p in home.iterdir()) == [".bandroom", "Documents"]
    assert [p.name for p in (home / ".bandroom").iterdir()] == ["cache"] and list((home / ".bandroom" / "cache").iterdir()) == []

    # A folder of its own under it is where a song is made, and the folders under that one find it.
    song = home / "Documents" / "song"
    assert str(made(song).workspace.root) == str(song.resolve())
    nested = song / "a" / "b"
    nested.mkdir(parents=True)
    assert str(find_workspace(nested).root) == str(song.resolve())

    # A project with no active work is still the project: found from below, and not made again (a new draft or a restore
    # puts a work there).
    _file(works.active_path(find_workspace(song))).unlink()
    assert str(find_workspace(nested).root) == str(song.resolve())
    with pytest.raises(BandroomError) as exc:
        made(song)
    assert exc.value.code == "PROJECT_EXISTS" and "no active work" in exc.value.message and "new_draft" in exc.value.hint
    assert works.active_path(find_workspace(song)) is None  # nothing was put there


def test_init_downloads_the_default_soundfont_into_the_project_folder(project, isolated_home):
    fonts = sorted(p.name for p in resources(project.workspace).iterdir())
    assert fonts == ["Default.sf3", "Default_License.md"] and project.soundfont_error is None
    assert list(isolated_home.iterdir()) == []


def test_a_file_that_does_not_match_is_not_kept(tmp_path, monkeypatch):
    item, notice = soundfont.DEFAULT
    monkeypatch.setattr(soundfont, "DEFAULT", (soundfont.Download(item.name, item.url, item.size, "0" * 64), notice))
    result = made(tmp_path / "song")  # the song is made all the same
    assert result.soundfont_error.code == "SOUNDFONT_MISMATCH" and "bandroom connect" in result.soundfont_error.hint
    assert list(resources(result.workspace).iterdir()) == []  # no partial or wrong file left behind


def test_no_connection_still_makes_the_song(tmp_path, monkeypatch):
    monkeypatch.setattr(soundfont, "DEFAULT", (soundfont.Download("Gone.sf3", "https://example.test/missing/Gone.sf3", 10, "0" * 64), soundfont.DEFAULT[1]))
    result = made(tmp_path / "song")
    assert works.active_path(result.workspace) is not None
    assert result.soundfont_error.code == "SOUNDFONT_DOWNLOAD" and "internet" in result.soundfont_error.hint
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
    assert result.soundfonts.written == (fonts / bank.name,) and result.soundfont_error.code == "SOUNDFONT_DOWNLOAD"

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
    (root / "Resources").write_text("the person's notes", encoding="utf-8")
    result = made(root)
    assert works.active_path(result.workspace) is not None
    assert result.soundfont_error.code == "SOUNDFONT_NOT_SAVED" and result.soundfonts.written == ()
    assert "bandroom connect" in result.soundfont_error.hint
    assert (root / "Resources").read_text(encoding="utf-8") == "the person's notes"

    other = tmp_path / "other"  # Resources/ that can be listed but not searched: what is in it is not taken as nothing
    (other / "Resources").mkdir(parents=True)
    (other / "Resources").chmod(0o400)
    try:
        other_made = made(other)
    finally:
        (other / "Resources").chmod(0o700)
    assert works.active_path(other_made.workspace) is not None and other_made.soundfonts.written == ()
    assert other_made.soundfont_error.code == "SOUNDFONT_NOT_SAVED" and "look at" in other_made.soundfont_error.message
    assert list((other / "Resources").iterdir()) == []

    (root / "Resources").unlink()  # a folder of the person's own where the default soundfont goes: told, and left as it is
    theirs = root / "Resources" / soundfont.DEFAULT[0].name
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
    assert works.active_path(result.workspace) is not None
    assert result.soundfont_error.code == "SOUNDFONT_DOWNLOAD"
    assert list(resources(result.workspace).iterdir()) == []


def test_a_download_longer_than_the_expected_file_is_not_kept(tmp_path, monkeypatch):
    async def longer(url, folder, name, limit):
        sent = (FAKE_SERVER[url.rsplit("/", 1)[-1]] + b"more than was asked for")[:limit + 1]
        return {"staged": host.stage(folder, name, sent), "size": len(sent), "over": True}  # as the host stops one past the limit

    monkeypatch.setattr(host, "download", longer)
    result = made(tmp_path / "song")
    assert works.active_path(result.workspace) is not None
    assert result.soundfont_error.code == "SOUNDFONT_MISMATCH"
    assert list(resources(result.workspace).iterdir()) == []  # neither the file nor a partial one
