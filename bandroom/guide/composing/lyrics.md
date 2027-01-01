# Lyrics: words to sing, fitted to a melody

Words a voice sings live on a vocal track, kept apart from the notes. Melody edits keep the words. Refit on request.

The caption follows the written words. A current fit times the sung syllables in the caption and adds lyric events to the guide instrument’s MIDI track. The saved render may differ from the caption. Play, `listen` and WAV export use that render at the vocal track’s `mix` until a new render succeeds. The guide plays independently: how it is played (velocities, bends, curves) reaches the voice only where it is written for the vocal track as its expression (`get_guide("expression")`). MIDI carries no recorded voice.

## Vocal tracks

```json create_track
{"track": "Lead vocal", "kind": "vocal", "voice": "choir/soprano", "vocoder": "choir/soprano/dsvocoder"}
```

- A track is an instrument track (`kind` `"instrument"`, the default) or a vocal track (`kind` `"vocal"`), fixed when it is made. Names are unique across both kinds. A vocal track has no channel, instrument or clips (`NOT_INSTRUMENT`); words are written only to a vocal track (`NOT_VOCAL`).
- `voice` is the voicebank that sings the track, a Classic UTAU or a DiffSinger one; each track has its own, and one song may use both types. `vocoder` is what a DiffSinger voicebank is sung with; a Classic one is sung without, and a `vocoder` the track names is then kept and not used. Each is given by its folder's path inside `resources/`: folder names with `/` between them, none empty or starting with `.` (`"choir/soprano"`). `get_voices` lists them. Each is kept as written, whether or not it is there. Without `vocoder` none is chosen, not even the voicebank's own; tracks may share one.
- `voice_color`: one of the voicebank's colors, by its name in `get_voices` (`voice_colors`). Left out, its first is sung.
- `pronunciation`: how each language is said, by the engine's `method` and the `data` it reads, a file or folder inside `resources/`: `{"en": {"method": "...", "data": "pronunciation/..."}}`. `get_voices` lists the methods; see `singing`.
- `lexicons`: a language's pronunciation lexicon, a file inside `resources/`: `{"en": "lexicons/en.dict"}`. None is guessed. Another path, or a language tag that is not one, is refused (`BAD_VOCAL_SETTING`), as for the other settings.
- `mix`: `{"volume": 90, "reverb": 55}`, the five levels an instrument track has, each 0–127 (default volume 100, pan 64, reverb 40, chorus 0, delay 0), none taken from the guide. The three sends go into the song's effects (see `mix`). They hold for the whole song: no curve moves them. The mix is not rendered: changing it needs no new render. The person can set it in the studio too (`mix_set` in the history).
- `set_track` changes these settings and the name (`new_name`); `pronunciation` and `lexicons` are each written whole. `unset` takes away any of them but `mix`. None of these changes the audio the track keeps.
- `delete_track` deletes a vocal track with its words and the audio it keeps. A new track made later under the same name inherits nothing.
- A new vocal track starts muted in the studio until the person switches it on.

## Writing lyrics

`{"track": "Lead vocal", "text": "Sun is rising\n", "language": "en"}` with `write_lyrics`:

- `track` is the vocal track. A call writes the words whole: what it leaves out (`language`, `marks`, `fit`) is taken away, so give them again with every write. Give only the track to clear the words: the track, its voice, mix, expression and kept audio stay. No write of the words touches the expression; where notes written with it are no longer sung, the answer's `expression` says which.
- `text` holds the written words. A space ends a word, a line ending (a newline, or a carriage return with or without one) ends a line of the studio's caption and is one carriage return in the MIDI file.
- `language` is a language tag (BCP 47, RFC 5646) for the whole text: `"en"`, `"ja"`, `"ko"`, `"pt-BR"`, `"zh-Hant-TW"`. Its syntax is checked, not whether its subtags are registered.
- `marks` are ranges of the text with their own `language` or a pronunciation `hint` (kept as you give it), each `{"from": 0, "to": 3, "hint": "..."}`, in order and apart.

A vocal track can be made and written before there is any instrument track, and keeps its words when its guide is deleted.

**Places in the text.** `from`, `to` and a syllable's end count the text's code points from 0: a precomposed letter, a precomposed syllable block or a kanji is one; a letter with a combining accent after it is two. A place may not fall between a letter and its combining marks, between conjoining letters that join into one syllable block, or inside a carriage return and newline line ending (`BAD_LYRICS`).

