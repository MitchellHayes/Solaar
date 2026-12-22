## Copyright (C) Solaar Contributors https://pwr-solaar.github.io/Solaar/
##
## This program is free software; you can redistribute it and/or modify
## it under the terms of the GNU General Public License as published by
## the Free Software Foundation; either version 2 of the License, or
## (at your option) any later version.
##
## This program is distributed in the hope that it will be useful,
## but WITHOUT ANY WARRANTY; without even the implied warranty of
## MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
## GNU General Public License for more details.
##
## You should have received a copy of the GNU General Public License along
## with this program; if not, write to the Free Software Foundation, Inc.,
## 51 Franklin Street, Fifth Floor, Boston, MA 02110-1301 USA.

"""Button actions that onboard profiles can store, and button layouts for known mice.

An onboard profile stores 4 bytes per button.  This module names the actions people
pick in the button editor and converts between them and those 4 bytes, without any
user interface code, so that it can be tested on its own.
"""

from __future__ import annotations

import dataclasses

from typing import Optional

from . import special_keys
from .hidpp20 import Button

UNASSIGNED = b"\xff\xff\xff\xff"  # slot not used: the button keeps the device's default behavior
DISABLED = b"\x80\x00\x00\x00"  # send nothing

# HID modifier byte bits, as stored in a key action
MODIFIERS = (
    (0x01, "Ctrl"),
    (0x02, "Shift"),
    (0x04, "Alt"),
    (0x08, "Super"),
    (0x10, "Right Ctrl"),
    (0x20, "Right Shift"),
    (0x40, "Right Alt"),
    (0x80, "Right Super"),
)


@dataclasses.dataclass(frozen=True)
class Action:
    group: str
    label: str
    raw: bytes


def _mouse(mask):
    return b"\x80\x01" + mask.to_bytes(2, "big")


def _function(code):
    return bytes((0x90, code, 0x00, 0x00))


def _consumer(code):
    return b"\x80\x03" + code.to_bytes(2, "big")


ACTIONS = (
    Action("Basic", "Do nothing", DISABLED),
    Action("Mouse", "Left click", _mouse(0x0001)),
    Action("Mouse", "Right click", _mouse(0x0002)),
    Action("Mouse", "Middle click", _mouse(0x0004)),
    Action("Mouse", "Back", _mouse(0x0008)),
    Action("Mouse", "Forward", _mouse(0x0010)),
    Action("Scroll", "Scroll left", _function(0x01)),
    Action("Scroll", "Scroll right", _function(0x02)),
    Action("Scroll", "Scroll up", _function(0x11)),
    Action("Scroll", "Scroll down", _function(0x10)),
    Action("Sensitivity", "DPI up", _function(0x03)),
    Action("Sensitivity", "DPI down", _function(0x04)),
    Action("Sensitivity", "DPI cycle", _function(0x05)),
    Action("Sensitivity", "DPI default", _function(0x06)),
    Action("Sensitivity", "DPI shift (sniper)", _function(0x07)),
    Action("Profiles", "Next profile", _function(0x08)),
    Action("Profiles", "Previous profile", _function(0x09)),
    Action("Profiles", "Cycle profiles", _function(0x0A)),
    Action("Other", "G-Shift", _function(0x0B)),
    Action("Other", "Battery status", _function(0x0C)),
    Action("Media", "Volume up", _consumer(0x00E9)),
    Action("Media", "Volume down", _consumer(0x00EA)),
    Action("Media", "Mute", _consumer(0x00E2)),
    Action("Media", "Play/pause", _consumer(0x00CD)),
    Action("Media", "Next track", _consumer(0x00B5)),
    Action("Media", "Previous track", _consumer(0x00B6)),
    Action("Media", "Stop", _consumer(0x00B7)),
)
G_SHIFT = _function(0x0B)
GROUPS = ("Mouse", "Scroll", "Sensitivity", "Profiles", "Media", "Other")
_BY_RAW = {a.raw: a for a in ACTIONS}


