# Lyrics: words to sing, fitted to a melody

Words a voice sings live on a vocal track, kept apart from the notes. Melody edits keep the words. Refit on request.

The studio's caption shows the words, and the MIDI file carries them as lyric events. A voice sings them only once the studio renders the vocal track whole (**Sing**, below); Play and `listen` mix that render at the track's `mix` until it is rendered again, whatever changed since. The guide track still plays its instrument; the MIDI file has no voice.

## Vocal tracks

```json create_track
{"track": "Lead vocal", "kind": "vocal", "voice": "choir/soprano", "vocoder": "choir/soprano/dsvocoder"}
```

- A track is an instrument track (`kind` `"instrument"`, the default) or a vocal track (`kind` `"vocal"`), fixed when it is made. Names are unique across both kinds. A vocal track has no channel, instrument or clips (`NOT_INSTRUMENT`); words are written only to a vocal track (`NOT_VOCAL`).
- `voice` is the voicebank that sings the track and `vocoder` the vocoder it is sung with, each by its folder's path inside `Resources/`: folder names with `/` between them, none empty or starting with `.` (`"choir/soprano"`). `get_voices` lists them. Each is kept as written, whether or not it is there. Without `vocoder` none is chosen, not even the voicebank's own; tracks may share one.
- `lexicons`: a language's pronunciation lexicon, a file inside `Resources/`: `{"en": "lexicons/en.dict"}`. None is guessed. Another path, or a language tag that is not one, is refused (`BAD_VOCAL_SETTING`), as for `voice` and `vocoder`.
- `mix`: `{"volume": 90, "pan": 40}`, each 0–127 (default volume 100, pan 64 center; 0 left, 127 right). It has no effect sends (`BAD_MIX`) and is not rendered: changing it needs no new render. The person can set it in the studio too (`mix_set` in the history).
- `set_track` changes `voice`, `vocoder`, `lexicons`, `mix` and the name (`new_name`), and `unset` takes away `voice`, `vocoder` or `lexicons`. None of these changes the audio the track keeps.
- `delete_track` deletes a vocal track with its words and the audio it keeps. A new track made later under the same name inherits nothing.
- A new vocal track starts muted in the studio until the person switches it on.

## Writing lyrics

`{"track": "Lead vocal", "text": "Sun is rising\n", "language": "en"}` with `write_lyrics`:

- `track` is the vocal track. A call writes the words whole: what it leaves out (`language`, `marks`, `fit`) is taken away, so give them again with every write. Give only the track to clear the words: the track, its voice, mix and kept audio stay.
- `text` is the words exactly as they are sung and shown. A space ends a word, a line ending (a newline, or a carriage return with or without one) ends a line of the studio's caption and is one carriage return in the MIDI file.
- `language` is a language tag (BCP 47, RFC 5646) for the whole text: `"en"`, `"ja"`, `"ko"`, `"pt-BR"`, `"zh-Hant-TW"`. Its syntax is checked, not whether its subtags are registered.
- `marks` are ranges of the text with their own `language` or a pronunciation `hint` (kept as you give it), each `{"from": 0, "to": 3, "hint": "..."}`, in order and apart.

A vocal track can be made and written before there is any instrument track, and keeps its words when its guide is deleted.

**Places in the text.** `from`, `to` and a syllable's end count the text's code points from 0: a precomposed letter, a precomposed syllable block or a kanji is one; a letter with a combining accent after it is two. A place may not fall between a letter and its combining marks, between conjoining letters that join into one syllable block, or inside a carriage return and newline line ending (`BAD_LYRICS`).

## Voicebanks and vocoders

`get_voices` reads `Resources/` and its subfolders. A voicebank is a folder whose `dsconfig.yaml` declares an acoustic model; another `dsconfig.yaml`, such as a duration or pitch model's, is not one. A vocoder is a folder with a `vocoder.yaml`. Each voicebank gives:

- `acoustic`: `"file"` when its acoustic model file is there, else why not;
- its languages as its files write them: `language_ids` (the keys of its language table) and `dictionaries`, with `num_lang` and `use_lang_id`. These can differ, and none says whether or how well a language is sung: ask the person;
- `vocoder_name`, the vocoder its config names (a name, not a folder), and `bundled_vocoder`, its own `dsvocoder` folder when that vocoder's config could be read;
- `matching_vocoders`: the vocoders whose models are there and whose eight acoustic settings (sample rate, hop, window, FFT size, mel bins, lowest and highest mel frequency, mel scale) equal the voicebank's. Only the voicebank's hop size and lowest and highest mel frequency have a value when left out: 512 samples, 40 Hz and 16000 Hz (`settings_defaulted` names those). No other key stands in for them; any other setting left out or written otherwise has none and never matches.

