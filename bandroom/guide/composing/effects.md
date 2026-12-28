# Effects by system, insertion effects and changes during the song

`mix` covers the reverb, chorus, delay and equalizer most songs need. This page covers the rest: the effect a track plays through, Yamaha XG's effects, and effects that change at a place in the song.

## Which effects play

The synthesizer plays in one system at a time, which the song's reset message chooses (see `song_info`), and runs that system's effects only.

| System | Effects it runs | How a track reaches them |
|---|---|---|
| GS (also without any reset), General MIDI 1 and 2 | `reverb`, `chorus`, `delay`, `eq`, `gs_insertion` | Its `reverb`, `chorus` and `delay` sends; `gs.eq`; `gs.efx` for the insertion effect. |
| XG (`xg_on`) | `xg_reverb`, `xg_chorus`, `xg_variation`, `xg_insertion1`, `xg_insertion2`, `xg_insertion3`, `xg_insertion4` | Its `reverb` and `chorus` sends; its `delay` send into `xg_variation` while that is connected as `system`; an insertion effect names its one track. |

- Settings for the other system are taken, kept and sent, and are not heard. `get_state` with `detail="song"` shows what you set. `detail="performed"` shows `system`, `effects run` (`gs`, `xg`, or `off` when `synthesizer.effects` is false; see `song_info`) and what each effect holds: the values it plays by, and beside them a value it was sent and did not take (see `performed`).
- After `gm_on` the synthesizer runs the GS effects as they start and takes none of the settings `set_effects` and `effects` entries give them. It still takes General MIDI 2's own messages for the reverb's type and time and the chorus, sent as `data` (see `song_info`).
- In XG a track with `gs.efx` on goes into an insertion effect that does not run, so it is silent. The equalizer does not run there either.
- Vocal tracks go through none of these.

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
| `connection` | `xg_variation` | `insertion` (the start): it plays on the one track it names, and its `return`, `pan` and sends do nothing. `system`: it is a third shared effect, fed by the tracks' `delay` sends. |
| `track` | `xg_variation`, `xg_insertion1` to `xg_insertion4` | The name of the instrument track it plays on; `null` for none, from a bar on too (below). The other tracks do not go through it. |

- There is one GS insertion effect: every track with `gs.efx` on is mixed into it together. Two guitars through one overdrive distort each other. XG's insertion effects take one track each.
- An XG effect keeps its track when the track is renamed. When that track is deleted, the effect plays on none and reads as `{"gone_track": id}`; it never moves to another track that takes the name. Name a track to use it again.
- Naming a track here changes nothing on the track, so its owner and lock do not matter. Several effects may name one track: it then goes through `xg_insertion1` to `xg_insertion4` in that order, and `xg_variation` last. The track's own `reverb` and `chorus` sends take the sound after them.
- Another `type` drops the `parameters` of the type before it, because they are that type's; the answer lists them as `parameters_gone`. The other settings stay.
- Give only what should change. `null` returns a setting to the type's own value, and `unset` with an effect's name takes the whole effect away.
- `drive`, `feedback` and `level` can raise the level a lot. `listen` to the bars where the effect enters.

## Effects that change during the song

`set_effects` holds from the start of the song. To change an effect from a bar on, place it in the song's `system_exclusive` list (a whole list; see `song_info`):

```json set_song_info system_exclusive
[{"bar": 9, "effects": {"reverb": {"type": "plate", "level": 90}}}, {"bar": 17, "effects": {"gs_insertion": {"of_type": "overdrive", "parameters": {"drive": 110}}}}]
```

- An entry sends what it gives, there, and nothing else: it does not know what came before it, so give values, not `null`. Only `track` takes `null` there: `{"bar": 17, "effects": {"xg_insertion1": {"track": null}}}` takes the effect off its track from that bar. That track's own sends, and those of a drum track's single keys, work again from there, which the type `thru` does not give back.
- `type` chooses a type at that place, and its parameters start from that type's values. To move a parameter of the type already playing without choosing it again, name that type as `of_type` beside `parameters`. Choosing the type already playing starts it over from those values; an XG effect leaves it as it is while none of its parameters has changed.
- The next entry or a reset message changes it again. Nothing returns by itself at the end of a section: place the old values where they should come back.
- For a parameter that should glide, use `control1_source` with a controller curve in a clip (see `automation`).

## What other synthesizers do

These settings are in the MIDI file as Roland GS and Yamaha XG messages. A synthesizer that knows neither passes over them and plays its own effects. The reverb type `spessa1` (see `mix`) is the studio synthesizer's alone and is in no file. How much the tracks send into each effect as a whole (`reverb_gain` and the others) is the studio synthesizer's alone too: see `song_info`.
