"""The effects whose settings depend on their type: the GS insertion effect and the XG reverb, chorus, variation and
insertion effects.

A type is chosen by name and has its own parameters, by name. This module gives Bandroom's names and says what each
parameter does and what its numbers stand for; what values the synthesizer takes for it, what it starts with and which
bytes set it come from the engine (``engine_effects.py``, written by ``scripts/engine-effects.mjs``), and are joined
here (``TYPES``). Nothing else types either by hand. A value is the number the message carries, or one of a parameter's named choices.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from bandroom.export import engine_effects
from bandroom.jsonutil import is_whole, whole_range

GS_INSERTION = "gs_insertion"
XG_REVERB, XG_CHORUS, XG_VARIATION = "xg_reverb", "xg_chorus", "xg_variation"
XG_INSERTIONS = ("xg_insertion1", "xg_insertion2", "xg_insertion3", "xg_insertion4")
TYPED_BLOCKS = (GS_INSERTION, XG_REVERB, XG_CHORUS, XG_VARIATION, *XG_INSERTIONS)


def _types_of(block: str) -> str:
    """The name ``engine_effects.TYPES`` has a block's types under: the insertion effects share theirs."""
    return "xg_insertion" if block in XG_INSERTIONS else block


# --- names ---------------------------------------------------------------------------------------------------------------

