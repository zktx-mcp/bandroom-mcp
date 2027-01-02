# Instruments

An instrument track starts with one instrument and may switch instruments during the song. For a vocal track, choose a voicebank instead (see `lyrics`). From a General MIDI soundfont, such as Bandroom's own, give `create_track` or `set_track` a program number or the full name below. Capitalization and punctuation do not matter. For example, `electric bass finger` matches the full name. For drums give `"drums"`. From any other soundfont, choose by its own sound names (see Is it a General MIDI soundfont below).

| Family | Programs (number and name) |
|---|---|
| Piano | 0 Acoustic Grand Piano, 1 Bright Acoustic Piano, 2 Electric Grand Piano, 3 Honky-tonk Piano, 4 Electric Piano 1, 5 Electric Piano 2, 6 Harpsichord, 7 Clavinet |
| Chromatic percussion | 8 Celesta, 9 Glockenspiel, 10 Music Box, 11 Vibraphone, 12 Marimba, 13 Xylophone, 14 Tubular Bells, 15 Dulcimer |
| Organ | 16 Drawbar Organ, 17 Percussive Organ, 18 Rock Organ, 19 Church Organ, 20 Reed Organ, 21 Accordion, 22 Harmonica, 23 Tango Accordion |
| Guitar | 24 Acoustic Guitar (nylon), 25 Acoustic Guitar (steel), 26 Electric Guitar (jazz), 27 Electric Guitar (clean), 28 Electric Guitar (muted), 29 Overdriven Guitar, 30 Distortion Guitar, 31 Guitar Harmonics |
| Bass | 32 Acoustic Bass, 33 Electric Bass (finger), 34 Electric Bass (pick), 35 Fretless Bass, 36 Slap Bass 1, 37 Slap Bass 2, 38 Synth Bass 1, 39 Synth Bass 2 |
| Strings | 40 Violin, 41 Viola, 42 Cello, 43 Contrabass, 44 Tremolo Strings, 45 Pizzicato Strings, 46 Orchestral Harp, 47 Timpani |
| Ensemble | 48 String Ensemble 1, 49 String Ensemble 2, 50 Synth Strings 1, 51 Synth Strings 2, 52 Choir Aahs, 53 Voice Oohs, 54 Synth Voice, 55 Orchestra Hit |
| Brass | 56 Trumpet, 57 Trombone, 58 Tuba, 59 Muted Trumpet, 60 French Horn, 61 Brass Section, 62 Synth Brass 1, 63 Synth Brass 2 |
| Reed | 64 Soprano Sax, 65 Alto Sax, 66 Tenor Sax, 67 Baritone Sax, 68 Oboe, 69 English Horn, 70 Bassoon, 71 Clarinet |
| Pipe | 72 Piccolo, 73 Flute, 74 Recorder, 75 Pan Flute, 76 Blown Bottle, 77 Shakuhachi, 78 Whistle, 79 Ocarina |
| Synth lead | 80 Lead 1 (square), 81 Lead 2 (sawtooth), 82 Lead 3 (calliope), 83 Lead 4 (chiff), 84 Lead 5 (charang), 85 Lead 6 (voice), 86 Lead 7 (fifths), 87 Lead 8 (bass + lead) |
| Synth pad | 88 Pad 1 (new age), 89 Pad 2 (warm), 90 Pad 3 (polysynth), 91 Pad 4 (choir), 92 Pad 5 (bowed), 93 Pad 6 (metallic), 94 Pad 7 (halo), 95 Pad 8 (sweep) |
| Synth effects | 96 FX 1 (rain), 97 FX 2 (soundtrack), 98 FX 3 (crystal), 99 FX 4 (atmosphere), 100 FX 5 (brightness), 101 FX 6 (goblins), 102 FX 7 (echoes), 103 FX 8 (sci-fi) |
| Ethnic | 104 Sitar, 105 Banjo, 106 Shamisen, 107 Koto, 108 Kalimba, 109 Bagpipe, 110 Fiddle, 111 Shanai |
| Percussive | 112 Tinkle Bell, 113 Agogo, 114 Steel Drums, 115 Woodblock, 116 Taiko Drum, 117 Pitched Tom, 118 Synth Drum, 119 Reverse Cymbal |
| Sound effects | 120 Guitar Fret Noise, 121 Breath Noise, 122 Seashore, 123 Bird Tweet, 124 Telephone Ring, 125 Helicopter, 126 Applause, 127 Gunshot |