def key_action(modifiers: int, keycode: int) -> bytes:
    """A key, with modifiers, as the 4 bytes a profile stores."""
    if not 0 <= modifiers <= 0xFF or not 0 <= keycode <= 0xFF:
        raise ValueError("modifiers and key code must fit in a byte")
    return bytes((0x80, 0x02, modifiers, keycode))


def key_names():
    """(key code, name) for keys that can be picked, in a sensible order."""
    keys = []
    for code in sorted(int(k) for k in special_keys.USB_HID_KEYCODES):
        if 0x04 <= code <= 0xE7 and not 0xE0 <= code <= 0xE7:  # real keys, modifiers are picked separately
            keys.append((code, _key_name(code)))
    return keys


_KEY_LABELS = {
    "ESC": "Esc",
    "PAGEUP": "Page Up",
    "PAGEDOWN": "Page Down",
    "SYSRQ": "Print Screen",
    "CAPSLOCK": "Caps Lock",
    "LEFTBRACE": "[",
    "RIGHTBRACE": "]",
    "HASHTILDE": "#",
    "GRAVE": "`",
    "DOT": ".",
    "NUMLOCK": "Num Lock",
    "SCROLLLOCK": "Scroll Lock",
}


def _key_name(code):
    try:
        name = str(special_keys.USB_HID_KEYCODES[code])
    except Exception:
        return f"key {code:#04x}"
    if name in _KEY_LABELS:
        return _KEY_LABELS[name]
    if name.startswith("KP") and len(name) > 2:
        return "Keypad " + _key_name_tail(name[2:])
    return _key_name_tail(name)


def _key_name_tail(name):
    # Solaar names keys in capitals (TAB, ENTER); show multi-letter names as words (Tab, Enter)
    return name.capitalize() if len(name) > 1 and name.isupper() and not name[1:].isdigit() else name


def describe(raw: bytes) -> str:
    """Human-readable description of a stored button action."""
    raw = bytes(raw)
    if raw == UNASSIGNED:
        return "Default"
    if raw in _BY_RAW:
        return _BY_RAW[raw].label
    behavior, kind = raw[0] >> 4, raw[1]
    if behavior == 0x8 and kind == 0x00:
        return "Do nothing"
    if behavior == 0x8 and kind == 0x02:
        mods = [name for bit, name in MODIFIERS if raw[2] & bit]
        return "+".join(mods + [_key_name(raw[3])]) if raw[3] else "+".join(mods) or "No key"
    if behavior == 0x8 and kind == 0x03:
        code = (raw[2] << 8) + raw[3]
        return f"Media: {special_keys.HID_CONSUMERCODES[code]}"
    if behavior == 0x8 and kind == 0x01:
        return f"Mouse button {special_keys.MOUSE_BUTTONS[(raw[2] << 8) + raw[3]]}"
    if behavior == 0x9:
        return f"Function {raw[1]:#04x}"
    if behavior in (0x0, 0x1):
        return "Macro (not editable here)"
    return f"Unknown ({raw.hex(' ')})"


def to_button(raw: bytes) -> Button:
    """A hidpp20.Button that writes back exactly these 4 bytes."""
    raw = bytes(raw)
    if raw == UNASSIGNED:
        return Button(behavior=0xF, bytes=raw)
    button = None
    try:
        button = Button.from_bytes(raw)
    except Exception:
        button = None
    if button is None or button.to_bytes() != raw:
        # keep anything Solaar can't round-trip as raw bytes (Button.to_bytes returns .bytes when behavior is None)
        button = Button(behavior=None, bytes=raw)
    return button


def from_button(button: Optional[Button]) -> bytes:
    if button is None:
        return UNASSIGNED
    return bytes(button.to_bytes())


@dataclasses.dataclass(frozen=True)
class Slot:
    index: int  # position in the profile's button table
    name: str  # short name, e.g. G4
    description: str  # what the button is
    x: float  # position on the drawing, 0..1 of its width
    y: float  # position on the drawing, 0..1 of its height
    default: bytes  # factory action


@dataclasses.dataclass(frozen=True)
class Layout:
    name: str
    slots: tuple
    drawing: str  # which outline to draw


