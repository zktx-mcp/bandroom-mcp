# Lyrics: words to sing, fitted to a melody

Lyrics are kept apart from the notes. A melody can be moved, copied or cut and the words stay as written; you fit them to the melody as it is now. A verse sung twice on the same notes is two lyrics on the same melody.

The person sees the words in the studio's caption, and the MIDI file carries them as lyric events. A voice sings them only once the person sings the line in the studio (**Sing**, below): that sung line is kept with the project, and Play and `listen` mix it at the lyrics' `mix`. The track still plays its instrument; the MIDI file has no voice.

## Writing lyrics

```json write_lyrics
{"lyrics": "verse1", "text": "Sun is rising\n", "language": "en", "voice": "choir/soprano", "vocoder": "choir/soprano/dsvocoder"}
```

- `lyrics` is their name. A call writes them whole: what it leaves out (`language`, `marks`, `voice`, `vocoder`, `fit`, `mix`) is taken away, so give them again with every write. Give only the name to take the lyrics away; `revert` brings them back.
- `text` is the words exactly as they are sung and shown. A space ends a word, a line ending (a newline, or a carriage return with or without one) ends a line of the studio's caption and is one carriage return in the MIDI file.
- `language` is a language tag (BCP 47, RFC 5646) for the whole text: `"en"`, `"ja"`, `"ko"`, `"pt-BR"`, `"zh-Hant-TW"`. Its syntax is checked, not whether its subtags are registered.
- `marks` are ranges of the text with their own `language` or a pronunciation `hint` (kept as you give it), each `{"from": 0, "to": 3, "hint": "..."}`, in order and apart.
- `voice` is the voicebank that sings the lyrics and `vocoder` the vocoder they are sung with, each by its folder's path inside the project's `Resources/` folder: folder names with `/` between them, none empty or starting with `.` (`"choir/soprano"`, `"tenor"`). `get_voices` lists them. Bandroom keeps each as written, whether or not it is there. Leave out `vocoder` and none is chosen, not even the voicebank's own. Parts may share one vocoder or use different ones.
- `mix`: how loud the sung line is and where, `{"volume": 90, "pan": 40}`, each 0–127 (default volume 100, pan 64 center; 0 left, 127 right; volume 0 silent). It is not part of what is sung: changing it keeps the line.

Lyrics can be written before there is any track, and stay when their track is deleted.

**Places in the text.** `from`, `to` and a syllable's end count the text's characters from 0, as code points: a precomposed letter, a precomposed syllable block or a kanji is one; a letter written with a combining accent after it is two. A place may not fall between a letter and its combining marks, between conjoining letters that join into one syllable block, or between the carriage return and newline of one line ending (`BAD_LYRICS`). Nothing else about what reads as one character is checked.

## Voicebanks and vocoders

`get_voices` reads `Resources/` and its subfolders. A voicebank is a folder whose `dsconfig.yaml` declares an acoustic model. Another `dsconfig.yaml`, such as a duration or pitch model's, is not a voicebank. A vocoder is a folder with a `vocoder.yaml`. Each voicebank gives:

- `acoustic`: `"file"` when its acoustic model file is there, else why not;
- what its files say of its languages, each list as written where it is: `language_ids` (the keys of its language table) and `dictionaries`, with `num_lang` and `use_lang_id`. These lists can differ, and none says whether or how well a language is sung: ask the person;
- `vocoder_name`, the vocoder its config names (a name, not a folder), and `bundled_vocoder`, its own `dsvocoder` folder when that vocoder's config could be read;
- `matching_vocoders`: the vocoders whose models are there and whose eight acoustic settings (sample rate, hop, window, FFT size, mel bins, lowest and highest mel frequency, mel scale) the voicebank writes the same. A setting either leaves out never matches.

