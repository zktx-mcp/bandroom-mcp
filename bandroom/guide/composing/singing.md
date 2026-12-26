# Singing: rendering a vocal track with a voicebank

A vocal track is sung only once it is rendered. A render is the whole track, every phrase with its rests silent, made by the studio page on the person's computer and kept with the track. It is never edited: the track is rendered again whole.

## When a render is made

- In **Track** the person focuses a vocal track by name or chooses its lyrics in the caption selector. When it has a current fit with a sung note, a voice and a vocoder, the person presses **Sing** with that track's name. An instrument's caption alone does not target a vocal track. Mix picks never choose a render.
- The person presses Play while a vocal track is switched on and has no render: a dialog names those tracks and what each still needs, and the person mutes them and plays, or renders them and plays. Closing it changes nothing.
- You call `sing` (below) and an open studio page takes your request.

Nothing else renders: editing, reading, `listen` and `export_wav` never do. Each Sing renders again, the same words included. While a render goes on, yours included, the studio page is held by a dialog with no controls showing its step, the phrases that step has run and the time taken, until the render is kept or fails; the person cannot use the studio meanwhile, and a render is not stopped half way.

## What a vocal track plays

The active work keeps the last successful whole render of each vocal track, and the track plays it until it is rendered again, whatever changed since: its words, fit, marks, language, `voice`, `vocoder`, lexicons, its guide's notes or the tempo. A new render takes its place only once it is made and kept whole; an edit or a failed render leaves it as it is. Clearing the words keeps it; deleting the track deletes it, and a track made later under the same name starts with none. Playback uses the saved waveform at its original time within the song, even without the original synthesis files. A new render needs the resources used by its new inputs. The `mix` and the mutes are not part of it.

A voicebank, vocoder or lexicon file replaced later leaves the render playing as it was made. Rendering again with a voice, vocoder or lexicon the track was rendered with before, but other files than it was rendered with, without a model it had or with one it lacked, is named first and waits for the person's confirmation in the studio: new files never silently change the sound chosen. This holds whichever render the track keeps now, so choosing an earlier voice again is compared with that voice's files too; a voice, vocoder or lexicon the track was never rendered with is a new choice and is not named.

## How words are said

Only what is sung is said: a word's sung span is the run of its syllables that have notes; a syllable with no notes says nothing. A span is said by the first of:

1. its mark's `hint` (the voicebank's phoneme keys, space-separated, such as `"ko/a"`), only when the hint covers the whole word;
2. the lexicon the track names for its language (`lexicons`): a plain-text file the person puts in `Resources/`, a spelling and its units on each line, `#` starting a comment; its units are taken through the voicebank's `dsdur/dsdict-<language>.yaml`. Bandroom brings no language's data;
3. that dictionary, for the span or for each sung piece of it.

A span over several syllables needs as many vowels. Every span none of these says is named in one `CANNOT_SING`, with what could say it. A syllable of more than one phoneme, and a span over several syllables, need each phoneme's type (whether it is a vowel or a glide), which only the voicebank's dictionary of its language gives: without that dictionary, a hint says one phoneme on one syllable. When language data is missing, tell the person which file to supply; do not guess pronunciations.

## When each sound is sung

A syllable's note starts on its first vowel, or on a glide before it after a consonant: that is its onset. The sounds before the onset are sung before the note, as long as the voicebank's duration model predicts them:

- **After another sung note** they take the gap between the notes and, as far as it is too short or there is none, the end of the note before, whose syllable then ends sooner. The onset stays on its note. When the two do not fit together, the longest sounds get shorter; none is left out.
- **A rest is heard only for what they leave of the gap.** A small gap before a syllable that begins with a consonant is that consonant's, not a rest. For a rest to be heard, make the gap longer than those sounds: a render's `given` (below) shows how long they were. Before a syllable that begins with its onset the whole gap is silent.
- **Before the first sung note of the song** there is only the time from the song's start. What does not fit in it is sung inside the note, and that onset is late by as much; no other is. When its beat has to be exact, leave time before the first sung note: start it later in its section, or put a section before it.

A syllable's notes that touch are one time for its sounds; a gap between them parts it. With less than a frame of the voicebank (about 12 ms at 44.1 kHz and a hop of 512 samples) for each sound sung in it, the next syllable's that have no room in the gap included, or for a note, rendering is refused before anything runs. `CANNOT_SING` names the sounds, the ticks there are and the ticks they need, at the song's tempo now. How to make room is the person's choice unless they left it to you; a request to render does not.