# Each GS insertion type: its two bytes, its name, what its two control sources move (``control1_source``,
# ``control2_source``), then each parameter it uses, by its number (1-20). A number not given does nothing.
_GS_TYPES = """
0000 thru / - - /
0100 equalizer / level - / 1 low_frequency 2 low_gain 3 high_frequency 4 high_gain 5 mid1_frequency 6 mid1_q 7 mid1_gain 8 mid2_frequency 9 mid2_q 10 mid2_gain 20 level
0101 spectrum / pan level / 1 band1_gain 2 band2_gain 3 band3_gain 4 band4_gain 5 band5_gain 6 band6_gain 7 band7_gain 8 band8_gain 9 q 19 pan 20 level
0102 enhancer / sensitivity mix / 1 sensitivity 2 mix 17 low_gain 18 high_gain 20 level
0103 humanizer / vowel level / 1 drive 2 drive_on 3 vowel 4 acceleration 17 low_gain 18 high_gain 19 pan 20 level
0110 overdrive / drive pan / 1 drive 2 amp_type 3 amp_on 17 low_gain 18 high_gain 19 pan 20 level
0111 distortion / drive pan / 1 drive 2 amp_type 3 amp_on 17 low_gain 18 high_gain 19 pan 20 level
0120 phaser / manual rate / 1 manual 2 rate 3 depth 4 resonance 5 mix 17 low_gain 18 high_gain 20 level
0121 auto_wah / manual rate / 1 wah_filter 2 sensitivity 3 manual 4 peak 5 rate 6 depth 7 polarity 17 low_gain 18 high_gain 19 pan 20 level
0122 rotary / speed level / 1 low_slow_rate 2 low_fast_rate 3 low_acceleration 4 low_level 5 high_slow_rate 6 high_fast_rate 7 high_acceleration 8 high_level 9 separation 11 speed 17 low_gain 18 high_gain 20 level
0123 stereo_flanger / rate feedback / 1 filter 2 cutoff 3 pre_delay 4 rate 5 depth 6 feedback 7 phase 16 balance 17 low_gain 18 high_gain 20 level
0124 step_flanger / feedback step_rate / 1 pre_delay 2 rate 3 depth 4 feedback 5 phase 6 step_rate 16 balance 17 low_gain 18 high_gain 20 level
0125 tremolo / rate depth / 1 wave 2 rate 3 depth 17 low_gain 18 high_gain 20 level
0126 auto_pan / rate depth / 1 wave 2 rate 3 depth 17 low_gain 18 high_gain 20 level
0130 compressor / pan level / 1 sustain 2 attack 3 post_gain 17 low_gain 18 high_gain 19 pan 20 level
0131 limiter / pan level / 1 threshold 2 ratio 3 release 4 post_gain 17 low_gain 18 high_gain 19 pan 20 level
0140 hexa_chorus / rate balance / 1 pre_delay 2 rate 3 depth 4 pre_delay_deviation 5 depth_deviation 6 pan_deviation 16 balance 17 low_gain 18 high_gain 20 level
0141 tremolo_chorus / tremolo_rate balance / 1 pre_delay 2 chorus_rate 3 chorus_depth 4 tremolo_phase 5 tremolo_rate 6 tremolo_depth 16 balance 17 low_gain 18 high_gain 20 level
0142 stereo_chorus / rate balance / 1 filter 2 cutoff 3 pre_delay 4 rate 5 depth 7 phase 16 balance 17 low_gain 18 high_gain 20 level
0143 space_d / rate balance / 1 pre_delay 2 rate 3 depth 4 phase 16 balance 17 low_gain 18 high_gain 20 level
0144 chorus_3d / rate balance / 1 pre_delay 2 rate 3 depth 15 output 16 balance 17 low_gain 18 high_gain 20 level
0150 stereo_delay / feedback balance / 1 left_delay 2 right_delay 3 feedback 4 feedback_mode 5 left_phase 6 right_phase 8 high_damp 16 balance 17 low_gain 18 high_gain 20 level
0151 modulation_delay / rate balance / 1 left_delay 2 right_delay 3 feedback 4 feedback_mode 5 rate 6 depth 7 phase 8 high_damp 16 balance 17 low_gain 18 high_gain 20 level
0152 triple_tap_delay / feedback balance / 1 center_delay 2 left_delay 3 right_delay 4 feedback 5 center_level 6 left_level 7 right_level 8 high_damp 16 balance 17 low_gain 18 high_gain 20 level
0153 quadruple_tap_delay / feedback balance / 1 delay1 2 delay2 3 delay3 4 delay4 5 level1 6 level2 7 level3 8 level4 9 feedback 10 high_damp 16 balance 17 low_gain 18 high_gain 20 level
0154 time_control_delay / delay feedback / 1 delay 2 acceleration 3 feedback 4 high_damp 5 delay_pan 16 balance 17 low_gain 18 high_gain 20 level
0155 reverb / time balance / 1 reverb_type 2 pre_delay 3 time 4 high_damp 16 balance 17 low_gain 18 high_gain 20 level
0156 gate_reverb / balance level / 1 gate_type 2 pre_delay 3 gate_time 16 balance 17 low_gain 18 high_gain 20 level
0157 delay_3d / feedback balance / 1 center_delay 2 left_delay 3 right_delay 4 feedback 5 center_level 6 left_level 7 right_level 8 high_damp 15 output 16 balance 17 low_gain 18 high_gain 20 level
0160 pitch_shifter / a_coarse b_coarse / 1 a_coarse 2 a_fine 3 a_pre_delay 4 a_pan 5 b_coarse 6 b_fine 7 b_pre_delay 8 b_pan 9 shift_mode 10 level_balance 16 balance 17 low_gain 18 high_gain 20 level
0161 feedback_pitch_shifter / coarse feedback / 1 coarse 2 fine 3 feedback 4 pre_delay 5 shift_mode 6 shift_pan 16 balance 17 low_gain 18 high_gain 20 level
0170 auto_3d / turn_speed turn / 1 azimuth 2 turn_speed 3 clockwise 4 turn 15 output 20 level
0171 manual_3d / azimuth level / 1 azimuth 15 output 20 level
0172 lo_fi1 / balance pan / 1 pre_filter 2 lo_fi_type 3 post_filter 16 balance 17 low_gain 18 high_gain 19 pan 20 level
0173 lo_fi2 / radio_detune balance / 1 lo_fi_type 2 filter 3 cutoff 4 radio_detune 5 radio_noise_level 6 noise_type 7 noise_low_pass 8 noise_level 9 disc_type 10 disc_low_pass 11 disc_level 12 hum_frequency 13 hum_low_pass 14 hum_level 15 noise_channels 16 balance 17 low_gain 18 high_gain 19 pan 20 level
0200 overdrive_chorus / drive_pan balance / 1 drive 2 drive_pan 3 amp_type 4 amp_on 6 pre_delay 7 rate 8 depth 10 balance 17 low_gain 18 high_gain 20 level
0201 overdrive_flanger / drive_pan balance / 1 drive 2 drive_pan 3 amp_type 4 amp_on 6 pre_delay 7 rate 8 depth 9 feedback 10 balance 17 low_gain 18 high_gain 20 level
0202 overdrive_delay / drive_pan balance / 1 drive 2 drive_pan 3 amp_type 4 amp_on 6 delay 7 feedback 8 high_damp 10 balance 17 low_gain 18 high_gain 20 level
0203 distortion_chorus / drive_pan balance / 1 drive 2 drive_pan 3 amp_type 4 amp_on 6 pre_delay 7 rate 8 depth 10 balance 17 low_gain 18 high_gain 20 level
0204 distortion_flanger / drive_pan balance / 1 drive 2 drive_pan 3 amp_type 4 amp_on 6 pre_delay 7 rate 8 depth 9 feedback 10 balance 17 low_gain 18 high_gain 20 level
0205 distortion_delay / drive_pan balance / 1 drive 2 drive_pan 3 amp_type 4 amp_on 6 delay 7 feedback 8 high_damp 10 balance 17 low_gain 18 high_gain 20 level
0206 enhancer_chorus / sensitivity balance / 1 sensitivity 2 mix 6 pre_delay 7 rate 8 depth 10 balance 17 low_gain 18 high_gain 20 level
0207 enhancer_flanger / sensitivity balance / 1 sensitivity 2 mix 6 pre_delay 7 rate 8 depth 9 feedback 10 balance 17 low_gain 18 high_gain 20 level
0208 enhancer_delay / sensitivity balance / 1 sensitivity 2 mix 6 delay 7 feedback 8 high_damp 10 balance 17 low_gain 18 high_gain 20 level
0209 chorus_delay / chorus_balance delay_balance / 1 chorus_pre_delay 2 chorus_rate 3 chorus_depth 5 chorus_balance 6 delay 7 delay_feedback 8 high_damp 10 delay_balance 17 low_gain 18 high_gain 20 level
020a flanger_delay / flanger_feedback delay_balance / 1 flanger_pre_delay 2 flanger_rate 3 flanger_depth 4 flanger_feedback 5 flanger_balance 6 delay 7 delay_feedback 8 high_damp 10 delay_balance 17 low_gain 18 high_gain 20 level
020b chorus_flanger / chorus_balance flanger_balance / 1 chorus_pre_delay 2 chorus_rate 3 chorus_depth 5 chorus_balance 6 flanger_pre_delay 7 flanger_rate 8 flanger_depth 9 flanger_feedback 10 flanger_balance 17 low_gain 18 high_gain 20 level
0300 rotary_multi / drive speed / 1 drive 2 drive_on 3 low_gain 4 mid_frequency 5 mid_q 6 mid_gain 7 high_gain 8 low_slow_rate 9 low_fast_rate 10 low_acceleration 11 low_level 12 high_slow_rate 13 high_fast_rate 14 high_acceleration 15 high_level 16 separation 17 speed 20 level
0400 guitar_multi1 / drive delay_level / 1 comp_sustain 2 comp_attack 3 comp_level 4 comp_on 5 drive_type 6 drive 7 amp_type 8 amp_on 9 low_gain 10 high_gain 11 drive_on 12 modulation 13 modulation_rate 14 modulation_depth 15 flanger_feedback 16 modulation_level 17 delay 18 delay_feedback 19 delay_level 20 level
0401 guitar_multi2 / drive modulation_level / 1 comp_sustain 2 comp_attack 3 comp_level 4 comp_on 5 drive_type 6 drive 7 amp_type 8 amp_on 9 drive_on 10 low_gain 11 mid_frequency 12 mid_q 13 mid_gain 14 high_gain 15 modulation 16 modulation_rate 17 modulation_depth 18 flanger_feedback 19 modulation_level 20 level
0402 guitar_multi3 / wah_manual drive / 1 wah_filter 2 wah_manual 3 wah_peak 4 wah_on 5 drive_type 6 drive 7 amp_type 8 amp_on 9 low_gain 10 high_gain 11 drive_on 12 modulation 13 modulation_rate 14 modulation_depth 15 flanger_feedback 16 modulation_level 17 delay 18 delay_feedback 19 delay_level 20 level
0403 clean_guitar_multi1 / modulation_level delay_level / 1 comp_sustain 2 comp_attack 3 comp_level 4 comp_on 5 low_gain 6 mid_frequency 7 mid_q 8 mid_gain 9 high_gain 10 modulation 11 modulation_rate 12 modulation_depth 13 flanger_feedback 14 modulation_level 15 delay 16 delay_feedback 17 high_damp 18 delay_level 20 level
0404 clean_guitar_multi2 / wah_manual delay_level / 1 wah_filter 2 wah_manual 3 wah_peak 4 wah_rate 5 wah_depth 6 wah_on 7 low_gain 8 mid_frequency 9 mid_q 10 mid_gain 11 high_gain 12 modulation 13 modulation_rate 14 modulation_depth 15 flanger_feedback 16 modulation_level 17 delay 18 delay_feedback 19 delay_level 20 level
0405 bass_multi / drive modulation_level / 1 comp_sustain 2 comp_attack 3 comp_level 4 comp_on 5 drive_type 6 drive 7 amp_type 8 amp_on 9 drive_on 10 low_gain 11 mid_frequency 12 mid_q 13 mid_gain 14 high_gain 15 modulation 16 modulation_rate 17 modulation_depth 18 flanger_feedback 19 modulation_level 20 level
0406 rhodes_multi / tremolo_rate tremolo_depth / 1 sensitivity 2 mix 3 phaser_manual 4 phaser_rate 5 phaser_depth 6 phaser_resonance 7 phaser_mix 8 modulation 9 modulation_low_pass 10 modulation_pre_delay 11 modulation_rate 12 modulation_depth 13 flanger_feedback 14 modulation_level 15 tremolo_type 16 tremolo_wave 17 tremolo_rate 18 tremolo_depth 19 tremolo_on 20 level
0500 keyboard_multi / ring_frequency ring_balance / 1 ring_frequency 2 ring_balance 3 low_gain 4 mid_frequency 5 mid_q 6 mid_gain 7 high_gain 8 coarse 9 fine 10 shift_mode 11 shift_balance 12 phaser_manual 13 phaser_rate 14 phaser_depth 15 phaser_resonance 16 phaser_mix 17 delay 18 delay_feedback 19 delay_level 20 level
1100 chorus_with_delay / chorus_balance delay_balance / 1 chorus_pre_delay 2 chorus_rate 3 chorus_depth 5 chorus_balance 6 delay 7 delay_feedback 8 high_damp 10 delay_balance 16 chorus_pan 17 chorus_level 18 delay_pan 19 delay_level 20 level
1101 flanger_with_delay / flanger_balance delay_balance / 1 flanger_pre_delay 2 flanger_rate 3 flanger_depth 4 flanger_feedback 5 flanger_balance 6 delay 7 delay_feedback 8 high_damp 10 delay_balance 16 flanger_pan 17 flanger_level 18 delay_pan 19 delay_level 20 level
1102 chorus_with_flanger / chorus_balance flanger_balance / 1 chorus_pre_delay 2 chorus_rate 3 chorus_depth 5 chorus_balance 6 flanger_pre_delay 7 flanger_rate 8 flanger_depth 9 flanger_feedback 10 flanger_balance 16 chorus_pan 17 chorus_level 18 flanger_pan 19 flanger_level 20 level
1103 two_drives / drive1 drive2 / 1 drive1_type 2 drive1 3 amp1_type 4 amp1_on 6 drive2_type 7 drive2 8 amp2_type 9 amp2_on 16 drive1_pan 17 drive1_level 18 drive2_pan 19 drive2_level 20 level
1104 drive_with_rotary / drive speed / 1 drive_type 2 drive 3 amp_type 4 amp_on 6 low_slow_rate 7 low_fast_rate 8 low_acceleration 9 low_level 10 high_slow_rate 11 high_fast_rate 12 high_acceleration 13 high_level 14 separation 15 speed 16 drive_pan 17 drive_level 18 rotary_pan 19 rotary_level 20 level
1105 drive_with_phaser / drive phaser_rate / 1 drive_type 2 drive 3 amp_type 4 amp_on 6 phaser_manual 7 phaser_rate 8 phaser_depth 9 phaser_resonance 10 phaser_mix 16 drive_pan 17 drive_level 18 phaser_pan 19 phaser_level 20 level
1106 drive_with_auto_wah / drive wah_manual / 1 drive_type 2 drive 3 amp_type 4 amp_on 6 wah_filter 7 wah_sensitivity 8 wah_manual 9 wah_peak 10 wah_rate 11 wah_depth 12 wah_polarity 16 drive_pan 17 drive_level 18 wah_pan 19 wah_level 20 level
1107 phaser_with_rotary / phaser_rate speed / 1 phaser_manual 2 phaser_rate 3 phaser_depth 4 phaser_resonance 5 phaser_mix 6 low_slow_rate 7 low_fast_rate 8 low_acceleration 9 low_level 10 high_slow_rate 11 high_fast_rate 12 high_acceleration 13 high_level 14 separation 15 speed 16 phaser_pan 17 phaser_level 18 rotary_pan 19 rotary_level 20 level
1108 phaser_with_auto_wah / phaser_rate wah_manual / 1 phaser_manual 2 phaser_rate 3 phaser_depth 4 phaser_resonance 5 phaser_mix 6 wah_filter 7 wah_sensitivity 8 wah_manual 9 wah_peak 10 wah_rate 11 wah_depth 12 wah_polarity 16 phaser_pan 17 phaser_level 18 wah_pan 19 wah_level 20 level
"""

