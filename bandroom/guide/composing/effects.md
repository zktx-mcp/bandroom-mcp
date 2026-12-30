# Effects by system, insertion effects and changes during the song

`mix` covers the GS reverb, chorus, delay and equalizer. This page covers the rest: the effect a track plays through, Yamaha XG's effects, and effects that change at a place in the song.

## Which effects play

The synthesizer plays in one system at a time, which the song's reset message chooses (see `song_info`), and runs that system's effects only.

| System | Effects it runs | How a track reaches them |
|---|---|---|
| GS (also without any reset), General MIDI 1 and 2 | `reverb`, `chorus`, `delay`, `eq`, `gs_insertion` | Its `reverb`, `chorus` and `delay` sends; `gs.eq`; `gs.efx` for the insertion effect. |
| XG (`xg_on`) | `xg_reverb`, `xg_chorus`, `xg_variation`, `xg_insertion1`, `xg_insertion2`, `xg_insertion3`, `xg_insertion4` | Its `reverb` and `chorus` sends; its `delay` send into `xg_variation` while that is connected as `system`, except from a track an insertion effect names; an insertion effect names its one track. |

- Settings for the other system are taken, kept and sent, and are not heard. `get_state` with `detail="song"` shows what you set. `detail="performed"` shows `system`, `effects run` (`gs`, `xg`, or `off` when `synthesizer.effects` is false; see `song_info`) and what each effect holds: the values it plays by, and beside them a value it was sent and did not take (see `performed`).
- After `gm_on` the synthesizer runs the GS effects as they start and takes none of the settings `set_effects` and `effects` entries give them. It still takes General MIDI 2's own messages for the reverb's type and time and the chorus, sent as `data` (see `song_info`).
- While the XG effects run, a track with `gs.efx` on has no dry sound: it goes into the GS insertion effect, which does not run there. It is silent unless an XG insertion effect names it (`xg_insertion1` to `xg_insertion4`, or `xg_variation` connected as `insertion`). Then its `reverb` and `chorus` sends, taken after that effect, can still be heard. The equalizer does not run in XG either.
- A vocal track reaches these effects by its three sends only, as in the table. It plays through no equalizer and no insertion effect, so an effect cannot name it as its `track`.
- An insertion effect changes what an instrument track's own sends do. In GS, a track with `gs.efx` on is sent on by the insertion's `to_reverb`, `to_chorus` and `to_delay` instead, which the song's send gains (`reverb_gain` and the others) do not scale. In XG, a track an insertion effect names keeps its `reverb` and `chorus` sends, taken after the effect. There the send number and the song's gain alone decide how much goes out (127 sends all of it at a gain of 1), and what the soundfont, an NRPN or a drum's own send sets does not count, so it can be more or less than the track sends without the effect. But its `delay` send reaches nothing, also while `xg_variation` is connected as `system`. The `delay` sends of the other tracks, vocal ones included, still reach it.
- `detail="performed"` says for each send which effect it reaches at a place (`delay send reaches: xg_variation`), or `nothing`: the effects are off, the song's gain for that send is 0 (`reverb_gain` and the others; see `song_info`), or, for the delay send in XG, `xg_variation` is not connected as `system`. It speaks of the song. It does not say whether a track sends anything, what an insertion effect changes for its track (above), or how loud the effect comes back.

## Effects with types of their own

`gs_insertion` and the XG effects take a `type` by name and that type's own settings as `parameters`. Look them up instead of guessing:

- `get_guide(block="gs_insertion")` lists the block's types and what its other settings take.
- `get_guide(block="gs_insertion", type="overdrive")` lists that type's parameters, each with the values it takes, its default, what it does and, as `scale`, what its numbers stand for: Hz, ms, dB, or the number from which more does nothing. The same name can have another scale in another type.

```json set_effects
{"gs_insertion": {"type": "overdrive", "parameters": {"drive": 90, "amp_type": "two_stack"}, "to_reverb": 50, "control1_source": 1, "control1_depth": 30}}
```

A track plays through it with `gs`:

```json set_track gs
{"efx": true}
```

```json set_effects
{"xg_reverb": {"type": "hall1"}, "xg_variation": {"type": "delay_lcr", "connection": "system"}, "xg_insertion1": {"type": "auto_wah", "track": "Keys"}}
```

| Setting | Where | Meaning |
|---|---|---|
| `type` | all | The effect. `thru` passes the sound on unchanged. |
| `parameters` | all | The type's own settings, by name. |
| `to_reverb`, `to_chorus`, `to_delay` | `gs_insertion` | 0–127: how much of the effect's output goes on into the song's reverb, chorus and delay. Choosing a type sets them to 40, 0 and 0. A track with `gs.efx` on is sent by these, not by its own sends. |
| `eq` | `gs_insertion` | `true` or `false`: whether the output goes through the song's equalizer. |
| `control1_source`, `control2_source` | `gs_insertion` | What moves one parameter while the song plays: a controller number 1–95, `channel_pressure`, `bend` or `off`. The lookup's `controls` says which parameter each one moves in this type. |
| `control1_depth`, `control2_depth` | `gs_insertion` | −64 to 63: how far, and which way. |
| `return`, `pan` | `xg_reverb`, `xg_chorus`, `xg_variation` | 0–127: how loud the effect comes back, and where (64 center). |
| `to_reverb`, `to_chorus` | `xg_chorus` (reverb only), `xg_variation` | 0–127: how much of it goes on into those. |
| `connection` | `xg_variation` | `insertion` (the start): it plays on the one track it names, and its `return`, `pan` and sends do nothing. `system`: it is a third shared effect, fed by the tracks' `delay` sends, instrument and vocal, except of a track an insertion effect names. |
| `track` | `xg_variation`, `xg_insertion1` to `xg_insertion4` | The name of the instrument track it plays on; `null` for none, from a bar on too (below). The other tracks do not go through it. |