- The drum kit is one track with `"drums"`; its notes are drum numbers. In a kit of a General MIDI soundfont: 35/36 kick, 37 rim, 38/40 snare, 39 clap, 42 closed hi-hat, 44 pedal hi-hat, 46 open hi-hat, 41/43/45/47/48/50 toms from low to high, 49/57 crash, 51/59 ride, 53 ride bell, 55 splash, 52 china, 54 tambourine, 56 cowbell.
- An instrument the song already uses may also be given as `get_state` shows it (`gm.cello`).
- Changing a track's instrument keeps its notes and its name.
- Each family has its own default pan and reverb (see `mix`).

## Is it a General MIDI soundfont

A soundfont does not say whether its programs 0–127 are the General MIDI instruments. Program 40 can be a violin in one and a bell in another. The person says it, and the project keeps the answer for that file's content. `get_sounds` shows it as `general_midi` on each soundfont: `true`, `false`, or `null` while nobody has said. Bandroom's own soundfont is `true` from the start.

- `get_sounds` always gives a soundfont's own names. Without `program` or `search` it lists the `sounds` at its program numbers, one each, with `programs_with_variations` and `drum_kits` for the rest.
- In a General MIDI soundfont the names above also choose sounds, and the instrument family supplies the default mix for new pitched tracks that send a starting instrument. Imported parts receive no default mix even when that instrument is enabled. `general_midi` beside a sound is the General MIDI name of its program. A track whose sound goes by that name, in `instrument_name`, gives the file's own name for it as `preset`: the two can differ.
- In any other, `null` included, a sound is chosen by its own name or its numbers, and is shown by its own name. The tables above do not describe it. Its pitched sounds share a neutral default mix. Its drum kits are still chosen with `"drums"` or by name; the drum numbers above may not fit them.
- An imported part or a track that skips its starting instrument sends only explicit mix levels at setup. Check `unsent_mix` in track detail and see `mix` for the messages sent.
- `set_soundfont(general_midi=true, soundfont="piano/Grand.sf2")` writes down what the person says. If the person has not decided, show what `get_sounds` suggests and ask before marking the file. Names alone cannot establish this.
- The answer counts for sounds chosen from then on. What tracks already play stays as it is, name and mix too; choose the sound again to take the answer up.

## Which keys a sound has

`get_sounds(search="cello", keys=true)` gives each sound found its `keys`: the ranges of keys at which the sound has a zone, the entry that names the sample to play, with `velocities` where only some velocities have one. That a key has a zone does not prove that its sample plays. `null` means the synthesizer does not have the sound. The ranges come from the soundfont as the studio's synthesizer reads it.

- They are the keys the synthesizer looks up, not the ones you write. A section's `transpose`, a track's `coarse_tuning` or `key_shift` and other tunings move a note to another key first, and velocity sense moves its velocity. So a written note outside a range can still sound, and one inside it can be silent. `check_midi` tells which of the song's notes start no voice, and the key each was looked up with (see `editing`).
- A listed zone cannot tell you how a key sounds or whether a controller shapes it. Check emitted controls with a performed read for the track. Use `listen` for the sound, or ask the person to check those bars. See `expression` for guide sounds that depend on CC2.
- Give `program` or `search` with `keys`.

## More sounds in the soundfont

A soundfont can offer variations and drum kits beside its sounds in bank 0. Check `get_sounds` for the selected file. If two entries share a program, bank and bank LSB in that file, only its first entry at those numbers is active. The same name at other numbers can still be selected by number.

- **Variations**: another sound at the same program number, such as `Mellow Grand Piano` at program 0. `get_sounds()` says which programs have them; `get_sounds(program=0)` or `get_sounds(search="piano")` lists them with their `bank`.
- **Drum kits** have program numbers. The available kits depend on the soundfont. Use `get_sounds()` to list those in the default file.

Give a sound's exact name as the instrument: `create_track(track="Keys", instrument="Mellow Grand Piano")`, or `set_track(track="Drums", instrument="Brush")` on a drum track. A sound spelled exactly so comes before one that differs only in case. For the default soundfont, if it is a General MIDI one, a General MIDI name takes precedence over a matching sound name. Check the returned `instrument` reference.

## Sounds from other soundfonts

The person can put `.sf2`, `.sf3` and `.dls` files in `resources/` or its subfolders. The first eligible file by name directly in `resources/` is the default: a sound chosen without naming a soundfont is taken from it. If all files are in subfolders, name one explicitly, as in `get_sounds(soundfont="piano/Grand.sf2")`. The result lists the project’s soundfonts and describes the selected file.