_XG_REVERB = "1 time 2 diffusion 3 initial_delay 4 high_pass 5 low_pass 10 dry_wet 11 reverb_delay 12 density 13 early_balance 14 high_damp 15 feedback"
_XG_ROOM = _XG_REVERB + " 6 width 7 height 8 room_depth 9 wall_vary"  # the shaped rooms
_XG_EARLY = "1 pattern 2 room_size 3 diffusion 4 initial_delay 5 feedback 6 high_pass 7 low_pass 10 dry_wet 11 liveness 12 density 13 high_damp"
_XG_KARAOKE = "1 delay 2 feedback 3 high_pass 4 low_pass 10 dry_wet"
_XG_EQ = " 6 low_frequency 7 low_gain 8 high_frequency 9 high_gain"
_XG_MID = " 11 mid_frequency 12 mid_gain 13 mid_width"
_XG_DELAY_EQ = " 13 low_frequency 14 low_gain 15 high_frequency 16 high_gain"
_XG_CHORUS = "1 rate 2 depth 3 feedback 4 delay_offset 10 dry_wet 15 input_mode" + _XG_EQ + _XG_MID
_XG_FLANGER = "1 rate 2 depth 3 feedback 4 delay_offset 10 dry_wet 14 phase" + _XG_EQ + _XG_MID
_XG_PHASER = "1 rate 2 depth 3 phase_offset 4 feedback 10 dry_wet 11 stages" + _XG_EQ
_XG_DRIVE = "1 drive 2 low_frequency 3 low_gain 4 low_pass 5 output_level 7 mid_frequency 8 mid_gain 9 mid_width 10 dry_wet 11 edge"

