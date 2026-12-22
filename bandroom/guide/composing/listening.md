# Listening: the common audio output

The person decides, separately for each project, whether you may listen. They turn AI listening on or off in the studio. Without it, `listen` answers `LISTENING_NOT_ALLOWED` and gives no audio. Do not ask again if they decline. You cannot turn it on yourself.

## What `listen` gives

Call `listen` with song bars (`bars="9"` or `bars="9-12"`, counted over the song as in a performed read) whenever you need to hear them while composing, with the studio open or closed. You need no new instruction from the person each time.

The answer is JSON text followed by one WAV audio item: 48 kHz, stereo, 16-bit. The JSON gives:

- `output_id`: the number of this common audio output in the project. No other output ever has it.
- `revision`: the song revision it was made from.
- `bars` and `seconds`: the bars, and where they start and end on the song's time map.
- `frames`, `rate`, `channels`, `format`, `sha256` and `bytes`: what the audio is.
- `muted`: the `tracks` and `lyrics` the person switched off, left out of the audio.
- `vocals`: each lyrics' sung `line` in the song (`current`, with its `render` id; `stale`; `none`), and what it `needs` before it can be sung.
- `sung`: the lyrics whose sung line added something to this audio (current, not switched off, a volume above 0, not silent there). It says what the audio was given, not what you hear of it.
- `given`: the reminder of what Bandroom does and does not know.

The audio is the song as the studio's Play plays it from its beginning, cut to those bars: with each lyrics' current sung line at its mix, and without the tracks and lyrics the person switched off. Notes and pedals held from earlier bars carry into the first bar as they would in playback. The audio stops at the song's end. A stale or missing line is not sung: only the person can sing it again, in the studio.

Asking for many bars, or bars late in the song, takes longer: the whole song is played up to the last bar you ask for, within the call's time limit. A long answer may be more than your app accepts.

## What the person hears

The person can play every output released for you in the studio's AI listening window, by its `output_id`, as exactly the same audio. Outputs stay in the project after the person stops listening. When you talk about what you heard, name the `output_id`, so that they can play the same one.

## What you may say

Bandroom knows that it made the audio and put it in its answer to your app. It does not know whether your app received the audio or passed it on, or whether you heard it.

- Say that you heard something only if you actually perceived the audio. Reading the JSON is not hearing.
- If your app gave you no audio, or you could not hear it, say so and work from the numbers (see `performed`).
- Keep apart what you read, what you heard and what the person heard.

Listening changes nothing else: your role, track owners and what you may edit stay the same.