- There is one GS insertion effect: every track with `gs.efx` on is mixed into it together. Two guitars through one overdrive distort each other. XG's insertion effects take one track each.
- An XG effect keeps its track when the track is renamed. When that track is deleted, the effect plays on none and reads as `{"gone_track": id}`; it never moves to another track that takes the name. Name a track to use it again.
- Naming a track here changes the song's effect routing without editing the track itself. The tool does not require ownership of that track. Check that the creator intended this effect on the track, especially if it is locked. Several effects may name one track: it then goes through `xg_insertion1` to `xg_insertion4` in that order, and `xg_variation` last. The track's own `reverb` and `chorus` sends take the sound after them; its `delay` send reaches nothing.
- Another `type` drops the `parameters` of the type before it, because they are that type's; the answer lists them as `parameters_gone`. The other settings stay.
- Give only what should change. `null` returns a setting to the type's own value, and `unset` with an effect's name takes the whole effect away.
- `drive`, `feedback` and `level` can raise the level a lot. `listen` to the bars where the effect enters.

### Which part an XG effect plays on

Three numbers are easily mixed up:

- **The port and channel** are the track's, both counted from 1, and never change by themselves.
- **The part** is where the studio's synthesizer receives that channel, counted from 0, 16 to a port. The ports the MIDI file sends to come first, the lowest first: port 1 always, each instrument track's own, and any other that a message in the file goes to. After all of those, again the lowest first, come the ports that get only what the file cannot carry, such as a `key_bend` or `synthesizer` settings. With ports 1 and 5 in the file, port 5 channel 1 is part 16. A `key_bend` alone on port 3 leaves it there, and port 3 channel 1 is part 32. A note on port 3 puts port 3 in the file: its channel 1 is then part 16, and that of port 5 is part 32. A note or entry kept but not played goes to no port and moves nothing. Do not work the number out: `channels` in `detail="performed"` gives the part of each channel a track sends to.
- **The effect's part number** is one byte of its message. The studio's synthesizer takes it as the part counted over all ports, whichever port the message goes to. 0 to 126 name a part, and 127 stands for none. (The number in a part setting's message, such as `part_mode`, is instead counted within the port it goes to.)

Bandroom writes the byte for the track you name, and writes it again when the parts move. A message you give as `data` keeps its bytes: take its number from `channels`, and check it again whenever a port is added or leaves, or gets its first message in the file.

**Part 127 is an exception.** A song that sends to eight ports or more has a part 127: channel 16 of the eighth of them, in the order above. In XG the studio's synthesizer runs on it every `xg_insertion1` to `xg_insertion4` that plays on no track, and `xg_variation` too while it is connected as `insertion`, although 127 stands for none. That part then has the sound of those effects, and its sends work as those of a track an insertion effect names. Setting `track` to `null` does not change that. For a track without them in XG, use another channel. The `xg_insertion1 part` and the like in `detail="performed"` say 127 where this happens, and `off` or nothing where the effect plays on no part.

## Effects that change during the song

`set_effects` holds from the start of the song. To change an effect from a bar on, place it in the song's `system_exclusive` list (a whole list; see `song_info`):

```json set_song_info system_exclusive
[{"section": "A", "bar": 5, "effects": {"reverb": {"type": "plate", "level": 90}}}, {"section": "B", "bar": 1, "effects": {"gs_insertion": {"of_type": "overdrive", "parameters": {"drive": 110}}}}]
```

- An entry sends what it gives, there, and nothing else: it does not know what came before it, so give values, not `null`. Only `track` takes `null` there: `{"section": "B", "bar": 1, "effects": {"xg_insertion1": {"track": null}}}` takes the effect off its track from that bar. That track's own sends, and those of a drum track's single keys, work again from there, which the type `thru` does not give back.
- `type` chooses a type at that place, and its parameters start from that type's values. To move a parameter of the type already playing without choosing it again, name that type as `of_type` beside `parameters`. Choosing the type already playing starts it over from those values; an XG effect leaves it as it is while none of its parameters has changed.
- A change to a shared effect applies to what every track sends to it, vocal ones too. A change to an insertion effect applies to the instrument tracks that go through it. Whether you hear it depends on how much is sent and how loud the effect comes back.
- The next entry or a reset message changes it again. Nothing returns by itself at the end of a section: place the old values where they should come back.
- For a parameter that should glide, use `control1_source` with a controller curve in a clip (see `automation`).

## What other synthesizers do

These settings are in the MIDI file as Roland GS and Yamaha XG messages. A synthesizer that knows neither passes over them and plays its own effects. The reverb type `spessa1` (see `mix`) is the studio synthesizer's alone and is in no file. How much the tracks send into each effect as a whole (`reverb_gain` and the others) is the studio synthesizer's alone too: see `song_info`.
