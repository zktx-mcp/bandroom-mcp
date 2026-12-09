# Bandroom project

This folder is a Bandroom project: one song. Use the `bandroom` MCP tools for this project. The local server settings are in `.mcp.json`.

- If the `bandroom` tools are missing or fail to start, ask the person to run `bandroom doctor` in this folder and follow what it says.
- Call `join` first: it tells you which agent you are, your role, and the state of the song.
- Read the song with `get_state`. Ask for `detail="song"`, `detail="track"`, `detail="section"`, `detail="notes"` or `detail="clip"` only when you need more; before changing a clip, read it with `detail="clip"`.
- When the person says "this part", "here" or "the selected part", call `get_selection`: it returns the tracks and bars they selected in the studio.
- Before writing or changing music, read `get_guide`: how to use the tools, what a song can express, and how to make the notes sound played rather than mechanical.
- `common.mid` in this folder is rewritten after every change; the person takes it to a DAW. `export_midi` writes an earlier state to a separate file.
- Keep every file you make for this song inside this folder. Bandroom keeps nothing about the song anywhere else.
- Never edit files in `.bandroom/` directly. Every change goes through the tools so it is recorded, and `revert` can undo it.
- The person and other agents leave tags and memos on parts of the song. Before changing a part, read its tags (`get_tags`); when the person gives a direction meant to last, write it as a tag (see `get_guide('tags')`).
- Errors say where the problem is and usually give a `hint` with the next step. Follow it before trying something else.

## Studio

The person sees and hears the song in a local web page, selects tracks and bars to talk about, tags them and writes memos, changes instruments, locks tracks you should not change, and undoes or redoes changes there.

- When they ask to see or hear the song, start the studio in the background: `bandroom studio` in this folder. If `bandroom` is not on PATH, use the Python from `.mcp.json`: `<python> -m bandroom studio`.
- It prints the address (`http://127.0.0.1:<port>/`). Open it for them if you have a browser tool; otherwise give them the address.
- If you started one earlier in this session, open the same address again instead of starting another. A second one takes the next free port.
- The song plays with the soundfonts in this folder's `soundfonts/`. Tracks play from the default one (the first `.sf2` or `.sf3` file, in alphabetical order, directly in `soundfonts/`) unless they name another; the person may add more, also in folders, and pick a track's sound in the studio. `bandroom init` downloaded the default one; if it is missing, `bandroom connect` downloads it again. If the studio says `NO_SOUNDFONT`, pass its hint to the person.
- The studio's **Download RMIDI** saves the song with the sounds it uses inside (`.rmi`). Before sharing one, the person should check that the soundfonts' licenses allow it.
