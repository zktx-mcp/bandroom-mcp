# Performance: making notes sound played

Players are never exactly on the grid, never hit every note equally, never strike a chord as one block, and never hold every note for its full written value. Each of these, done badly or not at all, reads as "sequencer". Apply them after the notes are written, as a separate pass, so the feel can change without rewriting the music.

Positions and lengths below are in milliseconds. Convert with `ticks = ms × bpm × 480 / 60000` and write them as ticks (see `tools`).

## 1. Timing

Move each note by a small random amount, and offset whole instruments slightly ahead of or behind the beat. The offset matters as much as the randomness: it is what gives a part its character.

Starting values (standard deviation of the random amount, then the average offset; + is late, − is early). Adjust by ear.

| Instrument | Random (ms) | Offset (ms) | Why |
|---|---|---|---|
| Melody instrument | 10–12 | +5 to +10 (late) | A lead that sits slightly behind the beat sounds relaxed |
| Piano, keys | 8–10 | 0 | Usually the time keeper |
| Guitar | 10–12 | 0 | |
| String section, pads | 12–15 | −8 to −10 (early) | Bowed and pad sounds speak slowly; start early so they sound on time |
| Cello, low strings | 12–14 | about −6 (early) | Same reason |
| Bass | 6–8 | about +6 (late) | Sits just behind the kick |
| Kick, hi-hat | 4–5 | 0 | Tight |
| Snare or rim on the backbeat | 4–5 | +5 to +10 (late) for a laid-back feel, −3 to −5 (early) for a feel ahead of the beat | The backbeat sets the feel |
| Music box, mallets, drum machine, arpeggiator | 0–3 | 0 | Mechanical by nature; leave them |

Notes that start together (a chord, or a kick and hi-hat) move together: one shared offset per group, plus 1–3 ms each, so the chord stays a chord. Keep a note at `1:1:0` if it starts on the section entrance. Write before-the-beat offsets within the section grid. Round every result to whole ticks.

Keep it repeatable: seed the random numbers from something fixed, such as the track and section names, so the same song always produces the same notes.

## 2. Dynamics

Three layers, multiplied together:

1. **Accent.** Strong beats louder than weak beats; the first note of a group louder than the rest.
2. **Phrase arc.** Within each phrase (the notes between rests), grow towards the middle or the highest note and fall away at the end: about ±7% of the velocity. Higher notes slightly louder than lower ones.
3. **Four-bar swell in the accompaniment.** Over each four bars, swell a little towards the middle and come back: about ±3%. Without it, a repeated pattern sounds pasted.

Then add random variation with a standard deviation of 3–6. Two consecutive hits of the same pattern should never have identical velocities.

Velocity also changes the tone in most soundfonts (soft notes are darker), so it shapes the sound, not only the level.

## 3. Chords

- **Piano:** roll each chord from the lowest note up, about 4–8 ms per note, so a four-note chord spreads over 15–30 ms. More than about 40 ms starts to sound like an intended arpeggio. Vary each gap a little.
- **Guitar:** strum, 10–20 ms per string. Downstrokes go low to high; upstrokes go high to low, are softer, and often skip the lowest strings.
- **Strings, pads, organ:** do not roll; their slow attack already softens the entry.
- **Harp:** roll widely (40–80 ms) when it plays chords.

## 4. Lengths (articulation)

- **Legato lines** (strings, winds, melody): each note reaches the next note's start, or overlaps it by a few milliseconds. Gaps between legato notes sound like a keyboard player lifting a hand. On a track that guides a vocal, end each note a vocal sings at or before the next one that vocal sings starts: a vocal sings one note at a time, and its overlapping notes are refused when it is rendered (`CANNOT_SING`; see `singing`). Notes it does not sing, and another vocal's, may overlap. A small gap between two notes it sings is not heard as a rest when the next syllable begins with a consonant, which is sung in it: leave more for a breath, and time before the song's first sung note when its beat has to be exact (`singing`).
- **Common tones:** when a sustained instrument keeps the same pitch across a chord change, make it one long note instead of restarting it. A string section does not re-bow every chord.
- **Repeated notes:** shorten each by about 10–20% of a short note so the repeats are heard as separate.
- **Staccato and detached notes:** 40–60% of the written value, varied a little.
- **Bass:** end long notes slightly early (about 94% of the value) so the line breathes.
- **Piano chords:** vary short chord lengths by about ±10%; a `sustain` curve carries the sound between them when you write one.
- **Same-pitch overlap:** after moving notes, check where two notes of the same pitch on one track overlap. The file keeps both as written, but a synthesizer may end the sound at the first note's end, or restart it at the later one. Unless the overlap is meant, shorten the earlier note so it ends just before the later one.

