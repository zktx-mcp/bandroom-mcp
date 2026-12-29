# Directions: carrying out "make this part …"

The person makes a selection (see `get_selection`) and gives a direction, often in musical terms or in plain words. This topic says how to carry each one out. A song holds notes (start, length, pitch, velocity) and automation (controllers such as expression, pitch bend, pressure; see `automation`). A note's velocity is fixed when it starts, so loudness that changes while notes are held is written as an `expression` curve.

The tables are for instrument tracks. When the selection is a vocal track, the same direction is written for the notes it sings with `write_expression` (see `expression`): a crescendo as a `dyn` line, an accent as `accent`, a scoop as `glide` or `bend`, vibrato as `vibrato`. Its guide stays as it is, and the change is heard once the track is rendered again.

## What they selected

Shift+drag on the studio’s track lanes marks tracks and whole bars. Shift+click there marks one bar. `get_selection` reads those marks. It cannot read Track focus or Mix picks (a Shift range of names too): if the person means those, check which names they mean before acting (see `mix`).

`get_selection` returns

- `tracks`, `bars` (a range counted over the whole song, from 1; also as the numbers `from_bar` and `to_bar`) and `labels` such as `Piano@9-16`;
- `sections` lists each uninterrupted span. It includes the section, numeric `occurrence` and `occurrence_id`. Spans within the section give `bars_in_section` and `pass`, and `whole_section` is true for one complete pass through the section. Appended spans omit `bars_in_section` and `pass`.
- `written_into` when notes written to start before the selection last into it: per track, the `section`, `occurrence` and `occurrence_id` whose clip holds them and how many. It says where they are written, not whether they still sound there (a mode message may cut them, a pedal hold them). To change them, change that section's clip;
- `song_changed_since` compares the current revision with `selected_at_revision`. Even a tag or memo can advance the revision. Check that the selection still points at what the person means.
- `warning` when the selected bars of a section play more than once (in another occurrence, or in another pass of a repeat): the clips of the instrument tracks it names are shared, so a change applies to every one (see below). A vocal track has no clip and is its own target; never change its guide for it.

`selection` is null when nothing is selected. The person may also name a selection directly: `Piano@9-16` (bars 9–16 of the whole song) or `Drums@A` (section A). Several are separated by commas, as the studio's Copy gives them: `Grand Piano@9-16, Lead Vox@9-16`.

## The person's own words

The tables below give the usual musical terms and a few plain ways of saying them. The person may say it their own way, in any language. When what they mean by an expression is settled (they explain it, or you ask and they answer), write it as a tag (see `tags`) on the tracks and bars it is meant for, or on the whole song, for example "'lift it' means a crescendo with a fuller texture". From then on, in this conversation and in later ones, read that expression by the memos of the tags on the part you are changing and on the whole song: `get_tags` with no arguments lists them all with their memos. A memo counts by where its tag is, not by when it was written. When the person changes what it means, change that memo (`write_memo` with `memo`); if it is not yours, ask them to change it in the studio. If memos that apply to the part you are changing (on it, or on the whole song) give the expression different meanings, do not choose by their order: ask the person.

## Before changing notes or automation

1. Read the selection, then the clip of each selected instrument track and section (`get_state`, `detail="clip"`), so nothing in it is lost when you write it back. A vocal track's words and expression: `detail="lyrics"`.
2. If the selection has a `warning`, the clips it names are shared. Ask whether the change is for every occurrence or only this one; for only this one, first follow "Only this occurrence".
3. Say what you will change in one sentence ("velocities in Strings bars 9–16 rise from about 50 to 95"), make the change, and let the person listen.

## Only this occurrence

**Check vocals before changing the arrangement.** Even a change for the drums can affect a vocal on another track. Replacing an occurrence gives the copy a new ID. Writing out a repeat can change the pass or position of a note. The next render leaves out expression kept for the old notes, even if the melody and fit stay the same.

Use `get_state` with `detail="song"` to find the vocals and guides. Check each affected vocal's `detail="lyrics"` and its guide's `detail="melody"`, including for unselected, muted or locked tracks. Match the notes with expression to the occurrences and passes you're changing. Explain what would stop applying. If that effect is unclear or outside the person's instructions, ask before changing anything. A lock still prevents you from writing that vocal or asking it to sing. Only the person can unlock it.

For a single pass, write the repeat out as bars of its own. For one occurrence of a section that stays in the song, give it its own section with `copy_of` in one `set_structure` call (see `structure`):

1. Read the summary's `occurrences` and the source's `occurrence_settings` (`detail="section"`). For each field (`transpose`, `repeat_bars`, `appended_bars`, `tempo_map`, `key_changes`) the visit used its own `id` row if that row has the field, otherwise the source's `last` row if the visit was the source's last.
2. Check those values before any edit. The copy takes no occurrence setting, and its new row accepts only what a new write accepts: a repeat inside the copy's written bars, tempo and key marks where it plays. A value kept outside them (a repeat past the written bars, a mark in `not_played`) is refused (`BAD_SECTION`, `BAD_TEMPO`, `BAD_KEY`), yet can still shape what plays, as a ramp toward a kept mark does. If one is there, tell the person what the copy would lose before changing anything.
3. In `occurrences`, put the copy where that visit is, with `"id": null`, and keep every other row's `id`. Give the values on the copy's `last` row. The copy starts with the clips and chords; the old `id` row stays stored under that id and no longer plays.
4. Replacing an earlier visit, leave the source's `last` row as it is: it still belongs to the visit after.
5. Replacing the last visit, the source's `last` fields now reach its new last visit, except a field that visit's own `id` row has. `unset` them on the source's `last` row unless the person wants them there. `unset` takes a whole field, kept entries included, so ask the person first about a field that keeps one.