## What the voicebank needs

Several phonemes on a note, or before its onset, need a `dsdur` duration model. Pitch is the notes' own unless a `dspitch` model predicts it. Breathiness and tension come from a `dsvariance` model when there is one, predicting only those two; with none, a voicebank whose acoustic model asks for any variance parameter is refused. Also needed: one speaker at most, a vocoder whose settings match (`get_voices` `matching_vocoders`), and no overlap among the notes the track's fit sings, another vocal track's not counted (`CANNOT_SING`; unreadable files: `VOICE_UNAVAILABLE`). A voicebank's configs count as written; a key one leaves out has no value, except where the DiffSinger format gives one: the hop size (512 samples), the lowest and highest mel frequency (40 and 16000 Hz), the speaker's length (256 numbers), and whether its models take language ids or note rests (they do not: each is given only to a model whose config says it takes it).

## Asking with `sing`

`sing(track)` checks the vocal track and its files first and refuses what cannot be rendered, asking nothing. Otherwise it asks an open studio page of this project: one takes it within 20 seconds (`SING_NOT_CLAIMED` when none does: start the studio as the project's `AGENTS.md` says, open it in the app's embedded browser, keep it open and ask again) and renders the track as it was when you asked. Check `request.state` in the answer. `claimed` means a page took the request. The page may since have closed. For `finished`, read `request.outcome.outcome`. The result can be `kept`, `confirmation_needed` (changed resources, only the person can confirm with **Sing**), `failed` with a message or `refused` with an `error`. You may ask for a vocal track you own (`NOT_OWNER` on one the person locked); the guide's owner, lock and mute do not matter. No audio comes back.

The answer's `phrases` (how many there are to render) and `predict` (what the voicebank's files would predict) are what that check found when you asked, not what was rendered. Passing it does not promise a render: the page checks the track and reads the files again, and the request can still end as `refused` (its `error` says why, such as `SUNG_LINE_CHANGED`) or `failed` (its `message` says why). Changed files wait for the person when the track was rendered with that voice, vocoder or lexicon before (`confirmation_needed`); with one it was never rendered with, there is nothing to compare, and the page goes on with the files it finds.

Tell the person how your request ended from `request.outcome`, never from `predict`. `current` (below) is the render the track keeps now, and `current.given` is what that one's models were given. It names no request: the person may have pressed **Sing** since yours was `kept`, and `request` still shows yours.

`WORK_CONFLICT`: the song kept changing while the request was checked and kept, and nothing was asked: ask again. `WORK_UNCONFIRMED`: whether it was kept is not known: read the track before asking again. A failure after the request was kept names its number, and while the same work is active a page may still take it. `get_state(detail="lyrics", track)` gives only the newest request of the track: yours while its `id` is that number. After `WORK_REPLACED` it can no longer be read: each work has its own requests and numbers, and no backup keeps them. `NO_SUCH_REQUEST`: the track was deleted meanwhile with its request, and nothing will be rendered; its name may now be another track's, so read the song again before asking.

## Reading and hearing renders

`get_state(detail="lyrics", track)` gives the track's `line` (`rendered`, `none` or `unreadable`), its `current` render (`id`, `seconds`, `end`, `made`, and `given`: for each phrase whether durations and pitch were predicted, and each phoneme kept as `[phoneme, start, end, lowest pitch, highest pitch]`: what the models were given, not what is heard; or `given_unavailable`: why that could not be read, such as another render of the track taking its place while it was read), `request` when present (the newest request’s `id` and `state`, with `since` after it leaves `pending`) and any `needs` (`fit` while its fit is not current or sings no note, `voice`, `vocoder`).

`listen` mixes each vocal track's render at its `mix`, leaves out what is muted and the vocal tracks switched on with no render (it names those), and names in `sung` the vocal tracks that added to the mix, not what can be heard. `export_wav` refuses while a vocal track switched on has no render (`VOCALS_NOT_RENDERED`). When another render of a track takes the place of the one it read while `listen` or `export_wav` reads it, it gives nothing (`NO_SUCH_RENDER`): ask again. For a vocal track not rendered, work without it, ask with `sing` when rendering is within what the person asked of you, or ask the person, and say so. The guide instrument plays on its own track and does not control the voice; a head's mute switches a track, instrument or vocal, off for the studio, `listen` and `export_wav` alike.
