"""The synthesizer's own settings: what a song and its tracks set on the engine that no MIDI message carries.

The song's ``synthesizer`` settings are the whole engine's and a track's are its channel's. They hold from before the
first message, until an entry of a ``system_exclusive`` list changes them at its place (``smf.SynthesizerChange``): no
reset message changes them. The studio, the recordings and every held reading set them on the engine they make
(``setSynthesizer`` in the studio's ``engine/dispatcher.js`` has the engine's names for these); a MIDI or RMIDI file has
no place for them, which its export says.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from bandroom.jsonutil import is_number, whole_range
from bandroom.midi.numbers import CENTER_7_BIT, DATA_BYTE_MAX

# How samples are read between their points.
INTERPOLATIONS = ("linear", "nearest", "hermite", "sinc32", "sinc128")


@dataclass(frozen=True)
class Setting:
    """A setting: its kind ("number", "whole", "choice" or "switch"), the lowest and highest value of a number (None:
    open), what it is when nothing sets it (None for a track's that follows the song's) and what it does."""

    kind: str
    default: Any
    meaning: str
    low: float | None = None
    high: float | None = None
    choices: tuple[str, ...] = ()

    def accepts(self, value: Any) -> bool:
        if self.kind == "switch":
            return isinstance(value, bool)
        if self.kind == "choice":
            return isinstance(value, str) and value in self.choices
        return is_number(value, self.low, self.high, integral=self.kind == "whole") and math.isfinite(value)

    def takes(self) -> str:
        """What it takes, for messages."""
        if self.kind == "switch":
            return "true or false"
        if self.kind == "choice":
            return "one of " + ", ".join(self.choices)
        if self.kind == "whole":
            return whole_range(int(self.low or 0), int(self.high or 0))
        if self.low is None:
            return "a number"
        return f"a number from {self.low:g}" + ("" if self.high is None else f" to {self.high:g}")


def _gain(meaning: str) -> Setting:
    return Setting("number", 1, f"{meaning}: 1 leaves it, 0.5 is 6 dB softer, 2 is 6 dB louder, 0 is none", low=0)


_KEYS = {"low": -DATA_BYTE_MAX, "high": DATA_BYTE_MAX}
_NOT_INSERTED = "without what the GS insertion effect sends there"
# The engine's channel vibrato (its channel/data_entry.ts and channel/render_voice.ts)
_CUSTOM_VIBRATO = (
    "the vibrato NRPNs, 1:8 rate, 1:9 depth and 1:10 delay, play the synthesizer's own vibrato instead of adding to the instrument's: "
    "the first one starts it at 8 Hz, 50 cents and 0.6 s, and each sets its own (rate value / 8 Hz, depth value / 2 cents, delay value / 192 s). "
    f"Depth 0 stops it; {CENTER_7_BIT} leaves it as it was; the modulation wheel above 0 silences it. "
    "On a track with a <source>_to_<destination> setting they add to the instrument's as ever"
)

PART_SYNTHESIZER: dict[str, Setting] = {
    "gain": _gain("the track's level, times the song's"),
    "pan": Setting("number", 0, "moves the track's sound from where its pan puts it: -1 left, 1 right", low=-1, high=1),
    "key_shift": Setting("whole", 0, "moves the keys the track plays by semitones, beside coarse_tuning", **_KEYS),
    "fine_tuning": Setting("number", 0, "tunes the track by cents, beside its own fine_tuning"),
    "interpolation": Setting("choice", None, "how samples are read between their points, for the track", choices=INTERPOLATIONS),
    "retrigger": Setting("switch", None, "a key struck again ends its earlier note, for the track"),
}
SONG_SYNTHESIZER: dict[str, Setting] = {
    "gain": _gain("the level of all instrument tracks together; it moves neither the sung lines nor what they send to the effects"),
    "pan": Setting("number", 0, "moves the sound of all instrument tracks: -1 left, 1 right", low=-1, high=1),
    "key_shift": Setting("whole", 0, "moves the keys every track but drums plays by semitones", **_KEYS),
    "fine_tuning": Setting("number", 0, "tunes every track but drums by cents"),
    "interpolation": Setting("choice", "hermite", "how samples are read between their points: nearest is roughest, sinc128 cleanest and slowest", choices=INTERPOLATIONS),
    "retrigger": Setting("switch", False, "a key struck again ends its earlier note"),
    "pitch_based_key_shift": Setting("switch", False, "coarse_tuning, a track's and the master's, bends each key's own sample instead of playing another key's; key_shift still plays another key's"),
    "custom_vibrato": Setting("switch", False, _CUSTOM_VIBRATO),
    "effects": Setting("switch", True, "the effects play at all"),
    "reverb_gain": _gain(f"how much of the tracks, vocal ones too, goes into the reverb, {_NOT_INSERTED}"),
    "chorus_gain": _gain(f"how much of the tracks, vocal ones too, goes into the chorus, {_NOT_INSERTED}"),
    "delay_gain": _gain(f"how much of the tracks, vocal ones too, goes into the GS delay, {_NOT_INSERTED}"),
    "variation_gain": _gain("how much of the tracks, vocal ones too, goes into the XG variation effect connected as a system one"),
}


def synthesizer_settings(song: Mapping[str, Any] | None, parts: Mapping[int, Mapping[str, Any] | None]) -> dict[str, dict[str, Any]]:
    """The settings as the engine is given them: the song's, and each part's that has any, by its number among all of the
    synthesizer's (from 0)."""
    return {"song": dict(song or {}), "parts": {str(part): dict(settings) for part, settings in sorted(parts.items()) if settings}}
