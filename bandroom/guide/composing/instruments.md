# Instruments

A track plays one General MIDI instrument. Give `create_track` and `set_track` the program number or the exact name below (capitals and punctuation do not matter: `electric bass finger` is fine, `Electric Bass` is not). For drums give `"drums"`.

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

- The drum kit is one track with `"drums"`; its notes are drum numbers: 35/36 kick, 37 rim, 38/40 snare, 39 clap, 42 closed hi-hat, 44 pedal hi-hat, 46 open hi-hat, 41/43/45/47/48/50 toms from low to high, 49/57 crash, 51/59 ride, 53 ride bell, 55 splash, 52 china, 54 tambourine, 56 cowbell.
- An instrument the song already uses may also be given as `get_state` shows it (`gm.cello`).
- Changing a track's instrument keeps its notes and its name. Acoustic and electric pianos (programs 0–5) get the automatic sustain pedal; other instruments do not.
- Each family has its own default pan and reverb (see `mix`).

## More sounds in the soundfont

The project's default soundfont has more than the 128 General MIDI sounds. `get_sounds` lists them:

- **Variations**: another sound at the same program number, such as `Mellow Grand Piano` at program 0. `get_sounds()` says which programs have them; `get_sounds(program=0)` or `get_sounds(search="piano")` lists them with their `bank`.
- **Drum kits**: `Standard`, `Room`, `Power`, `Brush`, `Jazz`, `Orchestra` and more, each at its own program number. `get_sounds()` lists them all.

Give a sound's exact name as the instrument: `create_track(track="Keys", instrument="Mellow Grand Piano")`, or `set_track(track="Drums", instrument="Brush")` on a drum track. The song adds it to its library as `sound.<name>` with its program and bank (a drum kit with its program).

## Sounds from other soundfonts

The person may put more soundfonts in `soundfonts/`, also in folders of their own (`soundfonts/piano/Grand.sf2`). The default one is the first file, by name, directly in `soundfonts/`; a track plays from it unless it names another. `get_sounds()` lists every soundfont (`soundfonts`: its path, its own name, how many sounds and drum kits) and `get_sounds(soundfont="piano/Grand.sf2")` the sounds of one.

Give the soundfont with the instrument: `create_track(track="Keys", instrument="Grand Piano", soundfont="piano/Grand.sf2")`, or in `set_track`, or in an instrument change (`{"bar": 17, "instrument": "Strings", "soundfont": "orchestra/Strings.sf2"}`). The instrument is that soundfont's sound of that name, or its sound at that General MIDI number or name (`"Acoustic Grand Piano"` or `0`), or its drum kit for `"drums"`. The song keeps it as `sound.<soundfont>.<name>` with the soundfont's path. Each track may use a different soundfont.

## An instrument by its numbers

To send exact numbers, for a synthesizer or device that has other sounds at them, give the instrument as an object: `program`, `bank` (bank select MSB, CC0), `bank_lsb` (bank select LSB, CC32) and `drums` (true for a drum kit), each but `program` optional.

```json set_track
{"track": "Keys", "instrument": {"program": 0, "bank": 121, "bank_lsb": 1}}
```

- General MIDI 2 devices choose variations with bank 121 and the bank LSB; Yamaha XG devices with bank 0 and the bank LSB. A drum kit takes `program` and `bank_lsb`, not `bank`.
- Numbers at which the soundfont has a sound, with no bank LSB, are that sound: `{"program": 0, "bank": 8}` is the same as its name. Other numbers are kept as `sound.program_0_bank_121_bank_lsb_1`.
- The soundfonts know sounds by program and bank only. The studio plays such an instrument with the soundfont's sound at its program and bank (or the General MIDI one at its program), the way a synthesizer does with numbers it does not have; the MIDI file carries the numbers as given.
- The track's result shows `bank` and `bank_lsb` when they are not 0. Instrument changes take the same object.

## In the MIDI file

Every instrument is a bank select (CC0, CC32; both 0 for a General MIDI sound) and a program change, and its name is written as the track's instrument name, with the soundfont's path when it is not the default one. A drum kit is the program change on the drum channel. Another player or DAW picks the same sound only if its soundfont has it at that program and bank; otherwise it plays the General MIDI sound at that program. To hand over the sounds too, the studio downloads the song as an RMIDI file (`.rmi`): the MIDI with the sounds it uses inside.

## Changing instrument during the song

A track may switch instrument at positions in the song: `set_track(track, instrument_changes=[...])`, the whole list each time, in time order.

```json set_track instrument_changes
[{"bar": 17, "instrument": "String Ensemble 1"}, {"bar": 25, "beat": 3, "instrument": "Mellow Grand Piano"}]
```

- `bar` counts over the whole song, as in `tempo_map`; `beat` and `tick` are optional. The track's own `instrument` plays from the start, so a change cannot be at bar 1, beat 1.
- An instrument is anything `instrument` takes: a General MIDI number or name, or a soundfont sound's name, with `soundfont` for another soundfont. A drum track changes only to drum kits.
- An empty list removes the changes on the song's bars; one kept past a shortened song stays. `unset=["instrument_changes"]` takes the list away whole. `get_state` with `detail="track"` shows them.
- In the MIDI file each change is a program change (with its bank select for a variation) at that position, on the track's channel.
- Changes stay on their bars when sections are added, removed or resized; one past the end of a shortened song is kept but not played (see `song_info`). Move them with `set_track`.
