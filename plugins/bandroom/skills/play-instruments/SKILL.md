---
name: play-instruments
description: Choose sounds for a Bandroom song and make its instrument parts sound played. Use when someone asks to write or add a part such as piano, bass, strings, winds or drums, to try, suggest or change an instrument's sound, or says a part sounds stiff, flat, mechanical or lifeless.
---

# Play the instruments

Start from what the part does for the song. Read the song with `get_state` and the person's tags with `get_tags`. If you have not worked with these tools in this conversation, read `get_guide("tools")` first.

Stay with what the person asked for. If they want you to listen, compare or suggest, change nothing: tell them what you find and offer the change. If they asked for a change, make it without asking again, and use only the sections below that it needs. A new sound leaves the notes as they are, and a new way of playing keeps the sound.

## 1. Give the part a job

Say in one sentence what the part adds: carries the tune, moves the harmony, keeps the pulse, answers the voice or fills the room. Look at what already plays in those bars and register. Leave space where another part leads, above all under a sung line.

## 2. Choose the sound by how it must move

Search the song's soundfonts with `get_sounds` and pick by the job:

- A long line that grows and fades needs a sound that keeps changing while a note is held.
- A quick or rhythmic part needs a clear start and a short ending.
- A background part needs a softer edge than the part in front of it.

Names alone do not tell you how a sound behaves. See `get_guide("instruments")`.

- **The person wants to try sounds:** suggest two or three and what to listen for. In Studio's **Track** view they can click the track's sound and preview others. Nothing changes until they choose one.
- **The person asked you to change the sound:** change it with `set_track` and judge it on the music the track already plays. Pick bars with soft, strong and held notes. Remember the earlier sound in case they want it back.
- **You are writing a new part:** write its first phrase, hear how the sound answers, then go on.

## 3. Write the music, then the playing

For a new part, write the notes first. Then shape them as that player would, with `get_guide("performance")` for each instrument's habits and `get_guide("automation")` for the curves:

- **Piano, guitar, harp, mallets:** the touch of each note carries the phrase. Voice the melody above the chord, vary the strength of repeated figures and let the phrase end lighter than its peak.
- **Bowed and blown instruments:** the line carries it. Shape the swell over the whole phrase instead of each note, bring vibrato in late on held notes and leave winds room to breathe.
- **Organ and pads:** the changes carry it. Hold common notes, move few voices at once and let the level or tone open slowly toward the next section.
- **Bass and drums:** the pattern of strong and weak notes carries it. Settle bass and kick together before adding fills.

Two cases to listen for:

- Some expressive sounds stay almost silent until the breath controller (CC 2) moves. If the first note is missing or too quiet, start that curve on the first note.
- A sustain pedal goes down or up in one step, and no pedal sounds unless a `sustain` curve writes it. If a piano sounds dry where it should ring, write one. If a pedal curve blurs a chord change, lift it at the change and press it again just after the new chord starts.

These are fixes for what you find in this part, not steps for every track.

## 4. Hear it with the band

`listen` to the part with the others, a bar or two before it enters included. If you cannot hear audio, check the numbers with `get_guide("performed")` and ask the person to play those bars. Check that the tune is still easy to follow, that the part does its job and that it moves the way the section does. If something you wrote or changed gets in the way, correct the one thing that is most wrong and compare the same bars again. Offer changes to other parts instead of making them.

When a guide for a vocal track changes in pitch, start or length, its words need a new fit. Tell the person before you change it. See `get_guide("lyrics")`.

Tell the person what you changed, in musical words, and which bars to play. Say what you heard only if you heard it. See `get_guide("listening")`.