Every sound you choose keeps the soundfont it was taken from, the default one too: its path and content (`resource`, with its SHA-256). This is the requested file. The synthesizer may select a different one, for example when General MIDI 1 ignores bank selection or the requested preset is unavailable. Check `soundfont_differences` in the performed read or the `soundfont` findings of `check_midi`. A null selection means the requested source could not be confirmed. When a DLS bank is used alongside another bank, selecting that file can take precedence over a numeric bank LSB. Check the reported variation and ask the person before changing sounds. A GS user drum set is no file's sound: its keys come from other kits by their numbers (see `song_info`). Adding files, renaming them or making another one the default never changes a sound chosen before. When that file is missing, cannot be read, or another file was put at its path, nothing plays in its place: Play, `listen` and WAV export report the track and the reason, and wait while an included track needs that sound anywhere in the song. Those are named in `needed_by`: on a shared channel they can be other tracks than the one that selects the sound, so switching that one off may not be enough. For WAV files with an explicit track list, a mute cannot remove a named track. The person can choose a different selection. A sound chosen while no soundfont could be read keeps none, so it plays nothing until it is chosen again once `resources/` holds a soundfont. Choosing the sound again, from a file there now, is how a track takes another file: a change of its sound, the person's choice unless they left it to you. Reading the written song and exporting ordinary MIDI need no soundfont. An RMIDI download needs its soundfonts even for muted tracks.

Give the soundfont with the instrument: `create_track(track="Keys", instrument="Grand Piano", soundfont="piano/Grand.sf2")`, or in `set_track`, or in an instrument change (`{"section": "B", "bar": 1, "instrument": "Strings", "soundfont": "orchestra/Strings.sf2"}`). The instrument is that soundfont's sound of that name, or its sound at that program number (`0`; in a General MIDI soundfont also `"Acoustic Grand Piano"`), or its drum kit for `"drums"`. Use the returned reference when you need to identify a stored instrument. Read back changes when names repeat across banks.

## An instrument by its numbers

To send exact numbers, for a synthesizer or device that has other sounds at them, give the instrument as an object: `program`, `bank` (bank select MSB, CC0), `bank_lsb` (bank select LSB, CC32) and `drums` (true for a drum kit), each but `program` optional.

```json set_track
{"track": "Keys", "instrument": {"program": 0, "bank": 121, "bank_lsb": 1}}
```

