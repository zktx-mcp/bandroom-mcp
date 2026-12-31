# Expression: how a vocal track sings its notes

With nothing written, the engine sings a vocal track its own way: a DiffSinger voicebank's models shape the pitch and tone, a Classic one sings the notes as they are. `write_expression` adds what the person asks for on top: louder toward the end of a phrase, a scoop into a note, a slow vibrato, a breathier verse. It is kept on the vocal track, apart from its words, its voice, its `mix` and its guide, and is heard once the track is rendered again (`sing`).

- Write what was asked for, and only there. When the person points at one place afterwards, change those notes and leave the rest as it is.
- When asked to follow the guide, read its playing and write the requested gestures on the vocal. Respect any exceptions. Later guide edits never rewrite vocal expression.
- "Start over from the guide" is one call with `replace` true and the new `notes`: the whole expression of that track is written anew. Its words, voice, vocoder and mix, the memos and the other tracks stay.

## Naming the notes

The track's fit must be current. Read the guide's melody (`get_state(detail="melody", track=...)`) and give its `melody` and note numbers. `notes` is a list of items, taken in order; an item names notes and gives one control or more:

```json write_expression notes
[
 {"from": 1, "to": 4, "dyn": [["5:1:0", -60], ["6:3:0", 20]]},
 {"notes": [4], "vibrato": {"length": 60, "depth": 40}, "accent": 15},
 {"notes": [5, 6], "brec": {"each": [20, 40]}}
]
```

- `from` and `to` name a passage: one line runs over all of its notes that are sung. `notes` names single notes: the line is written on each of them. Where a passage's line goes on over the next note, the two notes' parts may meet at a value between whole ones (`-239.5`): that keeps it one straight line, and a point takes such a value back.
- A place in a line is an offset in ticks from the start of the first note named, or `"bar:beat:tick"` over the song. Exact fractional offsets such as `"3/2"` stay in the score. Check the whole-tick rendering limit in `singing`. A step is two points one tick apart.
- `each` gives every named note a value or line of its own, in the order they are sung.
- A write changes the controls it gives on the notes it names. `null` takes a control away; `"clear": true` takes everything away from the notes before what the item writes.
- The last write of a control on a note stands: a later item of the same call, or a later call, takes the place of the earlier one there, and other controls stay. Three controls are kept in parts, and only the part given changes: `colors` by color, `fixed_pitch` by the stretch covered, `sounds` by sound and value.
- "None" is something you can write: `{"vibrato": {"length": 0}}` is no added vibrato. Taking the control away leaves the note to the engine instead. To give a passage a vibrato and one of its notes none, write the passage first and the note after it.

Expression belongs to a note of a particular guide track and section, at its tick within the section, with its written pitch and length. That lets the second chorus sound different from the first, and it moves with its section. Even when a fit stays current, putting another section in a section's place leaves that section's expression behind; a copy of the section takes it along (see `structure`). See "Changing the arrangement" in `directions` before editing. A note cut short by the song's end uses only the part of its lines that plays and keeps the rest.

The lyrics read lists directions kept for notes the vocal no longer sings in `expression.not_sung`. The replies to `write_lyrics` and `write_expression` summarize them. These directions stay on their original notes and do not block a render. A new fit can bring them back on matching notes. Tell the person what changed. Within their instructions and your permissions, you can write new directions or remove specific kept entries using their keys. Use `{"not_sung": "all", "clear": true}` only to clear every unsung entry on the track.

## The controls

In brackets, the value that changes nothing. The tool's description gives each range.

| Control | What it does |
|---|---|
| `dyn` | The level along the note, in tenths of a decibel (0); -240 is silence. |
| `accent` | One level for the note, added to `dyn` (0): a stressed or a light note. The two together stay from -240 to 120. Where `dyn` is at -240 the note is silent whatever its accent, and a fade from there or to there has the accent on all of its way. So with an accent below 0 a fade cannot run straight into silence, as the two would pass below -240 beside it: step to it, as in `[[0, -240], [1, -210], [480, 0]]` with an accent of -30. |
| `bend` | Cents added to the pitch sung (0); 100 is a semitone. |
| `tuning` | The note's own pitch moved by some cents (0). |
| `glide` | How the pitch comes into the note: `[[-80, null, "io"], [40, 0, "io"]]`, in milliseconds from its start and cents from its pitch; `null` is the pitch of the note before, where the two touch. Shapes: `io`, `l`, `i`, `o`, `sp`. |
| `vibrato` | `length` (percent of the note, up to its end), `period` (ms), `depth` (cents), `in` and `out` (its fades, in percent of it), `shift` (where in its wave it starts, in percent), `drift` (its middle moved up or down, in percent of the depth), `vol_link` (how much the level moves with it, 0 to 100). |
| `fixed_pitch` | The pitch itself, in cents from the note's own, for the whole note or from the first point up to the last (5 ticks at least). |
| `tenc`, `brec`, `genc` | Tension, breathiness and gender, along the note (0). |
| `voic` | Voicing, along the note (100). |
| `ene`, `velc`, `pexp`, `shfc` | DiffSinger: energy (0), speed of the sounds (100), how expressive the predicted pitch is (100), tone shift in cents (0). |
| `colors` | DiffSinger: a line for each voice color mixed in, `{"Power": 40}` (0). |
| `clr`, `clry`, `xsy` | The voice color of a word's sounds; on a Classic voice a second color (`clry`) and how much of it is mixed in along the note (`xsy`, 0). The two go together. |
| `vel`, `vol`, `alt`, `shft` | Classic, for a word's sounds: consonant speed (100; higher is shorter), volume (100), another take by its number (0), a recording made for a pitch so many semitones away (0). |
| `norm`, `mod+` | Classic, for a word's sounds: how far recordings are brought to one level (86), and how much of the recording's own pitch movement is added (0); `mod+` needs the voicebank's frequency table of that recording. |
| `dir`, `atk`, `dec` | Classic, for a word's sounds: the recording played as it is, and the level it starts with (100) and falls by (0). `atk` and `dec` shape only a sound with `dir`. |
| `sounds` | Single sounds of a word, with any control of a word's sounds above (`clr`, `clry`, and `vel` to `dec`) and their timing: `offset` (ticks), and `preutter`, `overlap`, `attack_time`, `release_time` (ms, Classic). |

