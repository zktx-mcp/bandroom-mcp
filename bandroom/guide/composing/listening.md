# Listening: the common audio output

The connected app may send the audio `listen` gives to an external model. Bandroom gives it only when you ask, and only while the project folder still holds the project it was made from.

For the original recording or a separated stem, use `listen_source` only within the creator’s delegation after explaining possible disclosure to the model provider. See `transcription`.

## What `listen` gives

Call `listen` with song bars (`bars="9"` or `bars="9-12"`, counted over the song as in a performed read) whenever you need to hear them while composing, with the studio open or closed. You need no new instruction from the person each time.

The answer is JSON text followed by one WAV audio item: 48 kHz, stereo, 16-bit. The JSON gives:

- `work` and `file` identify the work and file this audio came from. To hear a reference without changing the editing target, pass its filename as `file` to `listen`.
- `revision`: the song revision it was made from.
- `bars` and `seconds`: the bars, and where they start and end on the song's time map.
- `frames`, `rate`, `channels`, `format` and `bytes`: what the audio is.
- `muted`: the tracks the person switched off, instrument and vocal, by name, left out of the audio. A new vocal track is switched off until the person switches it on.
- `vocals`: each vocal `track` and how its render stands (`line`: `rendered`, with its `render` id, or `none`), and what it `needs` before it can be rendered.
- `sung`: the vocal tracks whose render added something to this audio's mix (rendered, not switched off, a volume above 0, not silent there). It counts the render itself, not the effects: they ring out as one for every track, so bars after a sung line can hold its reverb or echoes while `sung` leaves its track out. It says what the audio was given, not what you hear of it.
- `given`: the reminder of what Bandroom does and does not know.

The audio is the song as the studio's Play plays it from its beginning, cut to those bars: with each vocal track's render at its mix and sent into the song's effects, whatever changed since it was rendered, and without the tracks the person switched off. Notes and pedals held from earlier bars, and what the effects still hold of them and of earlier singing, carry into the first bar as they would in playback. The audio stops at the song's end. A vocal track switched on with no render is left out (`vocals` says so), and listening never renders: work without it, ask with `sing` when rendering is within what the person asked of you, or ask the person (see `singing`).

The audio is in that answer only. Bandroom keeps no copy and no list of what it gave. To hear bars again, call `listen` again. The studio uses the same saved mix and mutes. It asks the person what to do before playing with unmuted vocals that have no render. Play, `listen` and WAV export check soundfonts for the instruments included in their mix across the whole song, even for a bar range. An included track may need a sound selected by an excluded track on the same channel. See `needed_by` under `SOUNDFONT_MISSING` in `errors`.

Asking for many bars, or bars late in the song, takes longer: the whole song is played up to the last bar you ask for. Bandroom gives the engine a fixed time plus the song's length up to there, so the length of a song alone does not refuse it; an engine that has not ended by then gives `ENGINE_FAILED`. Your app may stop waiting sooner, or not accept a long answer.

## Save one WAV on request

Use `export_wav()` for the whole mix. For a passage give song `bars` as for listening. For a selection of tracks give `tracks`, a nonempty list of instrument or vocal track names. Combine the two, for example `export_wav(bars="9-12", tracks=["Piano", "Lead vocal"])`. Omit `bars` to keep the full song length. The file contains one stereo mix. Notes, pedals and effect tails carry over from earlier bars of the chosen tracks. The audio ends with the last requested bar. Shared controls still apply.

For a marked passage check `get_selection` on the intended work. Recheck the target if `song_changed_since` is true. For “these bars of the whole mix” use only `bars`, even when the selection names tracks. Never infer export scope from Studio focus or Mix picks.

Without `tracks`, saved mutes apply even when you give `bars`. With `tracks`, the file includes exactly the named tracks, even ones muted in Studio. Use the requested list directly without checking or changing mutes. A new vocal starts muted and rendering leaves it that way. You can still export its recording by name.

Tell the person which work, bars and tracks you will save. Every mix of that work uses the same WAV path in `exports/`, so a passage can replace a whole song. Only the person's **Replace** in the local dialog allows this. Studio's **Download WAV** always gives the whole mix to the browser for saving.

Both file paths require a recording for every included vocal, even for one bar. `VOCALS_NOT_RENDERED` names those missing a recording. The person can use **Sing** or choose a different scope. A mute excludes a track only when no track list is given. Request `sing` only when delegated. A file request alone authorizes no render, mute change or upload. If nothing was written and you can resolve the cause within the request, continue the export once resolved. If the person declined replacement, stop. If the app stops waiting, the export may still finish. Report the uncertainty and check the outcome with the person before any retry.

Check and report the returned `path`, `file`, `work`, `revision`, `bars`, track lists and any `warnings`. The reply has the audio details above without an attachment or `given`. In the reply, `tracks` lists the included tracks, even if quiet in those bars. `excluded` lists tracks outside the selection. `muted` lists all saved mutes in the work and can overlap `tracks` or `excluded`. `vocals` describes every vocal in the work. Only `sung` reports which recordings contributed directly in these bars.

## What you may say

Bandroom knows that it made the audio and put it in its answer to your app. It does not know whether your app received the audio or passed it on, or whether you heard it.

- Say that you heard something only if you actually perceived the audio. Reading the JSON is not hearing.
- If your app gave you no audio, or you could not hear it, say so and work from the numbers (see `performed`).
- Keep apart what you read, what you heard and what the person heard. When you talk about what you heard, name the work, bars and revision, so the person can play the same passage.

Listening changes nothing else: your role, track owners and what you may edit stay the same.
