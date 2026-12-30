# Listening: the common audio output

The connected app may send the audio `listen` gives to an external model. Bandroom gives it only when you ask, and only while the project folder still holds the project it was made from.

## What `listen` gives

Call `listen` with song bars (`bars="9"` or `bars="9-12"`, counted over the song as in a performed read) whenever you need to hear them while composing, with the studio open or closed. You need no new instruction from the person each time.

The answer is JSON text followed by one WAV audio item: 48 kHz, stereo, 16-bit. The JSON gives:

- `work`: the id of the work the audio was made from (as `join` and `get_backups` name it). After a restore or a new draft, audio of another work is told apart by it.
- `revision`: the song revision it was made from.
- `bars` and `seconds`: the bars, and where they start and end on the song's time map.
- `frames`, `rate`, `channels`, `format` and `bytes`: what the audio is.
- `muted`: the tracks the person switched off, instrument and vocal, by name, left out of the audio. A new vocal track is switched off until the person switches it on.
- `vocals`: each vocal `track` and how its render stands (`line`: `rendered`, with its `render` id, or `none`), and what it `needs` before it can be rendered.
- `sung`: the vocal tracks whose render added something to this audio's mix (rendered, not switched off, a volume above 0, not silent there). It counts the render itself, not the effects: they ring out as one for every track, so bars after a sung line can hold its reverb or echoes while `sung` leaves its track out. It says what the audio was given, not what you hear of it.
- `given`: the reminder of what Bandroom does and does not know.

The audio is the song as the studio's Play plays it from its beginning, cut to those bars: with each vocal track's render at its mix and sent into the song's effects, whatever changed since it was rendered, and without the tracks the person switched off. Notes and pedals held from earlier bars, and what the effects still hold of them and of earlier singing, carry into the first bar as they would in playback. The audio stops at the song's end. A vocal track switched on with no render is left out (`vocals` says so), and listening never renders: work without it, ask with `sing` when rendering is within what the person asked of you, or ask the person (see `singing`).

The audio is in that answer only. Bandroom keeps no copy and no list of what it gave: to hear bars again, call `listen` again. The studio uses the same saved mix and mutes. It asks the person what to do before playing with vocal tracks switched on that have no render. An unmuted instrument track whose notes need a sound that cannot be played, its own or that of a track it shares a channel with, stops Play, `listen` and the WAV file; `needed_by` names it (see `SOUNDFONT_MISSING` in `errors`). Check the affected tracks with the person.

Asking for many bars, or bars late in the song, takes longer: the whole song is played up to the last bar you ask for. Bandroom gives the engine a fixed time plus the song's length up to there, so the length of a song alone does not refuse it; an engine that has not ended by then gives `ENGINE_FAILED`. Your app may stop waiting sooner, or not accept a long answer.

## The finished song as a file

When the person asks for the finished song as audio, `export_wav` writes the whole song, as `listen` would give it, to `common.wav` in the project folder; the answer names the file and says what it was made of, with no audio in it. A `common.wav` already there is replaced only when the person chooses Replace in a dialog on this computer; otherwise it stays and the answer is `EXPORT_FAILED` (see `errors`). The person's **Download WAV** in the studio is theirs alone: the same audio, saved by their browser, with nothing written in the project and no Replace dialog.

Unlike `listen`, both refuse while vocal tracks switched on have no render, rather than leave them out: `VOCALS_NOT_RENDERED` names them until each is rendered (`sing`, or the person's **Sing**) or switched off by the person. A refusal or `EXPORT_FAILED` means no file was written. If no answer comes (your app stopped waiting), the export may still finish or still be asking the person: tell them, and check with them before exporting again; never repeat it on your own.

## What you may say

Bandroom knows that it made the audio and put it in its answer to your app. It does not know whether your app received the audio or passed it on, or whether you heard it.

- Say that you heard something only if you actually perceived the audio. Reading the JSON is not hearing.
- If your app gave you no audio, or you could not hear it, say so and work from the numbers (see `performed`).
- Keep apart what you read, what you heard and what the person heard. When you talk about what you heard, name the work, bars and revision, so the person can play the same passage.

Listening changes nothing else: your role, track owners and what you may edit stay the same.