## Voicebanks and vocoders

`get_voices` reads `resources/` and its subfolders. A voicebank is a folder with a `character.txt`. Its `type` is `"utau"` for a Classic UTAU one, sung from its recordings, or `"diffsinger"` for one whose `dsconfig.yaml` declares an acoustic model; another `dsconfig.yaml`, such as a duration or pitch model's, is not one. A voicebank of any other type is not sung (`"other_type"` in `problems`). A vocoder is a folder with a `vocoder.yaml`. Each voicebank gives:

- `character`: `"file"` when its `character.txt` is there, else why not: without it the engine does not sing it;
- `voice_colors`, when it names any (`character_yaml_problem` when its `character.yaml` could not be read), and of a DiffSinger one `voice_colors_without_speaker`, those its `dsconfig.yaml` names no speaker for: OpenUtau sings with its first speaker in their place;
- `expression`, whether the engine is ready or not (`get_voices` leaves it out only when `engine` is null): the controls of `write_expression` it takes (`taken`), those it does not and why (`not_taken`), and those its files do not tell (`not_known`).

A DiffSinger one also gives:

- `acoustic`: `"file"` when its acoustic model file is there, else why not;
- its languages as its files write them: `language_ids` (the keys of its language table) and `dictionaries`, with `num_lang` and `use_lang_id`. These can differ, and none says whether or how well a language is sung: ask the person;
- `vocoder_name`, the vocoder its config names (a name, not a folder), and `bundled_vocoder`, its own `dsvocoder` folder when that vocoder's config could be read;
- `matching_vocoders`: the vocoders whose models are there and which the engine takes this voicebank's output to: sample rate, hop, window, FFT size, mel bins, lowest and highest mel frequency and mel scale equal, and a mel base it takes on both sides (it converts one to the other);
- `settings_defaulted`: which of those settings its config leaves out, so that the engine's own value holds. A vocoder says the same of its own. When `engine` is null such a value is not known, and never matches.

