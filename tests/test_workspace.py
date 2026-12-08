import json
import stat
import sys

import pytest

from bandroom.core.events import EventStore
from bandroom.core.project import GUIDE_BEGIN, GUIDE_END, create_project
from bandroom.errors import BandroomError
from bandroom.workspace import MAIN_RESOURCE_ID, TOKEN_ENV, find_workspace, load_config


def test_init_creates_the_project_folder(project):
    ws = project.workspace
    for path in (ws.db_path, ws.config_path, ws.common_mid, ws.mcp_json, ws.agent_guide):
        assert path.is_file(), path
    assert ws.exports_dir.is_dir() and ws.cache_dir.is_dir()

    config = load_config(ws)
    token = config["resources"][MAIN_RESOURCE_ID]["token"]
    entry = json.loads(ws.mcp_json.read_text(encoding="utf-8"))["mcpServers"]["bandroom"]
    assert entry == {
        "type": "stdio",
        "command": sys.executable,
        "args": ["-m", "bandroom", "mcp", "--project", str(ws.root)],
        "env": {TOKEN_ENV: token},
    }
    assert set(config) == {"resources"}
    assert stat.S_IMODE(ws.config_path.stat().st_mode) == 0o600
    assert stat.S_IMODE(ws.mcp_json.stat().st_mode) == 0o600

    store = EventStore.open(ws.db_path)
    try:
        state = store.state
    finally:
        store.close()
    assert state["project"]["title"] == "Test Song"
    assert state["palette"][MAIN_RESOURCE_ID]["kind"] == "performer"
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
    (root / "AGENTS.md").write_text("# My notes\n\nKeep this.\n", encoding="utf-8")
    create_project(root)

    servers = json.loads((root / ".mcp.json").read_text(encoding="utf-8"))["mcpServers"]
    assert set(servers) == {"other", "bandroom"}
    guide = (root / "AGENTS.md").read_text(encoding="utf-8")
    assert guide.startswith("# My notes\n\nKeep this.\n")
    assert guide.count(GUIDE_BEGIN) == 1 and guide.count(GUIDE_END) == 1


def test_find_workspace_walks_up(project):
    nested = project.workspace.root / "a" / "b"
    nested.mkdir(parents=True)
    assert find_workspace(nested).root == project.workspace.root


def test_find_workspace_outside_a_project(tmp_path):
    with pytest.raises(BandroomError) as exc:
        find_workspace(tmp_path)
    assert exc.value.code == "NOT_A_PROJECT"


def test_the_home_cache_is_not_a_project(tmp_path):
    # ~/.bandroom holds the shared soundfonts; folders under home must not walk up into it.
    home = tmp_path / "home"
    (home / ".bandroom" / "soundfonts").mkdir(parents=True)
    work = home / "Documents" / "code"
    work.mkdir(parents=True)
    with pytest.raises(BandroomError) as exc:
        find_workspace(work)
    assert exc.value.code == "NOT_A_PROJECT"

    # ...and a song can still be created right there.
    assert create_project(home, title="Home Song").workspace.root == home.resolve()
    assert find_workspace(work).root == home.resolve()