After either change, read `get_selection` again. The selected bars may hold other music now. Compare the visits' tempo, key and held values in `detail="performed"` with what you read before. Recheck each affected vocal's fit, sung notes and `expression.not_sung` in lyrics detail. A saved recording still plays as before, so listening alone cannot check the next render. Tell the person what changed and ask them to listen before changing the copy's clip.

## Loudness

| Direction | Also said as | How |
|---|---|---|
| Crescendo (cresc., <) | Getting louder, build up | Raise velocities gradually across the selection, from the current level to about 25–40 higher (cap at 120). Follow a curve that rises slowly at first and faster near the end; a straight ramp sounds mechanical. |
| Decrescendo, diminuendo (dim., >) | Getting softer, fade | The reverse: fall by about 25–40, faster at the start, gentler at the end. A long fade can also drop instruments one by one (lowest velocities first). |
| Swell (< >) | Rise and fall | Crescendo to the middle (or the highest note), decrescendo after. |
| Subito piano / forte | Suddenly soft / loud | Change the level at the first note of the selection, with no ramp. |
| Piano, pianissimo, forte, … | Softer, louder | Scale the whole selection: p ≈ 50–65, pp ≈ 35–50, mf ≈ 75–85, f ≈ 90–105, ff ≈ 105–120. Keep the accents relative to each other. On a sustained part that has an `expression` curve, scale the curve's values by the same proportion (softer: about 0.7–0.8) and the velocities a little less; if it has no curve, add one at a lower level. |
| Balance | "The piano is too loud" | Scale that track only, by about 10–20%, and keep its shape. |

Tips:

- Change velocities relative to what is there: multiply and add, do not overwrite with one value, or the phrasing and accents disappear.
- On sustained instruments (strings, winds, pads, voice-like leads) write the crescendo as an `expression` curve across the selection, with `shape: "smooth"`, and keep the note velocities as they are. On struck or plucked instruments (piano, guitar, drums) a note cannot grow after it starts: raise the velocities note by note.
- For both together (a string section that also plays new notes), raise velocities a little and let the expression curve do most of the work.
- A crescendo is more convincing when the texture grows too: more notes per beat, a wider voicing, an instrument joining near the end.

## Length and attack

| Direction | Also said as | How |
|---|---|---|
| Staccato | Short, detached | Lengths to 40–60% of the time until the next note; vary a little. |
| Legato | Smooth, connected | Each note reaches the next note's start, or overlaps it by a few milliseconds. A note a vocal sings ends at or before the next one it sings starts (see `singing`). |
| Tenuto | Held, full value | Lengths to about 95–100% of the gap to the next note. |
| Vibrato | More / less vibrato, wobble | A `modulation` curve: 0 at the start of a long note, rising to 30–70 in its second half. No vibrato on short notes. |
| Scoop, fall, slide | Bend into / out of the note | A `bend` curve: start 0.3–1 semitone below and reach 0 within 60–120 ticks (scoop), or drop at the very end (fall). Within the track's bend range (±2 unless `bend_range` is set; see `mix`). |
| Pedal | More pedal, less pedal, dry | A `sustain` curve with `step`; it replaces the automatic piano pedal in that clip. |
| Accent (>) | Stress this note | +15–25 velocity on that note; slightly shorter than its neighbours so it stands out. |
| Marcato, sforzando | Strong accent | +25–35 velocity, short, and the next notes a little softer. |
| Fermata | Hold, pause | Dip the tempo around the note with `set_structure` (ramp down into it, back to tempo after it), so the instruments wait together. A saved vocal keeps its original timing. Lengthening one instrument’s note alone leaves the others running on. |

## Feel and time

| Direction | Also said as | How |
|---|---|---|
| Looser, more human | Less stiff | Apply the performance pass from `performance` to the selection. |
| Tighter | Cleaner, more together | Move the notes back towards the grid by half to two thirds of their offset; narrow the velocity spread. |
| Laid back / ahead | Behind the beat, ahead of the beat | Move the whole selection later / earlier by 5–15 ms (more on the backbeat). |
| Ritardando, accelerando | Slow down, speed up | Tempo changes with `ramp` (`set_structure`, see `tempo`): a plain change where it begins, a ramped one where it arrives. Typical ritardando at an ending: down to 70–80% of the tempo over 2–4 bars. Read the current `tempo_map` first and send the whole list back. |

## Texture

| Direction | How |
|---|---|
| Thinner, emptier | Remove the inner notes of chords, or the doubling octave; or drop a track from the selection. |
| Fuller, bigger | Add an octave doubling, widen the voicing, or add notes on the off-beats. |
| Simpler | Fewer notes per beat: keep the strong-beat notes, drop the passing ones. |
| Busier | Fill rests with passing notes or a repeated figure. |

## Whole-track changes, and what to report

Use `set_track` to change a track’s volume, pan or effect sends, instrument or vocal, or an instrument track’s sound (see `mix`). `set_effects` changes the effects all those sends share. For tempo changes use `set_structure` (see `tempo`).

After the change, say what changed in numbers (selection, tracks, velocity from → to, lengths). Say that you have not heard it, unless you listened to it with `listen` and actually heard the audio; then name the bars and the `revision` you heard (see `listening`). Ask the person to listen to that part.