Bandroom never follows a link and reads nothing outside `resources/`. `problems` lists what it could not read or look into, by path (`""` is `resources/` itself): `"link"`, `"unreadable"`, `"invalid"` (not YAML or JSON of the right shape), `"not_file"` (a config's name on a folder). A path a config names, or a track's voice or vocoder, is checked part by part and may also be `"outside"` (absolute, or leaving `resources/`), `"not_folder"` (a part on the way, or the folder, is not one), `"not_file"` or `"missing"`. Only `"missing"` says that a thing is not there.

## Fitting lyrics to a melody

1. Read the melody of the instrument track to follow (its guide): `get_state` with `detail="melody"` and `track`. Its `notes` are every note the track plays over the whole song, in order, each `[number, start, section, pitch, duration, velocity]`: the note number (from 1), the song position (`bar:beat:tick`) and its section among them. Keep its `melody`.
2. Split the text into syllables and choose the notes for each. Write the words again whole, with their `fit`:

`{"track": "Lead vocal", "text": "Sun is rising\n", "language": "en", "fit": {"track": "Lead", "melody": "<the melody you read>", "syllables": [[4, [1]], [7, [2]], [9, [3]], [14, [4, 5]]]}}`

Each syllable is `[end, notes]`: the text from where the syllable before ended up to `end`, sung on those notes. The first note is its onset; the others hold it on (a melisma or a held vowel), so it lasts to the end of the last. `[]` leaves that text out of MIDI lyric events and timed captions. The written text stays. Notes no syllable lists are not sung. Above, `"Sun "` (0–4) is on note 1, `"is "` on note 2, `"ri"` on note 3 and `"sing\n"` on notes 4 and 5.

The syllables run in the text's order and end at its end. List notes in the order they play. Each must start later than the previous one in that fit (`BAD_LYRICS` identifies the offending note). The guide is only read: its owner, lock and mute do not matter. `fit.track` must be an instrument track.

**Verses on a repeated melody.** Fit `"Verse 1"` to notes 1–5 and `"Verse 2"` to notes 6–10 of the same guide, as two vocal tracks or one whose fit lists both verses.

**Harmony and choir.** Each vocal track sings one note at a time. Several can follow the same guide and sing the same notes with different voices or pick different notes of each chord. You can also write each part on a separate guide instrument and fit its vocal track to that guide.

## When the melody changes

A fit holds while the melody it was made on is the guide's: the same notes in the same order, at the same ticks, lengths and pitches. An edit that changes those makes it `stale` (notes added, removed, moved, lengthened or repitched, a transposition, a section moved, added or left out where the guide plays, the guide deleted); one that leaves them keeps it (velocity, automation, a note lyric, an order that plays the same notes at the same ticks). An edit reports vocal tracks newly stale in `lyrics_stale` (a `count` when the answer has much else to list). A stale fit keeps all it holds, but until you write it again its words are not sent or shown in time and the track cannot be rendered. No render is changed by this: `line` says whether the track has one. A rename or tempo change keeps the fit. An instrument track made again under the same name is another track. Writing the melody back as it was makes the fit current again.

A copy of a section (`copy_of`) can take in what a vocal track sings there: its words, fit and expression, refitted to the copied notes (see `structure`). Even with a current fit, a section put in another's place can leave vocal expression behind. Check `expression.not_sung` in lyrics detail and see "Changing the arrangement" in `directions` before changing the order.

A write with a `melody` that is not the guide's now is refused (`BAD_LYRICS`, `where` is `fit.melody`): read it again.

## Reading lyrics

`get_state` with `detail="lyrics"` and `track` (a vocal track) gives the written fields, the track's `owner`, the `mix` heard (`own_mix` lists the keys the track sets), the fit's `state` (`current`, `stale` or `none`) and its `guide` (null when gone). Its `line` is `rendered`, `none` or `unreadable` (`work_unavailable` says why), with the `current` render it plays, the newest sing `request` and `needs` (`fit`, `voice`, and `vocoder` with a DiffSinger voicebank): see `singing`. A current fit gives each syllable as `[piece, notes, start, end]` (no positions for a piece not sung) and `input`, which changes with what is sung; a stale fit gives its `pieces`. `expression`, when any is written, is what each note is written with now, and what is kept for notes not sung now (see `expression`). With `bars` the read gives only the syllables, notes and rendered sounds there. `detail="song"` summarizes each vocal track’s fit `state`, with `guide` for a fit and `voice` and `vocoder` when chosen. Read the words in `detail="lyrics"`. The melody read gives what the vocal tracks following it sing on its notes (`sung`) and the `stale` ones.

With a voice or vocoder, `detail="lyrics"` also reads `resources/` and gives `resources`:

- `voice`: what `get_voices` gives for it, or its `problem`;
- `vocoder`: its `model` and `settings_defaulted`, or its `problem` (`"none_named"`: the voice is a DiffSinger one and the track names no vocoder, so it cannot be sung). With a Classic voice, `used` is false. With a DiffSinger voice there, how the two compare: `settings_matched`, `settings_differ` (each `[voicebank's, vocoder's]`), `settings_converted` (a mel base the engine converts), `settings_not_taken` (a value the engine does not take), `settings_unknown`, and `agrees` when none differs, is not taken or is unknown and both models are there;
- `languages`, but for a Classic voice, whose files name none: for each language tag of the words, the whole text's and each mark's, whether it is among the voicebank's `language_ids` and its `dictionaries`, letter for letter (`true` or `false`, `null` when that list is not known).

If the resource reader fails, `resources_unavailable` says why, and the rest of the read is as usual.

## Lyrics and note lyrics

A note's own `lyric` (see `tools`) is a note lyric: MIDI text on that note, with no voice. Both go into the MIDI file as lyric events in time order: each note lyric on its note, each syllable of a current fit at its onset. A MIDI file cannot say which vocal track a lyric event belongs to; Bandroom keeps them apart.

## Who writes lyrics

You must own the vocal track to write its words or expression or request a render (`NOT_OWNER` if locked). Changing its voice settings with `set_track` also requires the main role.

## The studio

Every track has a mute button. In either Track or Mix, the person can lock or unlock one track or all tracks using the padlocks. A vocal track’s header shows render status. Pressing ⓘ reveals what its render’s models were given. In Track, open Lyrics to see the caption. The selector names one source at a time, a vocal track's lyrics or a track's note lyrics. Focusing an instrument shows its first currently fitted vocal or its note lyrics. If it has neither, the caption can show another track. Clicking a vocal track's name, or choosing its lyrics in the selector, focuses that vocal track: its own words, on its guide's notes. Choosing note lyrics focuses their track. Vocal tracks not fitted now are listed too, with why and their words.

**Sing** renders the focused vocal track whole when it is ready; Mix hides the caption and Sing. The tool `sing` asks an open studio page to render one. Renders, how words are said, and hearing them: `get_guide('singing')`.
