# Song info

`set_song_info` changes the song's title, starting values and MIDI metadata such as copyright, markers and cue points. Give only what should change.

A list is always the whole list, and it replaces what is on the song's bars; an empty list removes them. What is kept but not played stays (see below).

```json set_song_info
{"title": "Late Train", "bpm": 90, "key": "D", "time_sig": "4/4"}
```

| Field | Meaning |
|---|---|
| `title` | The song's name. |
| `key` | Fallback for sections without a key. Use `C`, `G`, `F#`, `Bb`, ... or minor `Am`, `F#m`, `Bbm`, ... |
| `bpm` | Fallback for sections without a tempo, in quarter notes per minute. |
| `time_sig` | Default for new sections. Use `4/4`, `3/4`, `6/8`, `12/8`, `5/4`, ... (a numerator of 1–255 over 1, 2, 4, 8, 16, 32, 64 or 128). |
| `copyright` | The copyright notice, as text. |
| `sequence_number` | A number 0-65535 that identifies this song among others. |
| `smpte_offset` | Where the song starts on an SMPTE clock (for video): `frame_rate` (24, 25, 29.97 or 30) and `hours`, `minutes`, `seconds`, `frames`, `fractional_frames` (hundredths of a frame), each 0 when left out. |
| `markers` | The whole list of markers: `bar` (over the whole song), `beat` and `tick` (optional) and `text`, in time order. Each section's name is already a marker; these are added. An empty list removes them. |
| `cue_points` | The whole list of cue points (where something happens: a sound effect, a scene), the same shape as `markers`. |
| `texts` | The whole list of text events on the song, the same shape as `markers`. |
| `system_exclusive` | The whole list of system exclusive messages, each at a position, with a `message` by name or its `data` (below). An empty list removes them. |
| `sequencer_specific` | The whole list of sequencer-specific meta events: a position and `data`, the bytes after the length (a manufacturer ID first, one byte or three starting with 0; each 0–255), for a program that reads them. An empty list removes them. |
| `unset` | Names of `copyright`, `sequence_number` or `smpte_offset` to take away, or of a list above to take away whole, what is kept but not played included. |

The heading shows the effective opening `bpm`, `key` and `time_sig`. The reply and song detail give `starting_values` with the stored values. The stored signature is the default for new sections. Tempo and key are fallbacks for sections without their own values. Edit section grids and occurrence changes with `set_structure` (see `structure` and `tempo`).

An instrument track can carry its own `program_name`, `device_name`, `texts`, `system_exclusive` and `sequencer_specific` (see `set_track` in `tools`).

## System exclusive

A system exclusive message talks to the synthesizer itself rather than to one channel. Send a reset message by name, or give a message's bytes:

```json set_song_info system_exclusive
[{"bar": 1, "message": "gs_reset"}, {"bar": 9, "data": [65, 16, 66, 18, 64, 3, 0, 1, 17, 43]}]
```

| `message` | What it does |
|---|---|
| `gs_reset` | Roland GS reset: the synthesizer starts from GS's defaults, with GS's sounds and effects. Without one, `get_state` with `detail="performed"` shows the system the studio's synthesizer plays in (`system`; see `performed`). |
| `gm_on` | General MIDI 1 System On: the synthesizer starts from General MIDI's defaults and plays only what General MIDI has (below). |

- A system reset can clear earlier settings. To initialize the song, put the reset first in the song list at bar 1, beat 1, tick 0. Bandroom sends the starting instruments, tuning, `gs` settings and effects at the beginning. A later reset does not automatically resend them. Check the values after the reset with `detail="performed"`.
- Others go as `data`: General MIDI 2 System On, GM System Off, Yamaha XG System On. What a synthesizer then makes of Bandroom's GS messages and bank selects is up to it; this guide describes only the two above. The performed read's `system` shows what the studio's synthesizer resets to. Bytes that are one of the two are kept by its name.
- A GS device wants 50 ms after GS Reset or GM System On before the next message (General MIDI 2 gives a device 100 ms after GM2 System On), but the file sends the song's settings right after it, at the same moment. On such a device they may be lost, and the song can sound worse than with none; the studio is not affected. Leave it out unless the file is for a synthesizer that needs one. The studio shows beside the revision which systems the song resets to.
- After `gm_on` a GS synthesizer ignores bank selects and NRPNs. Instrument variations, sounds from other soundfonts, a second drum track, the song's effects, the tracks' `gs` settings and clips' `parameters` may not be heard as written. The performed read shows the effects, the receiving parts and each part's `sound` and held values.
- `data` is the bytes between F0 and F7, the manufacturer ID first (one byte, or three starting with 0), each 0–127; the file gets them as given, so a Roland message needs its own checksum.
- Bandroom assigns MIDI channels to instrument tracks when writing the file. Assignments can change as instruments come and go, so a message addressing a part (`40 1x ...`) cannot reliably target a track. For a track's own part use `gs` (see `channel`).
- An instrument track takes the same entries as the song. Within each instrument track, system exclusive messages at a position go out in list order before its channel messages. At the opening, the conductor track puts the song’s messages before its effects. Each instrument track puts its own messages before its instrument, mix and `gs` settings. Check the combined result if different tracks send messages at the same tick.
- The song's effects and a track's `gs` settings are already GS messages (see `mix` and `channel`); write `data` for anything else.

## How positions follow the time signature

- A bar has as many beats as its time signature says, and a beat is the time signature's lower number: in `6/8` a bar has six eighth-note beats of 240 ticks.
- Positions in a clip (`bar:beat:tick`) count bars from the start of the section, each bar in its own time signature. In a section whose second bar is `3/4`, `2:3:0` is that bar's last beat and `2:4:0` is refused.
- Chord beats (`Dm7:2 G7:1`) add up to the beats of their own bar. Occurrence marks use their own grid (see `tempo`).
- Song and track lists keep their song-bar addresses through ordinary structure edits. Section grids and occurrence settings follow the section or occurrence.

## What is kept but not played

A trim or omission keeps material outside the performed bars. It can return when the position becomes available. See `structure` for the rules after rebar. A section left out of the order keeps its grid, clips, chords and tags. Notes that start in the song and ring past its end stop there in playback, with their written lengths intact.

A whole write of a song or track position list replaces its entries that play and keeps those that do not, where they are, even one a rebar left silent at an address the song has (see `structure`). You can send those entries back as read. `unset` clears a whole list. Charts keep bars beyond the section's visible end, and clip replacement keeps notes and curve points at positions that no longer play. A clip unsets only its automation fields, so edit kept notes once their section plays their place again. An occurrence's `tempo_map` or `key_changes` written whole keeps only marks with no place in the bars the named occurrence plays: a mark another row's setting overrides is replaced where it has such a place and kept where it has none (see `tempo`). A signature change within the bars of a section out of the order is replaced like the rest.

`get_state` counts items kept but not played in `not_played_count`. Song and instrument track detail list `not_played` when applicable. Clip detail gives it alongside the whole written clip. Every write, a tag or memo write included, answers what it leaves kept: a structure edit all of it, any other write what it newly keeps and what is kept in the lists or clips it wrote. Check `returned` for items reported as playable again. Longer lists may be summarized by `count`, the song's own `song` count, `by_track` (a count per track name) and `read_more`. When two lines' labels read alike but belong to different tracks or to the song, each label ends with whose it is, before the colon: `Keys@Bridge@A (track Keys): notes[0]`, or `(song)`. Tags whose music is absent show as `missing`.

A signature edit that would remove a beat or tick used by authored material returns `TIME_SIG_RESOLUTION_REQUIRED`. Read `structure` for the available resolutions.