# Each XG type, by its two bytes: its name and each parameter it uses, by its number (1-16).
_XG_TYPES: dict[str, tuple[str, str]] = {
    "0000": ("no_effect", ""), "4000": ("thru", ""),
    "0100": ("hall1", _XG_REVERB), "0101": ("hall2", _XG_REVERB), "0106": ("hall_m", _XG_REVERB), "0107": ("hall_l", _XG_REVERB),
    "0200": ("room1", _XG_REVERB), "0201": ("room2", _XG_REVERB), "0202": ("room3", _XG_REVERB),
    "0205": ("room_s", _XG_REVERB), "0206": ("room_m", _XG_REVERB), "0207": ("room_l", _XG_REVERB),
    "0300": ("stage1", _XG_REVERB), "0301": ("stage2", _XG_REVERB), "0400": ("plate", _XG_REVERB), "0407": ("gm_plate", _XG_REVERB),
    "1000": ("white_room", _XG_ROOM), "1100": ("tunnel", _XG_ROOM), "1200": ("canyon", _XG_ROOM), "1300": ("basement", _XG_ROOM),
    "0900": ("early_reflections1", _XG_EARLY), "0901": ("early_reflections2", _XG_EARLY), "0a00": ("gate_reverb", _XG_EARLY), "0b00": ("reverse_gate", _XG_EARLY),
    "1400": ("karaoke1", _XG_KARAOKE), "1401": ("karaoke2", _XG_KARAOKE), "1402": ("karaoke3", _XG_KARAOKE),
    "0500": ("delay_lcr", "1 left_delay 2 right_delay 3 center_delay 4 feedback_delay 5 feedback 6 center_level 7 high_damp 10 dry_wet" + _XG_DELAY_EQ),
    "0600": ("delay_lr", "1 left_delay 2 right_delay 3 feedback_delay1 4 feedback_delay2 5 feedback 6 high_damp 10 dry_wet" + _XG_DELAY_EQ),
    "0700": ("echo", "1 left_delay 2 left_feedback 3 right_delay 4 right_feedback 5 high_damp 6 left_delay2 7 right_delay2 8 delay2_level 10 dry_wet" + _XG_DELAY_EQ),
    "0800": ("cross_delay", "1 left_to_right_delay 2 right_to_left_delay 3 feedback 4 input_select 5 high_damp 10 dry_wet" + _XG_DELAY_EQ),
    "4100": ("chorus1", _XG_CHORUS), "4101": ("chorus2", _XG_CHORUS), "4102": ("chorus3", _XG_CHORUS), "4108": ("chorus4", _XG_CHORUS),
    "4103": ("gm_chorus1", _XG_CHORUS), "4104": ("gm_chorus2", _XG_CHORUS), "4105": ("gm_chorus3", _XG_CHORUS), "4106": ("gm_chorus4", _XG_CHORUS),
    "4107": ("feedback_chorus", _XG_CHORUS),
    "4200": ("celeste1", _XG_CHORUS), "4201": ("celeste2", _XG_CHORUS), "4202": ("celeste3", _XG_CHORUS), "4208": ("celeste4", _XG_CHORUS),
    "4300": ("flanger1", _XG_FLANGER), "4301": ("flanger2", _XG_FLANGER), "4308": ("flanger3", _XG_FLANGER), "4307": ("gm_flanger", _XG_FLANGER),
    "4400": ("symphonic", "1 rate 2 depth 3 delay_offset 10 dry_wet" + _XG_EQ + _XG_MID),
    "4500": ("rotary_speaker", "1 rate 2 depth 10 dry_wet" + _XG_EQ + _XG_MID),
    "4600": ("tremolo", "1 rate 2 volume_depth 3 pitch_depth 14 phase 15 input_mode" + _XG_EQ + _XG_MID),
    "4700": ("auto_pan", "1 rate 2 left_right_depth 3 front_rear_depth 4 pan_direction" + _XG_EQ + _XG_MID),
    "4800": ("phaser1", _XG_PHASER + " 12 diffusion_mode"), "4808": ("phaser2", _XG_PHASER + " 13 phase"),
    "4900": ("distortion", _XG_DRIVE), "4a00": ("overdrive", _XG_DRIVE),
    "4b00": ("amp_simulator", "1 drive 2 amp_type 3 low_pass 4 output_level 10 dry_wet 11 edge"),
    "4c00": ("equalizer3", "1 low_gain 2 mid_frequency 3 mid_gain 4 mid_width 5 high_gain 6 low_frequency 7 high_frequency 15 input_mode"),
    "4d00": ("equalizer2", "1 low_frequency 2 low_gain 3 high_frequency 4 high_gain"),
    "4e00": ("auto_wah", "1 rate 2 depth 3 cutoff 4 resonance 10 dry_wet 11 drive" + _XG_EQ),
}  # fmt: skip