## 5. Habits of each instrument

**Piano**
- The left hand plays roots, often an octave below on the first beat, with a fifth or a passing note before the next chord.
- Vary the pattern between sections; one unbroken pattern from start to end sounds programmed.
- Leave the right hand's top note slightly louder than the inner notes (the voicing a pianist brings out).

**Guitar**
- Fingerpicked patterns: the thumb on the bass string on the beat, the fingers on the off-beats.
- Strums: alternate down and up with the hand moving even when it misses the strings; accent the downstrokes on strong beats.
- Stay in its real range (about E2–E5 for a standard guitar).

**Strings**
- Move each voice by step to the next chord rather than jumping; a section moves as separate players.
- Long notes swell rather than start at full strength: shape them with an `expression` curve (start around 50–70, rise into the middle of the phrase, fall at the end) instead of relying on velocity.
- Add vibrato late: a `modulation` curve that stays at 0 for the first third or half of a long note, then rises.
- Keep the very top register for the biggest moments.

**Bass**
- Lock with the kick drum; land on the root at chord changes.
- Approach the next root with a passing note on the last eighth now and then.
- Real basses do not play below E1 (or B0 on a five-string).

**Drums**
- Velocity is most of the realism: hi-hats alternate strong and weak, with the off-beats around 60–70% of the on-beats.
- Ghost notes on the snare (velocity 20–35) between the backbeats.
- A drummer has two hands and two feet: no more than two hand-played pieces at the same instant (plus kick and hi-hat pedal), so a crash replaces the hi-hat on that beat.
- Vary the fills; avoid repeating the same fill in a row.
- Cymbals ring: do not cut a crash short with a short duration.

**Winds and brass**
- They breathe: leave a gap of at least 100–200 ms after a long phrase before the next one.
- Avoid notes longer than a few bars without a break.

**Mallets, music box, celesta, drum machines**
- Leave them on the grid; their charm is the machine.

## 6. What changes while a note sounds

Velocity is set once, when the note starts. A bow or a breath keeps shaping an instrument’s note afterwards. Use automation in its clip (see `automation`). Vocal tracks have no clips: how a voice sings is written with `write_expression`, which can also take it from what the guide instrument plays (see `expression`).

- **Dynamics inside a phrase:** `expression`. A sustained line with a flat expression sounds like an organ.
- **Vibrato:** `modulation`, delayed. Players start a long note straight and let the vibrato grow.
- **Pitch:** `bend`. A scoop of a fraction of a semitone into an important note, a small fall at the end of a phrase. Use sparingly; on every note it sounds like a siren.
- **Pedal:** nothing is pedaled unless you write it. For a piano that should ring, write a `sustain` curve: up at each chord change, down again just after the new chord starts. Leave it out where the music should be dry.
- **Release:** `release_velocity` on notes that should be let go gently or cut off.

Struck and plucked instruments (piano, guitar, harp, drums, mallets) do not swell: shape them with velocity, timing and length.

## 7. Order of the pass

1. Tie common tones in sustained instruments.
2. Shape the phrase dynamics.
3. Group notes that start together; give each group one offset, then roll or strum chords.
4. Apply the instrument's offset and the random timing; set lengths by articulation.
5. Add velocity variation and the four-bar swell.
6. Add the automation for sustained instruments: expression over each phrase, delayed vibrato on long notes.
7. Fix unintended same-pitch overlaps; start every note inside its section (see the limits in `tools`).

## 8. Check

Measure before and after:

- Average distance from the grid per track: 0 ms means untouched; about 5–20 ms depending on the instrument is the target.
- Spread of piano chord onsets: about 15–30 ms average, under about 40 ms maximum.
- Velocity spread per track: wider than before, but not wild.
- Same-pitch overlaps: none you did not mean.
- Fewer notes on sustained instruments after tying common tones is expected.

Then ask the person which instrument sounds too loose or still too stiff, and change only that one.
