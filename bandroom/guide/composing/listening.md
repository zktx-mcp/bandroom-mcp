# Listening: the common audio output

The person decides, separately for each project, whether you may listen. A new project starts with AI listening on; they turn it off or on again in the studio. While it is off, `listen` answers `LISTENING_NOT_ALLOWED` and gives no audio. Do not ask again if they decline. You cannot turn it on yourself.

A copied project folder does not inherit permission. Restoring a work or starting a draft keeps the project's setting. A missing or mismatched permission gives no audio. An unreadable one is an error. Bandroom checks permission before making the audio and again when preparing the reply. The connected app may send the audio to an external model.

## What `listen` gives

Call `listen` with song bars (`bars="9"` or `bars="9-12"`, counted over the song as in a performed read) whenever you need to hear them while composing, with the studio open or closed. You need no new instruction from the person each time.

The answer is JSON text followed by one WAV audio item: 48 kHz, stereo, 16-bit. The JSON gives:

- `work`: the id of the work the audio was made from (as `join` and `get_backups` name it). After a restore or a new draft, audio of another work is told apart by it.
- `revision`: the song revision it was made from.
- `bars` and `seconds`: the bars, and where they start and end on the song's time map.
- `frames`, `rate`, `channels`, `format` and `bytes`: what the audio is.
- `muted`: the `tracks` and `lyrics` the person switched off, left out of the audio.
- `vocals`: how each lyrics' render stands (`line`: `current`, with its `render` id; `stale`; `none`), and what it `needs` before it can be rendered.
- `sung`: the lyrics whose render added something to this audio's mix (current, not switched off, a volume above 0, not silent there). It says what the audio was given, not what you hear of it.
- `given`: the reminder of what Bandroom does and does not know.

The audio is the song as the studio's Play plays it from its beginning, cut to those bars: with each lyrics' current render at its mix, and without the tracks and lyrics the person switched off. Notes and pedals held from earlier bars carry into the first bar as they would in playback. The audio stops at the song's end. A stale or missing render is left out, and listening never renders: ask the person to render it, ask with `sing`, or work without it (see `singing`).

The audio is in that answer only. Bandroom keeps no copy and no list of what it gave: to hear bars again, call `listen` again. The studio uses the same saved mix and mutes. It asks the person what to do before playing with missing or outdated vocals. An unmuted instrument that lacks a required soundfont blocks both Play and `listen`. Check the affected tracks with the person.

Asking for many bars, or bars late in the song, takes longer: the whole song is played up to the last bar you ask for, within the call's time limit. A long answer may be more than your app accepts.

## What you may say

Bandroom knows that it made the audio and put it in its answer to your app. It does not know whether your app received the audio or passed it on, or whether you heard it.

- Say that you heard something only if you actually perceived the audio. Reading the JSON is not hearing.
- If your app gave you no audio, or you could not hear it, say so and work from the numbers (see `performed`).
- Keep apart what you read, what you heard and what the person heard. When you talk about what you heard, name the work, bars and revision, so the person can play the same passage.

Listening changes nothing else: your role, track owners and what you may edit stay the same.