_ON = (False, True)
_AMPS = ("small", "built_in", "two_stack", "three_stack")
_DRIVES = ("overdrive", "distortion")
_WAHS = ("low_pass", "band_pass")
_Q = (0.5, 1, 2, 4, 9)

# The parameters whose values are named, by the parameter's name, or ``type.name`` for that type alone: each choice in
# the order of its numbers. None are named where the synthesizer only numbers them (the bass multi effect's own amplifiers).
_GS_CHOICES: dict[str, tuple[Any, ...]] = {
    **dict.fromkeys(("drive_on", "amp_on", "amp1_on", "amp2_on", "comp_on", "wah_on", "tremolo_on", "clockwise", "turn"), _ON),
    **dict.fromkeys(("amp_type", "amp1_type", "amp2_type"), _AMPS), "bass_multi.amp_type": (), **dict.fromkeys(("drive_type", "drive1_type", "drive2_type"), _DRIVES),
    **dict.fromkeys(("mid_q", "mid1_q", "mid2_q", "q"), _Q), "wah_filter": _WAHS, "filter": ("off", "low_pass", "high_pass"),
    "low_frequency": (200, 400), "high_frequency": (4000, 8000), "vowel": ("a", "i", "u", "e", "o"),
    "polarity": ("down", "up"), "wah_polarity": ("down", "up"), "feedback_mode": ("normal", "cross"),
    "left_phase": ("normal", "inverted"), "right_phase": ("normal", "inverted"), "post_gain": (0, 6, 12, 18),
    "wave": ("triangle", "square", "sine", "saw_up", "saw_down"), "tremolo_wave": ("triangle", "square", "sine", "saw_up", "saw_down"),
    "output": ("speakers", "headphones"), "modulation": ("chorus", "flanger"), "tremolo_type": ("tremolo", "auto_pan"),
    "reverb_type": ("room1", "room2", "stage1", "stage2", "hall1", "hall2"), "gate_type": ("normal", "reverse", "sweep1", "sweep2"),
    "noise_type": ("white", "pink"), "disc_type": ("lp", "ep", "sp", "random"), "hum_frequency": (50, 60), "noise_channels": ("mono", "stereo"),
    "ratio": (1.5, 2, 4, 100),
}  # fmt: skip
_REFLECTIONS = ("small_hall", "large_hall", "random", "reverse", "plate", "spring")
_XG_CHOICES: dict[str, tuple[Any, ...]] = {
    "input_mode": ("mono", "stereo"), "diffusion_mode": ("mono", "stereo"), "input_select": ("left", "right", "both"),
    "amp_type": ("off", "stack", "combo", "tube"), "pan_direction": ("left_right", "to_right", "to_left", "turn_left", "turn_right", "switch"),
    "early_reflections1.pattern": _REFLECTIONS, "early_reflections2.pattern": _REFLECTIONS,
}  # fmt: skip

