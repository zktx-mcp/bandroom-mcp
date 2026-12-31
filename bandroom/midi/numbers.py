"""The numbers MIDI gives its messages: controllers, registered and non-registered parameters, the channel mode
messages, the drum channel and the meta events Bandroom writes by number. The one place each number is written."""

from __future__ import annotations

# A data byte: every value a channel message carries after its status byte (a note, a velocity, a controller and its
# value, a program, a bank number, a parameter's data entry) and every byte of a system exclusive message between F0
# and F7, 7 bits: 0 to 127. Where Bandroom writes this range it reads it from here; a range that has the same bounds
# for another reason (a soundfont's drum bank, a time signature's largest beat note) is its own.
DATA_BYTE_VALUES = 128  # how many values a data byte has
DATA_BYTES = range(DATA_BYTE_VALUES)  # every data byte value, in order: DATA_BYTE_MIN to DATA_BYTE_MAX
DATA_BYTE_MIN, DATA_BYTE_MAX = DATA_BYTES[0], DATA_BYTES[-1]  # the range's two ends, for checks of a value within it
CENTER_7_BIT = DATA_BYTE_VALUES // 2  # a 7-bit value's middle: pan in the centre, coarse tuning in tune, a sound controller changing nothing
# A whole byte, 8 bits: what a meta event carries in each byte of its data (a sequencer-specific event's bytes, a time
# signature's numerator), 0 to 255. Not a data byte: a channel message and a system exclusive carry 7 bits.
BYTE_MAX = 255
# A 7-bit value counted from its middle (sent plus CENTER_7_BIT): -64 to 63.
SIGNED_7_BIT = (-CENTER_7_BIT, DATA_BYTE_MAX - CENTER_7_BIT)
# What a note-off carries when no release velocity is given: the middle, as the MIDI specification asks of a device
# that does not sense one; a note-on with velocity 0 is read as this.
NEUTRAL_RELEASE_VELOCITY = CENTER_7_BIT

# Controllers.
BANK_SELECT, BANK_SELECT_LSB = 0, 32
DATA_ENTRY, DATA_ENTRY_LSB = 6, 38
DATA_INCREMENT, DATA_DECREMENT = 96, 97
MODULATION, BREATH, PORTAMENTO_TIME = 1, 2, 5
VOLUME, BALANCE, PAN, EXPRESSION = 7, 8, 10, 11
SUSTAIN, PORTAMENTO, SOSTENUTO, SOFT, LEGATO = 64, 65, 66, 67, 68
SOUND_CONTROLLERS = range(71, 79)  # the sound controllers, resonance to vibrato delay
# Portamento Control: the key the next Note-On glides from. One message affects only the next Note-On (MIDI 1.0
# Detailed Specification, Portamento Control), so it holds no value a lane carries.
PORTAMENTO_CONTROL = 84
REVERB, CHORUS, DELAY = 91, 93, 94  # the effect sends (CC94 is the GS delay send)
# A parameter is selected by a pair of controllers, the MSB's first: registered (RPN) or not (NRPN).
RPN = (101, 100)
NRPN = (99, 98)
# The NRPNs that select a SoundFont generator directly: MSB 120 with an LSB below 100 naming the generator (SoundFont
# 2.04, section 9.6). Their data entry takes its LSB first and is applied at the MSB, so the LSB goes before CC6 and is
# sent, as 0, for a whole value too. Other LSBs set up a selection in several messages and are not one of these.
SF2_GENERATOR_MSB = 120
SF2_DIRECT_GENERATORS = range(100)
NULL_PARAMETER = (DATA_BYTE_MAX, DATA_BYTE_MAX)  # the parameter number that selects none
# Registered parameters a track sets at its start.
RPN_BEND_RANGE, RPN_FINE_TUNING, RPN_COARSE_TUNING, RPN_MODULATION_DEPTH_RANGE = 0, 1, 2, 5
# Channel mode messages by name: their controller number (the controllers 120-127).
MODE_CONTROLLERS = {
    "all_sound_off": 120, "reset_all_controllers": 121, "local_control": 122, "all_notes_off": 123,
    "omni_off": 124, "omni_on": 125, "mono_on": 126, "poly_on": 127,
}  # fmt: skip
MODE_RANGE = range(120, DATA_BYTE_VALUES)
# The controllers that select a bank, enter data and select a parameter: the instrument, the track's tuning and bend
# range and a clip's parameters send them, never a controller curve.
SELECTING = frozenset({BANK_SELECT, BANK_SELECT_LSB, DATA_ENTRY, DATA_ENTRY_LSB, DATA_INCREMENT, DATA_DECREMENT, *RPN, *NRPN})