# G502 X PLUS / G502 X LIGHTSPEED: table order matches the mouse's MOUSE BUTTON SPY bits
G502_X = Layout(
    "G502 X",
    (
        Slot(0, "G1", "Left button", 0.36, 0.25, _mouse(0x0001)),
        Slot(1, "G2", "Right button", 0.66, 0.25, _mouse(0x0002)),
        Slot(2, "G3", "Wheel click", 0.51, 0.20, _mouse(0x0004)),
        Slot(3, "G4", "Back (rear thumb button)", 0.08, 0.66, _mouse(0x0008)),
        Slot(4, "G6", "Sniper (front thumb button)", 0.08, 0.44, _function(0x07)),
        Slot(5, "G5", "Forward (front thumb button)", 0.08, 0.55, _mouse(0x0010)),
        Slot(6, "‹", "Wheel tilt left", 0.40, 0.13, _function(0x01)),
        Slot(7, "›", "Wheel tilt right", 0.62, 0.13, _function(0x02)),
        Slot(8, "G9", "Button behind the wheel", 0.51, 0.40, _function(0x0A)),
        Slot(9, "G8", "Front button left of left click", 0.24, 0.15, _function(0x03)),
        Slot(10, "G7", "Rear button left of left click", 0.20, 0.30, _function(0x04)),
        Slot(11, "▼", "Wheel down", 0.51, 0.30, UNASSIGNED),
        Slot(12, "▲", "Wheel up", 0.51, 0.08, UNASSIGNED),
    ),
    "g502x",
)

_LAYOUTS = {
    "4099": G502_X,  # wireless id
    "C095": G502_X,  # USB id
}


def layout_for(device) -> Optional[Layout]:
    for ident in (getattr(device, "wpid", None), getattr(device, "product_id", None)):
        if ident and str(ident).upper() in _LAYOUTS:
            return _LAYOUTS[str(ident).upper()]
    return None


def generic_layout(count: int) -> Layout:
    slots = tuple(Slot(i, f"B{i + 1}", f"Button {i + 1}", 0.5, 0.5, UNASSIGNED) for i in range(count))
    return Layout("Generic", slots, "")


# --- DPI steps ------------------------------------------------------------------------------------

MAX_DPI_STEPS = 5  # a profile stores 5 DPI values; unused ones are 0


@dataclasses.dataclass
class DpiSteps:
    steps: list  # the DPI values the DPI buttons move between, in order
    start: int  # index of the step the profile starts on
    shift: int  # index of the step used while a DPI shift (sniper) button is held

    @classmethod
    def from_profile(cls, profile) -> DpiSteps:
        steps = [r for r in profile.resolutions[:MAX_DPI_STEPS] if 0 < r < 0xFFFF] or [800]
        last = len(steps) - 1
        return cls(steps, min(profile.resolution_default_index, last), min(profile.resolution_shift_index, last))

    def apply(self, profile):
        if not 1 <= len(self.steps) <= MAX_DPI_STEPS:
            raise ValueError(f"a profile holds 1 to {MAX_DPI_STEPS} DPI steps")
        profile.resolutions = list(self.steps) + [0] * (MAX_DPI_STEPS - len(self.steps))
        profile.resolution_default_index = min(self.start, len(self.steps) - 1)
        profile.resolution_shift_index = min(self.shift, len(self.steps) - 1)

    def add(self, dpi):
        if len(self.steps) >= MAX_DPI_STEPS:
            raise ValueError(f"a profile holds at most {MAX_DPI_STEPS} DPI steps")
        self.steps.append(dpi)

    def remove(self, index):
        if len(self.steps) <= 1:
            raise ValueError("a profile needs at least one DPI step")
        del self.steps[index]
        for name in ("start", "shift"):
            value = getattr(self, name)
            if value > index or value == len(self.steps):
                setattr(self, name, max(0, value - 1))

    def copy(self) -> DpiSteps:
        return DpiSteps(list(self.steps), self.start, self.shift)


def snap_dpi(dpi, allowed) -> int:
    """The allowed sensor value closest to dpi (allowed: sorted list from the sensor, or empty)."""
    if not allowed:
        return int(dpi)
    return min(allowed, key=lambda a: (abs(a - dpi), a))