What sings the pitch when you write nothing decides what yours is added to:

- A DiffSinger voicebank with a pitch model predicts the pitch, the way it goes from note to note and its vibrato included. `bend`, `vibrato` and `glide` are added to that: a glide from the note before comes on top of the model's own way there.
- Any other voice sings the notes' own pitch, with the engine's short glide between notes that touch. A written `glide` takes that one's place.
- `fixed_pitch` stands in place of all of it, from its first point up to its last. A write inside a stretch changes that part alone.

Lines are read every 5 ticks, and a DiffSinger model follows them in frames of its own, about a hundredth of a second each: a quicker turn is lost or rounded.

A voice takes only some controls. `expression` in `get_voices`, and in `resources` of the lyrics read, gives `taken`, `not_taken` with why, and `not_known`. A control the voice does not take is still kept, but the render of a note written with it is refused with the reason, and the last render stays: choose another control with the person, or take it away. A value that changes nothing is never refused. Some things show only as the voice says the words: a color the voice has no recording for is refused then, when none of the sounds it is written for has one. Where some do, those are sung with it, and the others are told in the evidence (`not_reached`). For another take (`alt`) or the recording for another pitch (`shft`) the engine sings what it finds, which may be the same recording as without it, and does not say whether the voice had one: `sung` in the evidence names the recording, and listening tells the rest. A DiffSinger voicebank has a color only where it names a speaker for it (`voice_colors_without_speaker` in `get_voices` lists the others).

The sounds of a word are written on the note the word begins on, whatever note a later syllable of it falls on; a refusal names that note. Over a passage, give them in one item with `from` and `to`: the engine decides, by language and voice, which syllables go on with a word, and a note the item names after another one holds them as `with_word`, which counts only where a word begins on it. Change or take away the value on a word's first note, and all of the word follows. Single ones need a render first: `current.given` lists each sound with the note its word begins on and its number in the word. Name them as it does, a sound that a word has only with the color written for it included. The timing you write is added to the engine's own (`"release_time": 60` is 60 ms longer), while the evidence gives the whole time that came out, and for `offset` how far the sound moved.

```json write_expression notes
[
 {"notes": [3], "vel": 130, "sounds": [{"index": 1, "sound": "a", "release_time": 60}]},
 {"notes": [2], "glide": [[-60, null], [50, 0]]}
]
```

The sounds of a word are those the voice says it with once everything written for the whole word is given, each by the engine's number and name. A single one written under a number and name that is not there when the track is rendered again (another word or voice, or a color without that recording) is refused, with the sounds there are. On a Classic voice a sound goes by the name of its recording, so another voice color for the track or the word, an `alt` for the word, or a note transposed to where the voicebank has other recordings, may give it another name. Bandroom does not guess that it is the same sound: take the old one away (`null` for each of its values) and write it by the name given.

What is written for a single sound reaches the sound of its number. A color or `alt` of its own can make the voice say the word with other sounds, and that number is then another one: `sung` in the evidence names what was sung by it. Compare it with the name you wrote.

## Writing what the guide plays

`from_guide` in place of a line's value reads what the guide plays over each note, once, as you write:

```json write_expression notes
[{"from": 1, "to": 8, "accent": {"from_guide": {"source": "velocity", "map": [[1, -90], [90, 0], [127, 30]]}}}]
```