# What a parameter does. A name ending in one of these does the same for the part of the effect the rest of it names.
MEANINGS: dict[str, str] = {
    "acceleration": "how fast it moves to a new setting; a higher number is faster", "amp_type": "the amplifier it sounds through; where the type has an amp_on, heard only with it on",
    "attack": "how far quieter playing is raised under the same ceiling",
    "azimuth": "the direction it sounds from, round the listener", "balance": "between the dry sound and the effect", "clockwise": "which way it turns",
    "coarse": "pitch change", "cutoff": "where the filter works, low to high", "delay": "the time to the repeat",
    "delay_offset": "how far the moving copy lags behind the sound at the least; the modulation adds to it", "density": "how much the reflections are blurred into each other, 0 not at all",
    "depth": "how far the modulation moves", "depth_deviation": "64 none; above it each further one of the six voices moves more, below it less",
    "radio_detune": "how far the station is off: a higher number plays the sound quieter, and from 125 it whistles and the radio noise joins it", "radio_noise_level": "how loud the radio's noise is; heard only with radio_detune from 125", "diffusion": "how widely the reflections are spread, 0 not at all",
    "diffusion_mode": "whether both sides get the same output (mono) or differ (stereo)", "disc_type": "the record whose click is added, once a turn: lp slowest, sp fastest; random adds clicks at changing times",
    "direction": "how the sound travels between the speakers: back and forth, one way and again, round the listener, or in a hard switch",
    "drive": "how hard the distortion is pushed", "drive_type": "how it clips: overdrive softly, distortion hard",
    "dry_wet": "1 only the dry sound, 64 both alike, 127 only the effect; works only on a track the effect is inserted in",
    "early_balance": "1 only the first reflections, 127 only the reverberation", "edge": "how sharply it clips, 0 softly",
    "feedback": "how much of the output comes back in", "feedback_delay": "the time the fed-back sound waits", "feedback_mode": "cross sends each side's repeats to the other side",
    "filter": "the filter on the effect's sound, which works at its cutoff", "fine": "pitch change beside the coarse one", "frequency": "the frequency it works at",
    "front_rear_depth": "how far it moves to the front and the back; only while the direction is turn_left or turn_right",
    "gain": "cut or boost", "gate_time": "how long the reverberation lasts before it is cut",
    "gate_type": "how the reverberation runs until it is cut: evenly, growing (reverse), or from right to left (sweep1) and left to right (sweep2)",
    "height": "the room's height", "high_damp": "how much of the highs the repeats or the reverberation keep; a higher number keeps more", "high_pass": "takes the lows away below this frequency",
    "initial_delay": "the time to the first reflection", "input_mode": "whether the two sides are mixed on the way in (mono) or stay apart (stereo)", "input_select": "which side of the sound is repeated",
    "level": "how loud it comes out", "level_balance": "between the two shifted voices", "liveness": "how strong the weaker reflections are; a higher number brings all of them near the strongest",
    "lo_fi_type": "how coarse the sound is made", "low_pass": "takes the highs away above this frequency",
    "manual": "where the sweep sits, low to high", "mix": "how much of the effect is added", "modulation": "which of the two effects plays", "noise_channels": "whether the effect is mixed to one channel, which its pan places, or works on each side, where the pan does nothing",
    "noise_type": "the colour of the added noise", "on": "whether this part of the effect works", "output": "what it will be heard on",
    "pan": "0 left, 64 centre, 127 right", "pan_deviation": "how widely the six voices are spread, 0 all together", "pattern": "which set of reflections", "peak": "how sharp the filter's peak is",
    "phase": "how far apart the two sides' modulation runs", "phase_offset": "where the sweep starts, low to high; the depth moves it up from there", "polarity": "which way louder playing and the modulation move the filter",
    "post_filter": "what is taken away after the sound is made coarse", "post_gain": "gain after it, in dB",
    "pre_delay": "the time before the effect sounds", "pre_delay_deviation": "each further one of the six voices comes in this many ms later", "pre_filter": "how the sound is pressed before it is made coarse",
    "q": "how narrow the band is", "rate": "how fast the modulation turns", "ratio": "how hard it holds back above the threshold, to 1; 1.5 sounds as 4 to 3",
    "release": "how long the level takes to come back after a loud note; a higher number is slower", "resonance": "how sharp the peak is", "reverb_delay": "the time from the first reflections to the reverberation",
    "reverb_type": "the room it sounds like", "room_depth": "the room's length from front to back", "room_size": "how far apart the reflections are",
    "sensitivity": "how much the playing drives it", "separation": "how much the horn swells from side to side as it turns, 0 not at all",
    "shift_mode": "how the shifter cuts the sound: a higher number answers later and holds low notes better", "left_phase": "inverted turns the left side's repeats over", "right_phase": "inverted turns the right side's repeats over", "speed": "below 64 slow, from 64 fast",
    "stages": "how many filter stages it has; more make more notches", "step_rate": "how fast the flanger steps", "sustain": "how fast the level comes back after a loud note; a higher number is faster and holds the end of a note up",
    "threshold": "the level it starts at; a higher number leaves more of the playing alone", "time": "how long the reverberation lasts", "tremolo_type": "whether it moves the level or the place between the speakers",
    "turn": "whether it goes round by itself; turned off, it runs on to its azimuth and stays there", "turn_speed": "how fast it goes round",
    "vowel": "which vowel it speaks", "wah_filter": "the shape of the filter that moves", "wall_vary": "how much further apart some of the room's echoes lie than the rest, 0 none", "wave": "the shape of the modulation",
    "width": "how wide the room is", "mid_width": "how narrow the band is; a higher number is narrower",
}  # fmt: skip