CHANNELS = 16
DRUM_CHANNEL = 9  # General MIDI's percussion channel, channel 10
PORTS = BYTE_MAX + 1  # how many ports a file's port event (FF 21) can name in its one byte; Bandroom counts them from 1

TEMPO_META = 0x51
KEY_SIGNATURE_META = 0x59
TIME_SIGNATURE_META = 0x58  # SMF time signature, including redundant declarations kept as raw metadata

# The meta events that carry text, by their type byte (SMF 1.0 and RP-019's Program Name and Device Name). Bandroom
# writes their text as UTF-8 bytes once, where the event is made (``smf.text_meta``).
TEXT_META = {
    "text": 0x01, "copyright": 0x02, "track_name": 0x03, "instrument_name": 0x04, "lyrics": 0x05, "marker": 0x06,
    "cue_marker": 0x07, "program_name": 0x08, "device_name": 0x09,
}  # fmt: skip

# A 14-bit value: a data entry MSB and LSB, or a parameter number's two selecting bytes.
MAX_14_BIT = DATA_BYTE_VALUES * DATA_BYTE_VALUES - 1
CENTER_14_BIT = DATA_BYTE_VALUES * DATA_BYTE_VALUES // 2  # a 14-bit value's middle: the bend wheel at rest, fine tuning in tune

CENTS_PER_SEMITONE = 100  # fine tuning and a bend range's LSB count in cents of a semitone


def whole_cents(semitones: float) -> int:
    """Semitones as the whole cents they are sent in (rounded)."""
    return round(semitones * CENTS_PER_SEMITONE)


def rounded_within(value: float, low: int, high: int) -> int:
    """``value`` rounded and held within ``low``-``high``: the one rounding of a value into the numbers a message
    carries, unsigned (a 14-bit value, 0 to MAX_14_BIT) or signed (a bend, around the 14-bit middle)."""
    return max(low, min(high, round(value)))


def clamp_14_bit(value: float) -> int:
    """``value`` rounded and held within 14 bits."""
    return rounded_within(value, 0, MAX_14_BIT)


def split_14_bit(value: int) -> tuple[int, int]:
    """A 14-bit value as its MSB and LSB."""
    return divmod(value, DATA_BYTE_VALUES)


def data_entry(value: float) -> tuple[int, int]:
    """A 14-bit value, rounded and held within 14 bits (``clamp_14_bit``), as the data entry MSB and LSB that carry it."""
    return split_14_bit(clamp_14_bit(value))


def data_entry_in_128ths(value: float) -> tuple[int, int]:
    """A value in whole units and 128ths of one (``64.5`` is MSB 64, LSB 64) as the data entry MSB and LSB that carry
    it: the units in the MSB, the 128ths in the LSB (``data_entry``)."""
    return data_entry(value * DATA_BYTE_VALUES)


# The largest value ``data_entry_in_128ths`` carries: 127 units and 127/128 (MSB 127, LSB 127).
MAX_IN_128THS = MAX_14_BIT / DATA_BYTE_VALUES


def join_14_bit(msb: int, lsb: int) -> int:
    """An MSB and LSB as one 14-bit value."""
    return msb * DATA_BYTE_VALUES + lsb
