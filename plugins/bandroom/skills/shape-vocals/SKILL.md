---
name: shape-vocals
description: Shape or assess how the singing sounds in a Bandroom song. Use when someone asks for a vocal melody or lyrics to be sung, a singing style such as ballad, pop, rock, R&B, jazz, folk or choral, accents, breaths or phrasing, a chorus, harmony, choir or singers taking turns, asks how the voice compares with its guide melody, or says a rendered voice sounds flat, rushed, robotic or unlike the melody.
---

# Shape the vocals

A vocal track follows an instrument track, its guide. The fit chooses which of the guide's notes this voice sings and puts the words on them. `write_expression` decides how the voice sings those notes. Rendering turns them into a voice.

Stay with what the person asked for. If they want you to listen, compare or suggest, change nothing: tell them what you find and offer the change. If they asked for a change, make it without asking again, and use only the sections below that it needs.

Read the words and the melody first (`get_state` with `detail="lyrics"` and `detail="melody"`), and the person's tags. Take the feeling of the song from what the person has said and from the words. Ask only when two readings would lead you to sing it differently.

## 1. Choose a guide sound for the role

For a new guide with no sound chosen yet, offer one that behaves like the voice it stands for:

- **Slow lead:** a solo vocal sound that can swell and bend while it holds.
- **Fast or rhythmic lead:** a sound with a clear start, so the placement of each syllable is easy to hear.
- **Harmony:** a softer sound than the lead, different enough to follow on its own.
- **Choir:** an ensemble vocal sound with a gentle start.

Play a new guide as a singer would, with a shape for each phrase. Some vocal sounds need the breath controller (CC 2) from the first note to be heard. See "A guide that plays like a voice" in `get_guide("expression")`. Keep an existing guide, and a sound the person chose, as they are.

## 2. Phrase the words

Read the line as speech first. The syllables a speaker would stress belong on strong beats, longer notes or higher notes.

Mark where the singer breathes: usually at the end of a thought, not at each bar line. End the note before it early enough for the breath to be heard. The next word's opening consonant uses part of that gap. Singing ahead of or behind the beat also belongs in the guide's notes.

In a melody you are writing, settle these before you fit the words with `get_guide("lyrics")`, because changing the notes later means fitting them again. In a melody the person already has, offer the change to its notes or words unless they asked for one.

## 3. Give the voice a style

The genre is a starting point. The person's own reference, words and taste come first.

| Style | Try first |
|---|---|
| Ballad | Long lines that grow toward one word. Soft starts, a breathier verse, vibrato that arrives late on held notes. |
| Pop | A close, light verse and a firmer chorus. Clear word starts, a short slide into a few key words, tidy endings. |
| Rock | Strong accents on the words that drive the beat. More tension, straighter held notes, a fall at the end of a shout. |
| R&B, soul | Slides between notes, a word carried over several notes, a relaxed place behind the beat, vibrato at the end of a phrase. |
| Jazz | Conversational timing and light consonants. Start a held note straight and let the vibrato come in as it fades. |
| Folk | Stress as in speech, small changes in loudness, little vibrato. |
| Choral | An even tone, slow swells, little sliding. All parts breathe and end words together. |

Pick the one or two phrases that matter most and shape those first. Leave some notes plain so the shaped ones stand out. If the guide already plays the swell or accent you want, carry it over once with `from_guide` instead of adding a second one.

A voicebank takes only some controls, and one with a pitch model adds its own slides and vibrato. Check what this voice takes with `get_voices`, then choose among those controls with `get_guide("expression")`. If it cannot do what the person asked, say so and offer the nearest thing it can do.

## 4. Build choruses, harmonies and exchanges

Each vocal track sings one note at a time, so give each singer a track and choose what each one is for:

- **Bigger chorus:** add a voice only where the song should open up. A quiet harmony on the last line can do more than one all the way through.
- **Harmony:** follow the chords instead of keeping one fixed distance from the lead. Move by small steps and avoid crossing over the lead. Give it less accent, vibrato and slide than the lead.
- **Taking turns:** fit each singer only to their own lines. Let one finish before the next begins, unless an overlap is the point of the exchange.
- **Choir:** share vowels, breaths and word endings. Vary the voices, or their accents, a little.

Get the lead right first. Then add one voice at a time and check that the words are still clear.

## 5. Render

Render with `sing` when that is within what the person asked. Otherwise ask. It needs Studio open in the app. A new vocal track starts muted, so ask the person to switch it on once it is rendered. See `get_guide("singing")`.

If `sing` refuses because the track or the singing engine is not ready, there is no request to wait for. Deal with the reason it gives. The guide says what other errors leave behind. Otherwise follow your own request by its `id`, as long as the same work is open. While it is unfinished, read the track again a few times at most, then tell the person where it stands. If the track shows another request by then, you cannot tell how yours ended.

Tell the person how your request ended. That does not tell you whether the track has singing to hear: section 6 does.

## 6. Compare the voice with its guide

1. **Know what there is to judge.** The track's `line` says whether it has a render, whatever became of a request:
   - `rendered`: `current` is the render it has. `given` says what that one was sung with. Words, notes or expression changed since then are not in it, so tell the person when that is so. If `given` could not be read, say you do not know. `current` is your new singing only if your request ended as `kept`, and even then the person may have rendered the track again since.
   - `none`: there is no singing to compare yet. Say so, and what the track needs first.
   - `unreadable`: you cannot tell whether there is any. Say so.
2. **Compare only the notes this voice was given.** A guide can hold chords, other singers' lines or notes with no words. Those are not missing from the voice.
3. **Hear them apart** on the same few bars. Ask the person to mute one and then the other, and `listen` each time. Its reply names the render it used. If you cannot hear audio, compare the notes with what the render was given, say that is what you did, and ask the person what they hear.

Listen in this order:

- **Words:** can you follow them? If not, look first at note lengths, breaths and pronunciation.
- **Timing:** does each syllable land where its note does?
- **Line:** does the voice rise, peak and rest as intended? Is something the guide plays missing, or exaggerated?
- **Tone:** does the style fit these words?

If you were asked to improve the singing, correct the first one that is wrong, on those notes only, and render again. A new render replaces the track's last one. When the person wants to keep both readings, put the other one on a second vocal track.
