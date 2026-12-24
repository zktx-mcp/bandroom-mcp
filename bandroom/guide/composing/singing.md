# Singing: rendering lyrics with a voicebank

Lyrics are sung only once they are rendered. A render is a whole lyrics part, every phrase with its rests silent, made by the studio page on the person's computer and kept with the project. It is never edited: a change to what is sung makes it out of date, and the part is rendered again whole.

## When a render is made

- In **Track** the person focuses a vocal by name or chooses its lyrics in the caption selector. When it has a current fit with a sung note, a voice and a vocoder, the person presses **Sing** with that part’s name. An instrument’s caption alone does not target a vocal. Mix picks never choose a render.
- The person presses Play while a lyrics part is switched on and has no current render: a dialog names those parts and what each still needs, and the person mutes them and plays, or renders them and plays. Closing it changes nothing.
- You call `sing` (below) and an open studio page takes your request.

Nothing else renders: editing, reading, `listen` and `export_wav` never do. The studio shows each step of a render as it goes.

## What makes a render current

The active work keeps the last successful whole render of each lyrics part. Its fit must be current and on the same guide track for that render to play. A new render takes its place only once it is made and kept whole; an edit or a failed render leaves it as it is. It is current while the lyrics part is as it was rendered: its words where they are sung, marks, language, `voice`, `vocoder`, the lexicons it was said with, the notes it sings and their times in seconds, including any changes from tempo. Only a current render can play. Its original synthesis files are needed for a new render, and playback can use the saved waveform without them. The `mix` and the mutes are not part of it. An undo that brings the part back as its render was made makes that render current again; otherwise the part is rendered again.

A voicebank, vocoder or lexicon file replaced later leaves the render playing as it was made. Rendering again with a voice, vocoder or lexicon the part was rendered with before, but other files than it was rendered with, without a model it had or with one it lacked, is named first and waits for the person's confirmation in the studio: new files never silently change the sound chosen. This holds whichever render the part keeps now, so an undo back to an earlier voice is compared with that voice's files too; a voice, vocoder or lexicon the part was never rendered with is a new choice and is not named.

## How words are said

Only what is sung is said: a word's sung span is the run of its syllables that have notes; a syllable with no notes says nothing. A span is said by the first of:

1. its mark's `hint` (the voicebank's phoneme keys, space-separated, such as `"ko/a"`; ask the person), only when the hint covers the whole word;
2. the lexicon the lyrics name for its language (`lexicons`): a plain-text file the person puts in `Resources/`, a spelling and its units on each line, `#` starting a comment; its units are taken through the voicebank's `dsdur/dsdict-<language>.yaml`. Bandroom brings no language's data;
3. that dictionary, for the span or for each sung piece of it.

A span over several syllables needs as many vowels. Every span none of these says is named in one `CANNOT_SING`, with what could say it. When language data is missing, tell the person which file to supply; do not guess pronunciations.

## What the voicebank needs

Onsets fall on the notes; several phonemes on a note, or before the first, need a `dsdur` duration model. Pitch is the notes' own unless a `dspitch` model predicts it. Breathiness and tension come from a `dsvariance` model when there is one, predicting only those two; with none, a voicebank whose acoustic model asks for any variance parameter is refused. Also needed: one speaker at most, a vocoder whose settings match (`get_voices` `matching_vocoders`), and no overlapping notes (`CANNOT_SING`; unreadable files: `VOICE_UNAVAILABLE`). A voicebank's configs count as written; a key one leaves out has no value, except where the DiffSinger format gives one: the hop size (512 samples), the lowest and highest mel frequency (40 and 16000 Hz), the speaker's length (256 numbers), and whether its models take language ids or note rests (they do not: each is given only to a model whose config says it takes it).

## Asking with `sing`

`sing(lyrics)` checks the lyrics and their files first and refuses what cannot be rendered, asking nothing. Otherwise it asks an open studio page of this project: one takes it within 20 seconds (`SING_NOT_CLAIMED` when none does: ask the person to open the studio) and renders the lyrics as they were when you asked. The answer says how your request stands: `claimed` (a page took it, not that it is still at it), or `finished` with its `outcome`: `kept`, `unchanged` (already rendered as it is), `confirmation_needed` (other files: only the person confirms, by pressing **Sing**), `failed` with its message, or `refused` with the `error` that refused it (`SUNG_LINE_CHANGED`: the lyrics changed since you asked). You may ask for lyrics a track of yours sings; lyrics no track sings are the main agent's. No audio comes back.

`WORK_CONFLICT`: the song kept changing while the request was checked and kept, and nothing was asked: ask again. `WORK_UNCONFIRMED`: whether it was kept is not known: read the lyrics before asking again. A failure after the request was kept names its number, and a page may still take it. `get_state(detail="lyrics")` gives only the newest request of the lyrics: yours while its `id` is that number.

## Reading and hearing renders

`get_state(detail="lyrics")` gives the part's `line` (`current`, `stale`, `none` or `unreadable`), its `current` render (`id`, `seconds`, `end`, `made`, and `given`: for each phrase whether durations and pitch were predicted, and each phoneme kept as `[phoneme, start, end, lowest pitch, highest pitch]`: what the models were given, not what is heard; or `given_unavailable`: why that could not be read, such as another render of the part taking its place while it was read), `request` (the newest sing request: its `id`, `state` and `since`) and `needs` (`fit` while its fit is not current or sings no note, `voice`, `vocoder`).

`listen` mixes the current renders at each part's `mix`, leaves out the rest and what is muted, and names in `sung` the parts that added to the mix, not what can be heard. When another render of a part takes the place of the one it read while `listen` or `export_wav` reads it, it gives nothing (`NO_SUCH_RENDER`): ask again. For a part not rendered, ask the person to render it, ask with `sing`, or work without it, and say so. The guide instrument plays on its own track and does not control the voice; **M** mutes a track or lyrics for the studio, `listen` and `export_wav` alike.
