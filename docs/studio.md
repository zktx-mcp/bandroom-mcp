# Work in Studio

[Getting Started](../README.md#getting-started) · [Projects and updates](projects.md) · [Glossary](../bandroom/guide/composing/words.md)

## Compare works

Choose a filename when Studio opens. To see a second work, open **Works** and choose its filename to open it in a new tab. If your desktop app cannot open the link, ask your assistant to show that file in the embedded browser. A single work opens directly. Use the folder, filename and song title in the header to check which one you’re hearing. Tell your assistant which filename to edit and which to read for comparison. Switching tabs leaves its assignment alone.

**Lock work** protects the whole song across tabs, assistant connections and reopening. Neither you nor the assistant can edit music, change track locks, render vocals or mark new save points while it’s locked. You can still mark bars, use memos, change mutes, play, export and request a copy. Mutes affect listening and WAV files made without a track list. Only you can **Unlock work**. Each track keeps its own lock.

## Choose a sound or mark a passage

**Track** and **Mix** show the same arrangement. Each instrument or vocal has a unique name and one row in creation order. Renaming it keeps its place and settings. Click a lane to jump to a bar or drag to move the playhead. Switching views keeps your position and mutes. Play follows the playhead in the arrangement. Scroll sideways or open a marked passage to browse while listening. The arrangement follows again the next time you press Play.

- In **Track**, click an instrument name to see its notes and automation. Use **Automation** to show or hide the track and song curves. Click the sound to search and preview. Stop playback before applying a sound. **Use this sound** sets the starting instrument and keeps later changes. If the track skips that setting, you can still preview sounds. To change a MIDI program, ask your assistant to edit it. Unlock the track first if needed. If the soundfont changes, reopen the list before choosing.
- Click the padlock in either view to prevent the assistant from editing that track's contents. Click again to unlock it. The padlock above the tracks locks all of them, or unlocks them if all are locked. A dash marks a partial lock. While the work is unlocked, you can still mix a locked track, and changes to the arrangement can affect how it plays.
- Use **Select bars** to choose tracks and a range, or **Shift+drag** across bars and lanes. **Shift+click** marks one bar. **Copy** gives the filename and track ranges for chat. The assistant can read these marks with `get_selection`. Focusing a track or picking names in Mix keeps your marks and does not tell the assistant which bars you mean.
- Choose **Memo**. Use the marked bars, enter different bars or choose the whole song. Name the parts in your text. Enter a title, a note or both. Press **Save** or **Cmd/Ctrl+Enter**. **Cancel** leaves the selection in place. The assistant can read and reply to [tags and memos](../bandroom/guide/composing/tags.md).

Click a memo icon on the ruler to see discussions covering that bar. Expand one to highlight its bars and read or reply. **All bars** also shows whole-song discussions and those with missing bars. **Move** changes the location of the whole discussion. Deleting the first memo keeps replies under the title. Use the deleted filter to restore a tag or individual memo. On narrow screens switch between **Memos** and the current view below the tracks.

### Instrument files

Bandroom tries to download MuseScore_General (MIT) and its license at setup or on retry. It checks the expected size and hash before saving a download and never overwrites an existing file. Other runtime downloads require consent and cover the [singing engine](#the-singing-engine) or local WAV transcription and stem separation components.

You can supply your own soundfonts in `resources/`. The first eligible `.sf2`, `.sf3` or `.dls` by name directly in that folder is the default. Adding another file won't change the sound of an existing track.

A soundfont doesn't say whether it follows General MIDI, the common numbering of 128 instruments. The supplied one does. If yours does too, tell the assistant so. Sounds you choose from it after that are grouped by instrument family and answer to General MIDI names. Pitched sounds have mix defaults by family. The drum names beside the keys of such a drum track are General MIDI's: a kit the track changes to later may have other sounds there. For an unmarked soundfont, Bandroom shows the file’s own sound names and gives pitched sounds the same neutral mix defaults. Imported parts and tracks that skip the starting instrument send only the mix levels you set explicitly. Written MIDI controllers still apply.

If a selected file is missing, unreadable or replaced, restore it or choose a sound again. To hear the rest without it, mute the tracks marked **cannot be played**: tracks that share a channel can need the same sound. See [Soundfonts and instruments](../bandroom/guide/composing/instruments.md).

## Balance the mix

In **Mix**, pick one name for **Volume**, **Pan** and **FX sends** (reverb, chorus and delay). Vocals share the song's effects with the instruments, and their pan and sends respond as an instrument's do when nothing else sets them: **Pan** is fully to one side about halfway from the center. A soundfont, automation or an insertion effect can change that for an instrument. If the reverb or chorus is too subtle with the sends up, ask your assistant about the song's reverb or chorus gain, or the level the effect returns at. Both change other tracks too, and the gain does not change what a GS insertion effect sends on. The line under the sends says which of the song's effects each one reaches at the playhead. Point at it on an instrument to see what an insertion effect changes. Pick several names for **Linked volume**. Drag the slider or drag a picked row's volume sideways. Start with a nonzero part. Dragging an unpicked row's volume picks just that part. **Select all** and **Clear** affect Mix picks only.

Release to save one edit or press **Escape** during the adjustment to cancel. Instrument automation can override a base level, even zero. See the [mix guide](../bandroom/guide/composing/mix.md#mixing-in-the-studio) for range selection, scaling limits and when you'll hear changes.

A crossed-out speaker means the track is muted. The top speaker controls all tracks. It shows one wave for a partial mute and a question mark when Studio cannot read the mute state. Mutes persist across sessions and apply to playback, AI listening, Studio downloads of WAV files and assistant WAV exports without a track list.

## Add singing

1. Put your voicebank and any pronunciation files inside `resources/`: a Classic UTAU voicebank, or a DiffSinger one with a compatible vocoder. A song can use both types, one voicebank to a track. Bandroom supplies none of these files. Keep each folder's internal layout intact and avoid hidden names and links.
2. Ask the assistant to check the available voices and matching vocoders with `get_voices`. Choose a voice, and for a DiffSinger one a vocoder, then ask it to create a vocal track, write the lyrics and fit them to a melody on an instrument track. That instrument is the guide. You can mute or lock it without stopping the vocal. For a choir, use separate vocal tracks.
3. In **Track**, open **Lyrics** if it is closed. Click the vocal track’s name or select its words. Check the words and guide notes. A visible caption alone does not select a vocal for rendering. A current fit must include at least one sung note.
4. Check [the singing engine](#the-singing-engine) in **Studio status** beside **Play**. If it’s missing, review the download and approve it in conversation or Studio. Once the engine is ready, press **Sing** with the intended track’s name. Keep Studio running while it renders the whole track. The progress dialog blocks Studio controls and the render cannot be paused or canceled. If the vocal inputs change during rendering, Studio discards the result. Only you can confirm changed synthesis files.
5. Look for the waveform, then click the vocal track's speaker to unmute it. New vocals start muted. Mute the guide to hear the vocal without its guide instrument. Press **ⓘ** to see what the kept render was sung with and anything the engine could not sing as chosen or written.

After changing the melody, ask the assistant to refit the words. Press **Sing** again to hear changes. The caption follows the written words, while playback keeps the previous recording until a new render succeeds. The assistant can also request a render with Studio open. See [Singing](../bandroom/guide/composing/singing.md) for render requests, pronunciation, timing and what happens if a vocal has no recording.

### Shape how it is sung

Ask the assistant for what you want to hear, such as "follow how the guide swells", "slide into the last word" or "less vibrato in bar 12". It writes the vocal's level, pitch and voice note by note, and can take what the guide plays as a start. Press **Sing** to hear it. Later guide edits leave those directions stored on the vocal. Ask again to start over from the guide.

**ⓘ** shows the expression written now and what the engine received for the saved recording. It follows changes while open. Each section has its own directions, and a copied chorus can be sung another way. Putting another section in a section's place can leave directions on the original notes, even on a locked vocal whose words still fit. Check the entries kept for notes the vocal no longer sings. Your recording stays the same, but the next render omits those directions.

Only listening tells what is heard. A voice takes only some controls. When it can't take one you asked for, the render is refused with the reason and the last recording stays. See [Expression](../bandroom/guide/composing/expression.md).

### Check voice files

The [lyrics guide](../bandroom/guide/composing/lyrics.md#voicebanks-and-vocoders) explains which folders Bandroom recognizes and how it compares a DiffSinger voicebank with a vocoder. A listed language doesn't guarantee the voice can pronounce every word. See [How words are said](../bandroom/guide/composing/singing.md#how-words-are-said) and [What sings a track](../bandroom/guide/composing/singing.md#what-sings-a-track).

Some languages, and Chinese lyrics written in characters, need pronunciation data that Bandroom doesn't supply. The assistant can name it from `get_voices`. If Studio reports `CANNOT_SING`, check the named words or files with the assistant before trying again.

### Compare a recording

For local analysis on a Mac, use Apple silicon with arm64 Node.js and macOS 13.3 or later. Bandroom also builds the analysis program for Windows x64 and Linux x64. The two features share a CPU program. Transcription uses Dettato F16 and separation uses HTDemucs Q8. You can use either on its own. Ready means the required files are present and verified. Check the run result separately.

Ask the assistant to check [WAV transcription or stem separation](../bandroom/guide/composing/transcription.md). To prepare missing components, review the offer in Studio status and choose **Download transcription** or **Download separation**, or agree in conversation. Keep your assistant connected during local background analysis. You can continue working. Ask the assistant to check the result on that connection. For separation, play the four estimated WAV files in your usual player. Ask for a MIDI draft of just the stem you want or the original recording. Preview before importing selected parts. Listen to the original passage at the times your assistant gives you in your usual player, then play the corresponding bars in Studio. Only you can unlock an imported part for editing.

### The singing engine

The singing engine, OpenUtau, runs locally and sings Classic UTAU and DiffSinger voicebanks that include a `character.txt`. There is a build of it for Macs with Apple silicon, Windows x64 and Linux x64. Open **Studio status** beside **Play** to check readiness or prepare the engine before adding a vocal. If it’s missing, review the build, download size and terms. Choose **Download OpenUtau** or agree in conversation with your assistant. Either action is enough. Asking for singing alone gives no consent. Close status to continue without downloading.

Bandroom downloads the build for your computer in the background from its GitHub release and checks its size and hash before unpacking it. Every project of your account then shares it, and it works offline. It is kept in the `bandroom-mcp` folder of your user cache folder: `~/Library/Caches` on a Mac, `%LOCALAPPDATA%` on Windows, `$XDG_CACHE_HOME` or `~/.cache` on Linux. Delete that folder while Bandroom is closed to free the space. Downloading again requires your consent.

If the singing engine is unavailable, **Sing** and **Render and play** are off. You can still compose, change mutes and use the recordings already made. A vocal that is unmuted but has no recording still holds up Play and **Download WAV** until you mute it or can render it, and AI listening leaves it out. The engine never changes a mute, whether it is missing or becomes ready.

Keep the server that started the download running until the engine is ready. A download or cache failure shows a warning beside Play. If the download fails or is interrupted, check status, follow the guidance and approve a retry in conversation or Studio. Restarting never retries. If the engine's folder is there but incomplete, or your account may not read it or run the program, Studio names the folder and Bandroom leaves it as it is, including any library you replaced in it. Put the file or the permission back, or move the folder elsewhere and approve a fresh download.

## Export your song

Open **Download** to see the three formats and their availability.

| Format | How to save it | What you get |
|---|---|---|
| MIDI | **Download MIDI** or ask for a MIDI file. The assistant can also export a past revision or selected instrument tracks to `exports/`. | Conductor and instrument tracks for a sequencer or DAW. No soundfont required. |
| RMIDI | **Download RMIDI** in Studio. | MIDI with a sound bank. Even muted tracks need their soundfonts. Studio reports any bank or kit number changes. Check playback in your target player and the licenses before sharing. |
| WAV | **Download WAV** for the whole song, or ask the assistant for the whole mix, specific bars, named tracks or both. | One 48 kHz stereo 16-bit mix. Naming tracks includes only those tracks, even muted ones, without changing any mutes. Otherwise your mutes apply. Every included vocal needs a recording. A passage uses the same export path as the whole song. |

Both MIDI formats carry lyric events, without the recorded vocals. Neither carries Bandroom’s single-key bends, its `spessa1` reverb type or the Studio synthesizer’s own settings, so other players play the song without them. The RMIDI report and the assistant's MIDI export list the ones a song uses. Studio downloads use your app's browser save controls. Assistant exports go into `exports/`, named after the work file. For `song.bandroom`, look for `song.mid` or `song.wav`. A past MIDI export goes under a revision subfolder such as `at-000003/`. Only **Replace** in the local dialog permits overwriting an existing file. Replacing the source file during confirmation stops that export. Changing tabs does not.

Keep your original soundfonts. Other players may interpret pan and effects differently. Check the exported file in the player you intend to use, especially in these cases.

- With custom GS messages that send the same instrument choice to both rhythm and melody parts, Bandroom refuses RMIDI when only a new program number for that choice would resolve a conflict.
- A song that needs more than 16 MIDI channels uses several MIDI ports. Studio and Bandroom's WAV play all of them. A player that doesn't read ports plays them on the same 16 channels, so parts take over each other's sounds. Ask the assistant which ports a song uses, or to keep it on port 1.
- Studio's synthesizer ignores linked modulators when loading SF2 files. Their effect can be missing from playback and RMIDI alike.

Ordinary MIDI keeps your instrument numbers. Load the original sounds separately in a player that supports their features. Choose WAV to keep the Studio mix, including any limitations you heard there.

An assistant can request a passage without exporting a file. Bandroom keeps no copy of the audio it returns. [AI listening](../bandroom/guide/composing/listening.md) explains what the app receives, which parts are included and why delivery alone cannot establish what the assistant heard.