Bandroom never follows a link, and reads nothing outside `Resources/`. `problems` lists what it could not read or did not look into, by path (`""` is `Resources/` itself): `"link"`, `"unreadable"`, `"invalid"` (not YAML or JSON of the right shape), `"not_file"` (a config's name on a folder). A path a config names, or a lyrics' voice or vocoder, is looked at part by part, so it may also be `"outside"` (an absolute path, or one leaving `Resources/`), `"not_folder"` (a part on the way, or the folder, is not one), `"not_file"` or `"missing"`. Only `"missing"` says that a thing is not there.

## Fitting lyrics to a melody

1. Read the melody: `get_state` with `detail="melody"` and `track`. Its `notes` are every note the track plays over the whole song, in order, each `[number, start, section, occurrence, pass, pitch, duration]`: the performed note number (from 1), the song position (`bar:beat:tick`), which section, which time it plays, which pass of a repeat. A section played twice gives its notes twice, with other numbers. Keep its `melody`.
2. Split the text into syllables and choose the notes for each. Write the lyrics again whole, with their `fit`:

`{"lyrics": "verse1", "text": "Sun is rising\n", "language": "en", "voice": "choir/soprano", "vocoder": "choir/soprano/dsvocoder", "fit": {"track": "Vocal", "melody": "<the melody you read>", "syllables": [[4, [1]], [7, [2]], [9, [3]], [14, [4, 5]]]}}`

Each syllable is `[end, notes]`: the text from where the syllable before ended up to `end`, sung on those notes. The first note is its onset; the others hold it on (a melisma or a held vowel), so it lasts to the end of the last. `[]` is text not sung (a word for a later verse, a breath mark): it is neither sent nor shown. Notes no syllable lists are not sung. Above, `"Sun "` (0–4) is on note 1, `"is "` on note 2, `"ri"` on note 3 and `"sing\n"` on notes 4 and 5.

3. When the melody changes, read it again and write the same call with the new `melody` and the syllables on its notes now.

The syllables run in the text's order and end at its end. The notes are listed in the order they play, each starting after the one listed before it: one lyrics is one line, so of a chord only one note can be sung (`BAD_LYRICS` names the one that cannot).

**Verses on a repeated melody.** Fit `"verse1"` to notes 1–5 and `"verse2"` to notes 6–10 of the same track. Several lyrics may be fitted to one track, each with its own voice (a harmony on the lead's notes); a choir of other parts is a track per part, each with its lyrics. Parts take turns or sing together by the notes their fits list.

## When the melody changes

A fit holds while the melody it was made on is the track's: the same notes in the same order, at the same ticks, lengths and pitches. An edit that changes those makes it `stale` (notes added, removed, moved, lengthened or repitched, a transposition, a section moved, repeated or left out where the track plays, the track deleted); one that leaves them keeps it (velocity, automation, a note lyric, an order that plays the same notes at the same ticks). Every write's answer lists the lyrics it left stale in `lyrics_stale` (a `count` when the answer has much else to list). Stale lyrics keep all they hold but are not sung, sent or shown in time until you write the fit again. A rename, a tempo change or an edit to another track keeps the fit; a tempo change still makes the sung line stale. A track made again under the same name is another track. An undo that brings the melody back makes the fit current again.

A write with a `melody` that is not the track's now is refused (`BAD_LYRICS`, `where` is `fit.melody`): read it again.

## Reading lyrics

`get_state` with `detail="lyrics"` and `lyrics` gives the written fields, the `mix` heard (`own_mix`: the levels set), the fit's `state` (`current`, `stale` or `none`) and `track` (null when gone). The sung `line` is `current` (its id, seconds and time made in `current`), `stale` (sung before a change to what is sung: the person sings it again), `none`, or `unreadable` (`work_unavailable` says why); `needs` lists what must be written before it can be sung (`fit`, `voice`, `vocoder`). A current fit gives each syllable as `[piece, notes, start, end]` (no positions for a piece not sung) and `sung_input_hash`, which changes with what a singing synthesizer is given (syllables, notes and seconds, language, marks, voice, vocoder). A stale fit gives its `pieces`. The summary counts lyrics (`lyrics_count`), `detail="song"` lists each with `state`, `track`, `voice` and `vocoder`, and the melody read gives what current lyrics sing on its notes (`sung`) and the `stale` ones.

With a voice or vocoder, `detail="lyrics"` also reads `Resources/` and gives `resources`:

- `voice`: what `get_voices` gives for it, or its `problem`;
- `vocoder`: its `model`, or its `problem`; with the voice there too, how the two compare: `settings_matched`, `settings_differ` (each `[voicebank's, vocoder's]`), `settings_unknown` (left out by either), and `agrees` when all eight match and both models are there;
- `languages`: for each language tag of the lyrics, the whole text's and each mark's, whether it is among the voicebank's `language_ids` and its `dictionaries`, as written, letter for letter (`true` or `false`, `null` when that list is not known).

When `Resources/` cannot be read at all (no Node.js, the reader failed, the project's log not at its path), `resources_unavailable` says why, and the rest of the read is as usual.

## Lyrics and note lyrics

A note's own `lyric` (see `tools`) is a note lyric: MIDI text on that note, the same every time its clip plays, with no voice. Lyrics are what a voice sings. Both go into the MIDI file as lyric events: each note lyric on its note, each syllable of current lyrics at its onset, in time order. A MIDI file cannot say which part a lyric event belongs to, so several parts on one track sit side by side there; Bandroom keeps them apart, and the caption shows one at a time.

## Who writes lyrics

What a track sings is its owner's: writing, changing or taking away lyrics that a track sings now, or fitting lyrics to a track, needs that track's ownership (`NOT_OWNER` on a locked track). Lyrics no track sings are the main agent's (`NOT_MAIN` for another role).

## The studio

The caption above the tracks shows one source at a time, named in its selector: lyrics a track sings, or a track's note lyrics. Selecting a track shows its first lyrics, else its note lyrics. Lyrics not sung now are listed too, with why (not fitted, the melody changed, the track is gone) and their words. Each lyrics is named with its voice and vocoder as written.

**Sing** sings the lyrics shown with their voice and vocoder on this computer and keeps the line with the project, unless they or their files changed meanwhile (`SUNG_LINE_CHANGED`); when the files are not those of the line kept, it says which first. Each lyrics has a vocal track with its waveform; Play and `listen` mix the current line, and `listen` names in `sung` the lines that added to its audio. Every kept line stays, so an undo plays the line made for that state again. The guide instrument plays and is switched off on its own; **M** switches a track or lyrics off for Play and `listen` alike. Times and pitches are the fitted notes'; the voicebank predicts breathiness and tension. It needs a DiffSinger voicebank with a `dsvariance` folder whose model takes phoneme durations and predicts only those two, at most one speaker, a vocoder with the same settings, notes with no rest or overlap, and in each sung syllable one mark whose `hint` is a phoneme key with the syllable's language (`"ko/a"`; `get_voices` does not list the keys, so ask the person), the rest spaces or punctuation. Otherwise it says why (`CANNOT_SING`; unreadable file: `VOICE_UNAVAILABLE`; changed: `VOICE_CHANGED`).