- General MIDI 2 devices choose variations with bank 121 and the bank LSB; Yamaha XG devices with bank 0 and the bank LSB. In GS a drum kit's `program` alone chooses it.
- A soundfont's kit chosen by its name, as `"drums"` or by its `program` alone plays in the studio from the file the track chose, in GS, XG and General MIDI 2. XG and General MIDI 2 ask for drums by a bank, which such a choice does not send. For a file that should ask for a kit in them, give the bank too: 127 in a song that starts with `xg_on`, as in `{"program": 0, "bank": 127, "drums": true}`, or 120 after `gm2_on`. The studio's synthesizer takes bank 126, XG's sound effects, for pitched sounds, not for a kit.
- A drum bank asks by number alone, so it can change the sound you hear. Where the chosen file has a kit at that bank and program itself, that kit plays. Most soundfonts keep theirs elsewhere; XG and General MIDI 2 then take a kit from any file the song plays from, usually one of the same program, and in XG from program 49 up it can be a kit of another program. Read the performed sound after such a change: it names the kit and its file. To keep one file's kit, choose it without a bank.
- Numbers at which the soundfont has a sound, with no bank LSB, are that sound: `{"program": 0, "bank": 8}` is the same as its name. Other numbers are kept as `sound.program_0_bank_121_bank_lsb_1`.
- The standard MIDI export and studio playback send the stored numbers. Studio playback looks for them in the soundfont the instrument keeps (`resource`). The performed read reports the sound the studio synthesizer selected (see `performed`), and lists a track that cannot be played under `lacking`. The RMIDI download can move sounds to different numbers.
- The track's result shows `bank` and `bank_lsb` when they are not 0. Instrument changes take the same object.
- `get_state` with `detail="track"` gives `instruments`: for each reference the track names (its instrument and each instrument change, kept ones included), the `instrument_name`, `preset` (the soundfont's own name for a sound that goes by its General MIDI name), the `program`, `bank` and `bank_lsb` the file sends, `drums`, the `soundfont` it names (`null` when it was taken from the default one), `resource`, the soundfont it plays from as it was chosen (left out when none was kept), and `general_midi` when it was chosen from a General MIDI one. References of such sounds from the default soundfont start with `gm.`, all others with `sound.`. Two choices with the same name have different references, such as `sound.b.strings_a@1` and `@2`; read their numbers there.

## In the MIDI file

A track sends bank select (CC0 and CC32) followed by a program change at the start unless `instrument_at_start` is `false`. The instrument name includes the soundfont path when the instrument names another file. An external player may choose a different sound if the requested one is missing. The studio’s RMIDI download (`.rmi`) embeds a sound bank. Check it separately in the intended player.

## Preview and download

In Studio the person can search and preview sounds without changing the song. To apply a sound, the work must be unlocked and playback stopped. On a track that sends its starting instrument, **Use this sound** or a double-click sets it by its numbers in the listed file. Later instrument changes remain in place. The song keeps the instrument definition and the file’s path and content hash. If the file has changed, the choice is refused. Reopen the list to choose again.

With `instrument_at_start: false`, the picker is preview only. Explicit MIDI program changes can still play, even on the first beat. For a requested change on a track you own, read the intended bars with `get_state(detail="performed", track=..., bars=...)`. Use the target in `written` to edit the relevant `instrument_changes` or `channel_messages` entry with `patch_midi` (see `editing`). Check the channel and the performed sound afterwards.

The studio checks RMIDI only when the person requests a download, even before the first bar. The result belongs to that request. Song detail does not check the file or report whether it was saved.

- The studio shows numbers changed in that file only, with the sound, soundfont, tick and receiving part. The studio counts parts from one and the performed read counts from zero. Setup is at tick zero.
- When sounds compete, a melody can use another bank at the same program and a kit can use another program. If raw GS messages send one instrument choice to both melody and drum parts, that choice can change bank for its melody but keeps its program. If its kit competes, only the other sound can move. Raw system messages stay unchanged. The check includes silent selections, the embedded sound bank and the receiver’s decisions when reading the file alone. It does not listen to audio or guarantee the same result in other players.
- A kit chosen without a bank sends no number that asks for a kit in General MIDI 2 or, off MIDI channel 10, in XG. The studio plays it as chosen. From the file alone Bandroom's synthesizer finds such a kit only as the file's first sound, and pitched sounds come before the kits most soundfonts have, also the one at program 0 that the file's unused parts start on. So the check usually plays another sound there, and the download is refused with the kits it lost. In GS a drum part asks for its kit without a bank. Giving a drum bank instead can change the kit you hear (see An instrument by its numbers). Either is a change to the song.
- If the file cannot be supplied, the studio gives the reason and identifies conflicting sounds when known. A track may be absent for setup or a song-wide message. See `errors` for the causes. Regular MIDI remains a separate operation.

Tell the person about these limits when they apply. Keep the original soundfonts and check the file in the intended player.

- When RMIDI is refused, ordinary MIDI keeps the written numbers and needs the sounds supplied separately. WAV keeps the Studio mix.
- Bandroom's synthesizer ignores linked modulators when it loads an SF2 soundfont. Their effect can be missing from both Studio playback and RMIDI. WAV records the mix as heard in Studio. To hear those links, try the original soundfont with ordinary MIDI in a player that supports them.

## Changing instrument during the song

A track may switch instrument at positions in the song: `set_track(track, instrument_changes=[...])`, the whole list each time, in any order.

```json set_track instrument_changes
[{"section": "B", "bar": 1, "instrument": "String Ensemble 1"}, {"section": "C", "bar": 1, "beat": 3, "instrument": "Mellow Grand Piano"}]
```

- `section`, the `bar` in it, and optional `beat` and `tick` say where (see Addresses in `structure`). Unless `instrument_at_start` is `false`, the track sets its own `instrument` at its opening (the pattern start for format 2). Changes may share that tick. Check `tick_order` and the last program sent on the channel (see `channel`).
- `program_name` and `midi_instrument_name` are the names the MIDI file gives the program and the instrument from there on; left out, the change is named by its sound.
- An instrument is anything `instrument` takes: a program number, a General MIDI name from a General MIDI soundfont, or a soundfont sound's name, with `soundfont` for another soundfont. A drum track changes only to drum kits.
- An empty list removes the changes that play; one kept but not played stays. `unset=["instrument_changes"]` takes the list away whole. `get_state` with `detail="track"` shows them.
- Each instrument change sends both bank selects and a program change. Its `port` and `channel` each default to the track's own. A standalone program change in `channel_messages` uses the channel's existing bank, including one selected by another track.
- On import, an instrument name (FF 04) is text. Bandroom restores a `name (soundfont path)` choice when it directly accompanies CC0, CC32 and the program change, in order at the same tick on the same destination. A program name (FF 08) can follow the instrument name before CC0. Channel prefixes and ports constrain the association. Keep the original text separate from any decision to change the sound.
- Changes move with their section when the order changes; one whose place the song does not have now is kept but not played (see `song_info`). Move them with `set_track`.