- `source` is `velocity`, `bend`, `pressure`, `key_pressure` or a controller as the reads name it (`expression`, `breath`, `modulation`, `cc 3`). All but `velocity` are what the studio's engine holds for the guide on that note, curves and resets included. `get_state(detail="performed")` shows it, but a value the song never moves may not be listed there: it is read all the same, as the value the engine starts with. What is read is the value held after each tick that sends one, in MIDI's own steps, and it is written as those steps: how a sounding note smooths or follows them is not in it. Each note's values are those of the channel it goes to. When there is no single value to read (no part receives that channel, or several parts hold different values), the write is refused and says why.
- `map` says what the values held mean for the control: `[value held, value written]` pairs, straight between them. It is yours to choose by the guide's sound and the voice; there is no one right table. `"bend": {"from_guide": "bend"}` needs none: a bend of the channel or of the key is the same pitch on the voice.
- Two sources can be added into one line: `{"from_guide": [{...}, {...}]}`.

Possible interpretations depend on what the creator wants and how the selected sound responds.

- A phrase's swell in `expression` (CC 11) is `dyn`. A note struck harder is `accent`: velocity is one value for the note. On most instruments it is heard in the attack, while `accent` holds the whole note louder: for a stress on its start alone, write `dyn` points that come back down.
- **Write one gesture once.** When the same crescendo is in the velocities and in CC 11, or in `breath` and `expression`, take the one that carries it. Adding both can exaggerate the change.
- Bends go to `bend`; a scoop or slide between two notes may sit better as `glide`. Vibrato played with `modulation` is written as `vibrato`, with the length, speed and depth the person wants.
- Velocity is not `vel` (how fast a consonant is sung), loudness is not `tenc` (how pressed the voice is), and `breath` (CC 2) is not `brec` (how much breath is heard). Write those from what the person says of the voice.
- The guide's volume, pan, effects and mute are its place in the mix and are never read: the vocal track has its own `mix`.

A DiffSinger voicebank with a pitch model already sings its own bends and vibrato, and yours are added to them. When the result wavers or bends too much, write less, lower `pexp` where the voice takes it, or give `fixed_pitch` where the pitch must be exact.

## A guide that plays like a voice

For a new guide, a vocal sound can help preview a line before the singer is chosen. Check the soundfont with `get_sounds(search="voice")`, `get_sounds(search="expr")`. MuseScore_General, for one, has vocal sounds that swell while a note is held, in bank 17: Voice Oohs Expr. (program 53, counted from 0), Solo Vox Expr. (85), Choir Aahs Expr. (52) and Synth Voice Expr. (54). Offer one; keep the sound the person chose, and an existing guide as it is. A guide needs no track of its own, and any instrument can be one.

Those expressive sounds can be nearly silent without CC2 (`breath`). Where the guide is yours to write, provide the intended value by the first note and check it at section changes. See `automation`. A preset listing gives no evidence of controller response.

Use `get_state` with `detail="performed"`, the guide `track` and song `bars`. In `sent.messages` check that controller 2 reaches the intended port and channel before the attack, including the order at a shared tick. Receiver values can tell you what was held. Use `listen` or ask the person to check the sound in Studio. The audible effect of velocity, breath and expression varies with the sound.

## What was sung

`current.given.expression` in the lyrics read is what the kept render was sung with, whatever is written now: for each note, what was written and the lines of the engine's score there, as it reads them every 5 ticks (points in ticks from the note's start, below zero for what is sung ahead of it, in the control's own unit and thinned to within 1.5 of it; `pitch` is the whole pitch, everything that makes it together, in cents of MIDI note numbers, 6000 for C4; `dyn` is the level the engine sings, with what `vol_link` makes of it: `"silence"` where there is none, and a number below -240 where it is that low and not silent). Beside it, `pitch` says `predicted` when the voicebank's pitch model was run. Where the model gives no pitch, the notes' own is sung, with what you wrote added; the engine tells of that only where `bend`, `vibrato`, `glide` or `fixed_pitch` is laid over the model's pitch, and `remarks` then names the phrases with none. `switches` names the settings by which the voice's models say they take a control. At the end of a sound's row, where something was written for it or another was sung by its number, is what the engine settled for it: the recording or phoneme it sang (`sung`), its values, its times whole, and what was written and did not reach it (`not_reached`, Classic). For a long song read some `bars` at a time. The person sees the same with ⓘ on the track.

Three things differ, so say which one you mean: that a voice takes a control (`taken`), that the render was given it (`given`), and that it can be heard. A model follows what it is given in its own way. Only listening tells the last.

Good to know:

- A consonant sung ahead of its note falls on the end of the note before, and takes that note's lines.
- "No vibrato" adds none. It does not take away what a pitch model sings by itself: `fixed_pitch` does.
- A `glide` holds its last point's value to the end of the note: end it on 0 to come back to the note's pitch.
- With `dir`, the engine plays a recording as it is, over what it sings itself, for as long as the recording lasts. Pitch, tone, `norm` and `mod+` act on what it sings itself, so little or nothing of them may be heard there. They are not refused for that, and how much is heard is not known: `remarks` names the sounds played so, and listening tells. To hear a pitch or tone you wrote, take `dir` away there. The level, the timing (`vel` moves where the recording begins) and a second color mixed in with `xsy` reach the recording too.