Bandroom never follows a link and reads nothing outside `Resources/`. `problems` lists what it could not read or look into, by path (`""` is `Resources/` itself): `"link"`, `"unreadable"`, `"invalid"` (not YAML or JSON of the right shape), `"not_file"` (a config's name on a folder). A path a config names, or a track's voice or vocoder, is checked part by part and may also be `"outside"` (absolute, or leaving `Resources/`), `"not_folder"` (a part on the way, or the folder, is not one), `"not_file"` or `"missing"`. Only `"missing"` says that a thing is not there.

## Fitting lyrics to a melody

1. Read the melody of the instrument track to follow (its guide): `get_state` with `detail="melody"` and `track`. Its `notes` are every note the track plays over the whole song, in order, each `[number, start, section, occurrence, pass, pitch, duration]`: the note number (from 1), the song position (`bar:beat:tick`), which section, which time it plays, which pass. A section played twice gives its notes twice, with other numbers. Keep its `melody`.
2. Split the text into syllables and choose the notes for each. Write the words again whole, with their `fit`:

`{"track": "Lead vocal", "text": "Sun is rising\n", "language": "en", "fit": {"track": "Lead", "melody": "<the melody you read>", "syllables": [[4, [1]], [7, [2]], [9, [3]], [14, [4, 5]]]}}`

Each syllable is `[end, notes]`: the text from where the syllable before ended up to `end`, sung on those notes. The first note is its onset; the others hold it on (a melisma or a held vowel), so it lasts to the end of the last. `[]` is text not sung: it is neither sent nor shown. Notes no syllable lists are not sung. Above, `"Sun "` (0–4) is on note 1, `"is "` on note 2, `"ri"` on note 3 and `"sing\n"` on notes 4 and 5.

The syllables run in the text's order and end at its end. The notes are listed in the order they play, each starting after the one listed before it: one vocal track is one line, so of a chord only one note can be sung (`BAD_LYRICS` names the one that cannot). The guide is only read: its owner, lock and mute do not matter. `fit.track` must be an instrument track.

**Verses on a repeated melody.** Fit `"Verse 1"` to notes 1–5 and `"Verse 2"` to notes 6–10 of the same guide, as two vocal tracks or one whose fit lists both passes. Several vocal tracks may follow one guide, each with its own voice (a harmony on the lead's notes); a choir of other parts is a guide per part, each followed by its vocal track.

## When the melody changes

A fit holds while the melody it was made on is the guide's: the same notes in the same order, at the same ticks, lengths and pitches. An edit that changes those makes it `stale` (notes added, removed, moved, lengthened or repitched, a transposition, a section moved, repeated or left out where the guide plays, the guide deleted); one that leaves them keeps it (velocity, automation, a note lyric, an order that plays the same notes at the same ticks). An edit reports vocal tracks newly stale in `lyrics_stale` (a `count` when the answer has much else to list). A stale fit keeps all it holds, but until you write it again its words are not sent or shown in time and the track cannot be rendered; its kept audio still plays. A rename or tempo change keeps the fit. An instrument track made again under the same name is another track. Writing the melody back as it was makes the fit current again.

A write with a `melody` that is not the guide's now is refused (`BAD_LYRICS`, `where` is `fit.melody`): read it again.

## Reading lyrics

`get_state` with `detail="lyrics"` and `track` (a vocal track) gives the written fields, the track's `owner`, the `mix` heard (`own_mix`: the levels it sets), the fit's `state` (`current`, `stale` or `none`) and its `guide` (null when gone). Its `line` is `rendered`, `none` or `unreadable` (`work_unavailable` says why), with the `current` render it plays, the newest sing `request` and `needs` (`fit`, `voice`, `vocoder`): see `singing`. A current fit gives each syllable as `[piece, notes, start, end]` (no positions for a piece not sung) and `input`, which changes with what is sung; a stale fit gives its `pieces`. `detail="song"` lists each vocal track's fit `state`, `guide`, `voice` and `vocoder`, not its words; the melody read gives what the vocal tracks following it sing on its notes (`sung`) and the `stale` ones.

With a voice or vocoder, `detail="lyrics"` also reads `Resources/` and gives `resources`:

- `voice`: what `get_voices` gives for it, or its `problem`;
- `vocoder`: its `model`, or its `problem`; with the voice there too, how the two compare: `settings_matched`, `settings_differ` (each `[voicebank's, vocoder's]`), `settings_unknown` (those either has no value for), `settings_defaulted` (as `get_voices` gives it), and `agrees` when all eight match and both models are there;
- `languages`: for each language tag of the words, the whole text's and each mark's, whether it is among the voicebank's `language_ids` and its `dictionaries`, letter for letter (`true` or `false`, `null` when that list is not known).

If the resource reader fails, `resources_unavailable` says why, and the rest of the read is as usual.

## Lyrics and note lyrics

A note's own `lyric` (see `tools`) is a note lyric: MIDI text on that note, the same every time its clip plays, with no voice. Both go into the MIDI file as lyric events in time order: each note lyric on its note, each syllable of a current fit at its onset. A MIDI file cannot say which vocal track a lyric event belongs to; Bandroom keeps them apart.

## Who writes lyrics

A vocal track is its owner's, like any track: writing its words, changing what sings it and singing it need its ownership (`NOT_OWNER` on a locked vocal track).

## The studio

Every track has one head in track order, each with its mute and its lock; a vocal track's head says how its render stands, and its ⓘ shows what its render's models were given. In Track, the caption shows one source at a time, named in its selector: a vocal track's lyrics or a track's note lyrics. Focusing an instrument track shows the first vocal track following it, or its note lyrics. Clicking a vocal track's name, or choosing its lyrics in the selector, focuses that vocal track: its own words, on its guide's notes. Choosing note lyrics focuses their track. Vocal tracks not fitted now are listed too, with why and their words.

**Sing** renders the focused vocal track whole when it is ready; Mix hides the caption and Sing. The tool `sing` asks an open studio page to render one. Renders, how words are said, and hearing them: `get_guide('singing')`.