# What a number stands for where the synthesizer counts it in a unit, or stops before the last number it keeps: from the
# engine's own conversions (``engine/spessasynth_core``, the GS and XG ``conversion.ts`` and the effects that differ from
# them), which no message or answer of it gives. By a parameter's name or its ending, as ``MEANINGS``; ``type.name``, the
# type's name or its ending too, is for those types alone. A number is what the type's own processor makes of it in its
# loop, not what a conversion gives before it: types that share one can use it differently (the XG chorus3's and
# delay_lr's feedback). Where another setting or a part of the type decides it too, the text names that.
_RATE = "0.05 Hz a number to 5 Hz at 99, then coarser to 10 Hz at 125"
_FINE_RATE = "0.05 Hz a number, 6.4 Hz at most"
_LONG_DELAY = "200 ms at 0, 5 ms a number to 550 at 70, then 10, 1000 from 115"
_LOOP = "0 none, 127 the most (89 %)"
_GS_SCALES: dict[str, str] = {
    "azimuth": "12 degrees every 4 numbers: 62-65 in front, lower to the left, higher to the right, both ends behind",
    "balance": "0-14 only the dry sound, 64 both in full, 114-127 only the effect", "lo_fi.balance": "0 only the dry sound, 127 only the effect, crossing over evenly",
    "level_balance": "0-14 only voice a, 64 both in full, 114-127 only voice b",
    "coarse": "semitones, 64 none: 40 is -24 and 76 is +12, and further numbers do no more", "fine": "2 cents a number, 64 none: 14 is -100 and 114 is +100, and further numbers do no more",
    "cutoff": "250 Hz to 8 kHz, a step every 8 numbers",
    "delay": "0 to 500 ms: 5 at 50, 10 at 60, 40 at 90, 100 at 96, 300 at 116, 500 from 126",
    "triple_tap_delay.delay": _LONG_DELAY, "quadruple_tap_delay.delay": _LONG_DELAY, "time_control_delay.delay": "198 ms at 0, about 5 ms a number to 595 at 80, then 10, 992 from 120",
    "multi.delay": "5 ms a number, 0 to 635", "multi.delay_feedback": "0 none, 127 the most (88 %)",
    "acceleration": "a step every 8 numbers: two thirds of the way in about 8 s at 0, 1 s at 56, 0.26 s at 96, 0.03 s from 120",
    "bass_multi.amp_type": "three bass amplifiers, which roll off from about 160 Hz down and 2 kHz up for 0, 80 Hz and 2 kHz for 1, 40 Hz and 4 kHz for 2",
    "feedback": "2 % a number, 64 none: 113 is 98 % and 15 is 98 % turned over, and further numbers do no more",
    "multi.flanger_feedback": "2 % a number, 64 none, below it turned over, 98 % at most; only while the modulation is flanger",
    "frequency": "200 Hz to 6.3 kHz, a step every 8 numbers", "ring_frequency": "a semitone a number, as a key's number (69 is 440 Hz), 8 kHz at most",
    "gain": "1 dB a number, 64 none: 52 is -12 and 76 is +12, and further numbers do no more",
    "gate_time": "5 ms at 0, 5 ms a number, 500 from 99",
    "high_damp": "315 Hz to 8 kHz, a step every 8 numbers; 120-127 all of them", "low_pass": "250 Hz to 6.3 kHz, a step every 8 numbers; 120-127 takes nothing away",
    "lo_fi1.lo_fi_type": "0-2 15 bits, 3-5 11 bits, 6-8 11 bits with clipped peaks; the three of each hold the sound at 16, 10.7 and 8 kHz", "lo_fi2.lo_fi_type": "0 the least to 5 the most",
    "lo_fi1.pre_filter": "0 not at all; 1-5 compressed, then raised 6 dB for 1 and 2, 12 for 3 and 4, 18 for 5; 2 and 4 take the highs above 4 kHz away too", "lo_fi1.post_filter": "0 nothing; the lows below 630 Hz for 1, 3 and 5, below 1.6 kHz for 2 and 4, with a dip at 1 kHz that widens",
    "phase": "2 degrees a number, 180 from 90", "pre_delay": "0 to 100 ms: 5 at 50, 10 at 60, 50 at 100, 100 from 125",
    "rate": _RATE, "step_rate": "0.1 steps a second a number to 10 at 99, then coarser to 20 at 125", "turn_speed": "0.05 turns a second a number to 5 at 99, then coarser to 10 at 125", "multi.modulation_rate": _FINE_RATE,
    "rhodes_multi.phaser_rate": _FINE_RATE, "rhodes_multi.tremolo_rate": _FINE_RATE, "keyboard_multi.phaser_rate": _FINE_RATE,
    "release": "a time constant of 0.06 s at 0, 0.5 s at 64, 4.1 s at 127", "resonance": _LOOP, "sustain": "the whole way back in 11 s at 0, 0.44 s at 127",
    "shift_mode": "pieces of 64, 85, 128, 171 and 256 ms for 0 to 4", "time": "about 0.5 s at 32 to 2.5 s at 127 in room1, 1.2 s to 6.2 s in hall1",
}  # fmt: skip
_XG_FREQUENCY = "20 Hz at 0, 1 kHz at 34, 20 kHz at 60, 6 numbers an octave"
_ROOM_LENGTH = "0.5 m at 0, 10.2 at 37, 20.2 at 73, 30.2 at 104"
_REFLECTION_DELAY = "0.1 ms at 0, 99 at 63, 200 at 127"
_XG_RATE = "0 stands still, 2.7 Hz at 64, 39.7 Hz at 127"
_FADE = "for the lows; the highs fade sooner, by high_damp"
_ROOM_TIME = f"about 0.1 s at 0, 1 at 10, 1.9 at 20, 4 at 40, 9.7 at 60, 18.5 at 69, {_FADE}. The room's lengths only space the echoes"
_XG_SCALES: dict[str, str] = {
    "auto_wah.cutoff": "where the sweep starts: about 52 Hz at 0 and 1.1 kHz at 64, then higher, where a lower resonance puts the same number higher; the depth moves it up from there",
    "delay": "0.1 ms a number", "karaoke.delay": "0.1 ms at 0 to 400 ms at 127",
    "delay_offset": "0.1 ms a number to 10 ms at 100, then coarser to 50 ms at 127", "initial_delay": "0.1 ms at 0, 99 at 63", "reverb_delay": "0.1 ms at 0, 99 at 63",
    **dict.fromkeys(("early_reflections.initial_delay", "gate_reverb.initial_delay", "reverse_gate.initial_delay"), _REFLECTION_DELAY),
    "feedback": "64 none, 127 the most (96 %), 1 as much turned over", "delay_lr.feedback": "64 none, 127 the most (48 % after each of its two feedback delays), 1 as much turned over",
    "chorus.feedback": "64 none, 127 the most (72 %), 1 as much turned over", "celeste.feedback": "64 none, 127 the most (72 %), 1 as much turned over",
    "chorus3.feedback": "64 none, 127 the most (48 % of each of its two copies), 1 as much turned over",
    "frequency": _XG_FREQUENCY, "high_pass": _XG_FREQUENCY, "low_pass": _XG_FREQUENCY,
    "gain": "1 dB a number, 64 none", "mid_width": "a tenth a number: 10 is a Q of 1, 120 of 12", "phase": "3 degrees a number, 64 none: 4 is -180 and 124 is +180",
    "phaser.phase": "64 none, 4 and 124 half a turn apart; between them the right side sweeps less far and turns back more often, at 34 and 94 half as far and twice as often",
    "rate": _XG_RATE, "symphonic.rate": f"{_XG_RATE}; a second, smaller sweep runs 8 times as fast", "rotary_speaker.rate": f"{_XG_RATE}; one of its four copies moves twice as fast",
    "time": f"0.1 s at 0, 1 at 10, 2 at 20, 4.1 at 40, 10 at 60, 19 at 69, {_FADE}", "tunnel.time": _ROOM_TIME,
    "white_room.time": f"{_ROOM_TIME}; those along room_depth last longer, 12.9 s at 60", "canyon.time": f"{_ROOM_TIME}; those along width last longer, 12.9 s at 60",
    "basement.time": f"{_ROOM_TIME}; those along width end sooner, 8.2 s at 60, and those along room_depth last longer, 12.9 s",
    "width": _ROOM_LENGTH, "height": _ROOM_LENGTH, "room_depth": _ROOM_LENGTH,
}  # fmt: skip


