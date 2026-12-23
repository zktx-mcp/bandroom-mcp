# Bandroom project

This folder is a Bandroom project: one song. Use the `bandroom` MCP tools for this project. The local server settings are in `.mcp.json`.

- If the `bandroom` tools are missing or fail to start, run `bandroom doctor` in this folder yourself and follow what it says. Ask the person only for what is theirs to do: approving the MCP server in their app, or restarting it.
- Call `join` first: it tells you which agent you are, your role, the state of the song and the active work it is the song of (`Work/work.bandroom`; `get_backups` lists the numbered backups beside it). When an answer says `work_replaced`, read the song again (`get_state`) before changing it: changes are refused until you do.
- Reference material the person brings in is in `Library/`; the soundfonts, voicebanks and vocoders the song plays and sings with are in `Resources/`.
- Read the song with `get_state`. Use `detail="song"`, `detail="track"` or `detail="section"` for settings. Use `detail="notes"` for section notes and `detail="performed"` with `bars` for timing and available synthesizer values. Read `detail="clip"` before changing a clip.
- When the person says "this part", "here" or "the selected part", call `get_selection`: it returns the tracks and bars they selected in the studio.
- Before writing or changing music, read `get_guide`: how to use the tools, what a song can express, and how to make the notes sound played rather than mechanical.
- If the person lets an AI listen in this project (in the studio), call `listen` with `bars` whenever you need to hear part of the song; it gives the common audio output as WAV audio in that answer only, the same as the studio's Play plays for those bars. Without that, it refuses with `LISTENING_NOT_ALLOWED`. Say you heard something only if you actually heard the audio (see `get_guide('listening')`).
- No MIDI file is written until someone asks for one. When the person wants a file, call `export_midi`: it writes `common.mid`, or with `at_revision` that revision to `exports/`, and answers with the revision the file holds. If a file is already there, a dialog on this computer asks the person whether to replace it; if they do not choose Replace, the file stays as it was and the answer is `EXPORT_FAILED`. Tell them; do not retry on your own.
- Keep every file you make for this song inside this folder. Bandroom keeps nothing about the song anywhere else.
- Never edit files in `.bandroom/` or `Work/` directly. Use the MCP tools for changes. `revert` acts on the song. Tags and memos have separate delete and restore tools.
- The person and other agents leave tags and memos on parts of the song. Before changing a part, read its tags (`get_tags`); when the person gives a direction meant to last, write it as a tag (see `get_guide('tags')`).
- Errors say where the problem is and usually give a `hint` with the next step. Follow it before trying something else.

## Studio

The person sees and hears the song in a local web page, selects tracks and bars to talk about, tags them and writes memos, changes instruments, locks tracks you should not change, and undoes or redoes changes there. In its **AI listening** window they turn AI listening on or off.

- When they ask to see or hear the song, start the studio in the background: `bandroom studio` in this folder. If `bandroom` is not on PATH, use the Node.js and the Bandroom entry `.mcp.json` names: `<command> <first of args> studio`.
- It starts a local server and prints the address (`http://127.0.0.1:<port>/`); it opens no browser. Open that address only in your app's embedded browser, never in an external browser. If you cannot, tell the person, and do not offer an external browser instead.
- If you started one earlier in this session, open the same address again instead of starting another. A second one takes the next free port.
- `listen` does not need the studio: Bandroom's server makes the audio, with the studio open or closed.
- A sound chosen without naming a soundfont is taken from the first eligible `.sf2` or `.sf3` file by name directly in `Resources/`; files in subfolders can be chosen by path. The track keeps the soundfont its sound was taken from, by path and content: files added, renamed or put in its place later never change it. While that file is gone or another one, the track is not played or heard, and Play and `listen` name it: the person can switch it off to hear the rest, put the file back, or have its sound chosen again. Ordinary MIDI export does not need the soundfonts. If `bandroom init` could not download its default soundfont or that soundfont's license, `bandroom connect` downloads the soundfont again only when there is no default file, and its license whenever that soundfont is there without it. Pass any `NO_SOUNDFONT` hint to the person.
- **Download RMIDI** packages MIDI and a sound bank in an `.rmi` file. The studio checks the file when the person requests it and shows any number changes or why it could not supply the file. A song read cannot confirm a download or save. Ask the person to check the result in the intended player and the soundfont licenses before sharing it.