@dataclass(frozen=True)
class EffectParameter:
    """A parameter of an effect type: its number in the messages (from 0), the lowest and highest number the
    synthesizer keeps, its default there, its named choices, in the order of the numbers from ``low``, and otherwise what
    a number stands for (``scale``), where the synthesizer counts it in a unit."""

    name: str
    slot: int
    low: int
    high: int
    default: int
    choices: tuple[Any, ...] = ()
    scale: str | None = None

    def accepts(self, value: Any) -> bool:
        if self.choices:
            return any(isinstance(value, bool) == isinstance(choice, bool) and value == choice for choice in self.choices)
        return is_whole(value, self.low, self.high)

    def takes(self) -> str:
        return "one of " + ", ".join(map(_shown, self.choices)) if self.choices else whole_range(self.low, self.high)

    def number(self, value: Any) -> int:
        """The number a value is sent as."""
        return self.low + self.choices.index(value) if self.choices else value

    def value(self, number: int) -> Any:
        """What a number means: its choice, or itself (also where the synthesizer holds one outside the choices)."""
        at = number - self.low
        return self.choices[at] if self.choices and 0 <= at < len(self.choices) else number

    def describe(self) -> dict[str, Any]:
        """As the guide's lookup gives it (``core/lookup.py``)."""
        return {
            "takes": self.takes(),
            "default": self.value(self.default),
            "meaning": next(MEANINGS[ending] for ending in _endings(self.name) if ending in MEANINGS),
            **({"scale": self.scale} if self.scale else {}),
        }


@dataclass(frozen=True)
class EffectType:
    """A type of an effect: its name, the two bytes that choose it, its parameters by name, in the order they are sent,
    and for the GS insertion effect what its two control sources move (None for nothing)."""

    name: str
    number: int
    parameters: dict[str, EffectParameter] = field(default_factory=dict)
    controls: tuple[str | None, str | None] | None = None


def _shown(choice: Any) -> str:
    return str(choice).lower() if isinstance(choice, bool) else str(choice)


def _endings(name: str) -> list[str]:
    """A name and its endings, longest first, without the digits that number like parts (``mid2_gain``: ``mid_gain``, ``gain``)."""
    words = [word.rstrip("0123456789") for word in name.split("_")]
    return ["_".join(words[i:]) for i in range(len(words))]


def _scale(scales: dict[str, str], kind: str, parameter: str) -> str | None:
    """What a number of a type's parameter stands for: by the longest ending the table has, and for that ending what it
    says of these types before what it says of any (``modulation_pre_delay`` is a ``pre_delay``, not a ``multi.delay``)."""
    kinds = (kind, *_endings(kind))
    keys = (key for ending in _endings(parameter) for key in (*(f"{of}.{ending}" for of in kinds), ending))
    return next((scales[key] for key in keys if key in scales), None)


def _slots(text: str) -> dict[int, str]:
    """The parameters of a type as written above, by number from 0."""
    words = text.split()
    return {int(number) - 1: name for number, name in sorted(zip(words[::2], words[1::2], strict=True), key=lambda pair: int(pair[0]))}


def _named(block: str) -> dict[str, tuple[str, dict[int, str], tuple[str | None, str | None] | None]]:
    """The types Bandroom names for a block, by their two bytes: (name, parameters by number, controls)."""
    if block == GS_INSERTION:
        out = {}
        for line in _GS_TYPES.strip().splitlines():
            head, controls, slots = line.split("/")
            code, name = head.split()
            first, second = (None if control == "-" else control for control in controls.split())
            out[code] = (name, _slots(slots), (first, second))
        return out
    present = engine_effects.TYPES[_types_of(block)]
    named = {code: (name, _slots(slots), None) for code, (name, slots) in _XG_TYPES.items() if code in present}
    if block in XG_INSERTIONS:
        named["0000"] = ("thru", {}, None)  # an insertion effect's first type passes the sound on, a system effect's gives none
    if block == XG_REVERB:
        # a system effect is heard beside the dry sound: how it is mixed is its return, not this
        named = {code: (name, {slot: parameter for slot, parameter in slots.items() if parameter != "dry_wet"}, None) for code, (name, slots, _) in named.items()}
    return named


def _joined(block: str) -> dict[str, EffectType]:
    """A block's types by name: what Bandroom names, with the values and defaults the engine has for each. A parameter
    the block keeps at one value whatever it is sent (the XG chorus effect's last seven) is none of the type's there."""
    choices, scales = (_GS_CHOICES, _GS_SCALES) if block == GS_INSERTION else (_XG_CHOICES, _XG_SCALES)
    held = engine_effects.TYPES[_types_of(block)]
    out: dict[str, EffectType] = {}
    for code, (name, slots, controls) in _named(block).items():
        row = held[code]
        parameters = {}
        for slot, parameter in slots.items():
            low, high = row["low"][slot], row["high"][slot]
            if low < high:
                named = choices.get(f"{name}.{parameter}", choices.get(parameter, ()))
                parameters[parameter] = EffectParameter(parameter, slot, low, high, row["defaults"][slot], named, None if named else _scale(scales, name, parameter))
        out[name] = EffectType(name, int(code, 16), parameters, controls)
    return out


# Each block's types, by name.
TYPES: dict[str, dict[str, EffectType]] = {block: _joined(block) for block in TYPED_BLOCKS}


def type_numbered(block: str, number: int) -> EffectType | None:
    """The type of a block that two bytes choose; None for one Bandroom has no name for."""
    return next((kind for kind in TYPES[block].values() if kind.number == number), None)
