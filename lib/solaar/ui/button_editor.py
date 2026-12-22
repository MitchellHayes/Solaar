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

"""Buttons page: pick what each mouse button does and save it to an onboard profile."""

import logging
import math

import gi

from logitech_receiver import common
from logitech_receiver import hidpp20
from logitech_receiver import onboard_actions as oa
from logitech_receiver import settings_templates
from logitech_receiver.hidpp20_constants import SupportedFeature

from solaar.i18n import _

from .common import ui_async

gi.require_version("Gtk", "3.0")
gi.require_version("PangoCairo", "1.0")
from gi.repository import GLib  # NOQA: E402
from gi.repository import Gtk  # NOQA: E402
from gi.repository import Pango  # NOQA: E402
from gi.repository import PangoCairo  # NOQA: E402

logger = logging.getLogger(__name__)

PRIMARY, GSHIFT, DPI = "primary", "gshift", "dpi"
_RADIUS = 13
_SMALL_FONT = Pango.FontDescription.from_string("Sans 8")


def _copy_tables(tables):
    return {n: {k: (v.copy() if isinstance(v, oa.DpiSteps) else list(v)) for k, v in t.items()} for n, t in tables.items()}


def supported(device):
    return bool(device) and SupportedFeature.ONBOARD_PROFILES in (device.features or ())


def _g502x_outline(cr, w, h):
    """Simple top-down outline of a G502 X style mouse, in a w x h box."""
    p = [
        ("m", 0.30, 0.06),
        ("c", 0.40, 0.00, 0.62, 0.00, 0.72, 0.06),
        ("c", 0.80, 0.12, 0.84, 0.30, 0.86, 0.48),
        ("c", 0.90, 0.72, 0.82, 0.96, 0.54, 0.98),
        ("c", 0.30, 0.99, 0.16, 0.86, 0.17, 0.70),
        ("c", 0.18, 0.62, 0.20, 0.60, 0.19, 0.52),
        ("c", 0.18, 0.40, 0.20, 0.20, 0.30, 0.06),
    ]
    for item in p:
        pts = [v * (w if i % 2 == 0 else h) for i, v in enumerate(item[1:])]
        if item[0] == "m":
            cr.move_to(*pts)
        else:
            cr.curve_to(*pts)
    cr.close_path()
    cr.stroke()
    cr.rectangle(0.47 * w, 0.10 * h, 0.08 * w, 0.17 * h)  # wheel
    cr.stroke()
    cr.move_to(0.51 * w, 0.27 * h)  # split between left and right buttons
    cr.line_to(0.51 * w, 0.44 * h)
    cr.stroke()
    for y0, y1 in ((0.40, 0.48), (0.50, 0.60), (0.62, 0.70)):  # thumb buttons
        cr.rectangle(0.19 * w, y0 * h, 0.03 * w, (y1 - y0) * h)
        cr.stroke()


class _Mirror:
    """Calls a method on several widgets at once (the same control shown on both tabs); reads from the first."""

    def __init__(self):
        self.widgets = []

    def add(self, widget):
        self.widgets.append(widget)
        return widget

    def __getattr__(self, name):
        if name.startswith("get_"):
            return getattr(self.widgets[0], name)

        def call(*args):
            for w in self.widgets:
                getattr(w, name)(*args)

        return call


class ButtonEditor:
    """Edits a device's onboard profiles. Shown as two tabs, buttons_page and dpi_page, sharing one set of edits."""

    def __init__(self):
        self._device = None
        self._profiles = None
        self._tables = {}  # profile number -> {PRIMARY: [raw...], GSHIFT: [raw...]}
        self._saved = {}
        self._profile = None
        self._layer = PRIMARY
        self._layout = None
        self._slot = 0
        self._host_mode = False
        self._busy = False
        self._allowed_dpi = []
        self._current_dpi_index = None
        self._current_sector = None
        self._dpi_now = []

        self._status = _Mirror()
        self._profile_combo = _Mirror()
        self._save = _Mirror()
        self._revert = _Mirror()

        layers = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        layers.get_style_context().add_class("linked")
        self._primary_btn = Gtk.RadioButton.new_with_label(None, _("Primary"))
        self._gshift_btn = Gtk.RadioButton.new_with_label_from_widget(self._primary_btn, _("G-Shift"))
        for b in (self._primary_btn, self._gshift_btn):
            b.set_mode(False)
            b.set_focus_on_click(False)
            b.connect("toggled", self._layer_changed)
            layers.pack_start(b, False, False, 0)

        self.buttons_page = self._page(extra=layers)
        self._note = Gtk.Label(xalign=0, wrap=True)
        self._note.get_style_context().add_class("dim-label")
        self.buttons_page.pack_start(self._note, False, False, 0)

        body = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        self._area = Gtk.DrawingArea()
        self._area.set_size_request(260, 330)
        self._area.add_events(1 << 8)  # Gdk.EventMask.BUTTON_PRESS_MASK
        self._area.connect("draw", self._draw)
        self._area.connect("button-press-event", self._clicked)
        self._area.set_has_tooltip(True)
        self._area.connect("query-tooltip", self._tooltip)
        body.pack_start(self._area, False, False, 0)

        right = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self._title = Gtk.Label(xalign=0)
        self._subtitle = Gtk.Label(xalign=0)
        self._subtitle.get_style_context().add_class("dim-label")
        self._current = Gtk.Label(xalign=0)
        right.pack_start(self._title, False, False, 0)
        right.pack_start(self._subtitle, False, False, 0)
        right.pack_start(self._current, False, False, 0)
        quick = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        nothing = Gtk.Button(label=_("Do nothing"))
        nothing.set_tooltip_text(_("The button sends nothing when pressed"))
        nothing.connect("clicked", lambda _w: self._assign(oa.DISABLED))
        restore = Gtk.Button(label=_("Restore default"))
        restore.connect("clicked", self._restore_default)
        quick.pack_start(nothing, False, False, 0)
        quick.pack_start(restore, False, False, 0)
        right.pack_start(quick, False, False, 2)

        picker = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        for group in oa.GROUPS:
            label = Gtk.Label(xalign=0)
            label.set_markup(f"<small>{GLib.markup_escape_text(_(group))}</small>")
            label.get_style_context().add_class("dim-label")
            picker.pack_start(label, False, False, 0)
            grid = Gtk.Grid(column_spacing=4, row_spacing=4, column_homogeneous=True)
            for i, action in enumerate(a for a in oa.ACTIONS if a.group == group):
                b = Gtk.Button(label=_(action.label))
                b.connect("clicked", lambda _w, raw=action.raw: self._assign(raw))
                grid.attach(b, i % 2, i // 2, 1, 1)
            picker.pack_start(grid, False, False, 0)

        label = Gtk.Label(xalign=0)
        label.set_markup(f"<small>{GLib.markup_escape_text(_('Key'))}</small>")
        label.get_style_context().add_class("dim-label")
        picker.pack_start(label, False, False, 0)
        keys = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        self._mods = []
        for bit, name in oa.MODIFIERS[:4]:
            check = Gtk.CheckButton(label=_(name))
            check._bit = bit
            self._mods.append(check)
            keys.pack_start(check, False, False, 0)
        picker.pack_start(keys, False, False, 0)
        keys2 = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        self._key_combo = Gtk.ComboBoxText()
        for code, name in oa.key_names():
            self._key_combo.append(str(code), name)
        self._key_combo.set_active_id(str(0x04))
        keys2.pack_start(self._key_combo, True, True, 0)
        set_key = Gtk.Button(label=_("Set key"))
        set_key.connect("clicked", self._set_key)
        keys2.pack_start(set_key, False, False, 0)
        picker.pack_start(keys2, False, False, 0)

        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.set_min_content_height(260)
        scroll.add(picker)
        right.pack_start(scroll, True, True, 0)
        body.pack_start(right, True, True, 0)
        self.buttons_page.pack_start(body, True, True, 0)
        self._footer(self.buttons_page)

        self.dpi_page = self._page()
        self.dpi_page.pack_start(self._build_dpi_page(), True, True, 0)
        self._footer(self.dpi_page)
        self.dpi_page.connect("map", self._dpi_shown)
        self._refresh()

    def _page(self, extra=None):
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        page.set_border_width(4)
        top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        top.pack_start(Gtk.Label(label=_("Profile")), False, False, 0)
        combo = self._profile_combo.add(Gtk.ComboBoxText())
        combo.connect("changed", self._profile_changed)
        top.pack_start(combo, False, False, 0)
        if extra is not None:
            top.pack_start(extra, False, False, 8)
        top.pack_end(self._status.add(Gtk.Label(xalign=1)), True, True, 0)
        page.pack_start(top, False, False, 0)
        return page

    def _footer(self, page):
        bottom = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        revert = self._revert.add(Gtk.Button(label=_("Revert")))
        revert.connect("clicked", self._revert_clicked)
        save = self._save.add(Gtk.Button(label=_("Save to mouse")))
        save.get_style_context().add_class("suggested-action")
        save.connect("clicked", self._save_clicked)
        bottom.pack_end(save, False, False, 0)
        bottom.pack_end(revert, False, False, 0)
        page.pack_start(bottom, False, False, 0)

    def set_visible(self, visible):
        self.buttons_page.set_visible(visible)
        self.dpi_page.set_visible(visible)

    # --- loading and saving -------------------------------------------------------------------

    def set_device(self, device):
        if device is self._device and self._profiles is not None:
            return
        self._device = device
        self._profiles = None
        self._tables, self._saved = {}, {}
        self._layout = oa.layout_for(device)
        self._status.set_text(_("Reading the mouse…"))
        self._refresh()
        if device is not None and device.online:
            ui_async(self._load, device)

    def _load(self, device):
        try:
            profiles = hidpp20.OnboardProfiles.from_device(device)
            host_mode = device.feature_request(SupportedFeature.ONBOARD_PROFILES, 0x20)[0] == 0x02
            current = common.bytes2int(device.feature_request(SupportedFeature.ONBOARD_PROFILES, 0x40)[:2])
            self._read_dpi_info(device)
        except Exception as e:
            logger.warning("%s: cannot read onboard profiles: %s", device, e)
            profiles, host_mode, current = None, False, 0
        GLib.idle_add(self._loaded, device, profiles, host_mode, current)

    def _loaded(self, device, profiles, host_mode, current):
        if device is not self._device:
            return
        self._profiles = profiles
        self._host_mode = host_mode
        if profiles is not None:
            device._profiles = profiles  # keep Solaar's own copy (used for DPI and profile notices) current
        self._current_sector = current
        if profiles is None:
            self._status.set_text(_("This device's onboard profiles can't be edited"))
            self._refresh()
            return
        if self._layout is None:
            self._layout = oa.generic_layout(profiles.buttons)
        count = max(s.index for s in self._layout.slots) + 1
        for number, profile in profiles.profiles.items():
            tables = {}
            for layer, buttons in ((PRIMARY, profile.buttons), (GSHIFT, profile.gbuttons)):
                raws = [oa.from_button(b) for b in buttons] + [oa.UNASSIGNED] * count
                tables[layer] = raws[: max(count, len(buttons))]
            tables[DPI] = oa.DpiSteps.from_profile(profile)
            self._tables[number] = tables
        self._saved = _copy_tables(self._tables)
        self._profile_combo.remove_all()
        active = None
        for number, profile in profiles.profiles.items():
            label = _("Profile %d") % number + ("" if profile.enabled else " " + _("(off)"))
            self._profile_combo.append(str(number), label)
            if profile.sector == current:
                active = number
        self._profile = active or next(iter(profiles.profiles))
        self._profile_combo.set_active_id(str(self._profile))
        self._status.set_text("")
        self._rebuild_dpi()

    def _save_clicked(self, _widget):
        if not self._profiles or self._busy:
            return
        for number, tables in self._tables.items():
            profile = self._profiles.profiles[number]
            profile.buttons = [oa.to_button(r) for r in tables[PRIMARY]]
            if self._profiles.gbuttons:
                profile.gbuttons = [oa.to_button(r) for r in tables[GSHIFT]]
            tables[DPI].apply(profile)
        self._busy = True
        self._status.set_text(_("Saving…"))
        self._refresh()
        ui_async(self._write, self._device, self._profiles)

    def _write(self, device, profiles):
        try:
            written = profiles.write(device)
            error = None
            if written:
                self._reload_active(device)
        except Exception as e:
            logger.warning("%s: cannot write onboard profiles: %s", device, e)
            written, error = 0, e
        GLib.idle_add(self._written, written, error)

    @staticmethod
    def _reload_active(device):
        """Re-select the active profile so the mouse uses what was just written (onboard mode only)."""
        mode = device.feature_request(SupportedFeature.ONBOARD_PROFILES, 0x20)[0]
        if mode == 0x01:
            sector = device.feature_request(SupportedFeature.ONBOARD_PROFILES, 0x40)[:2]
            if sector != b"\x00\x00":
                device.feature_request(SupportedFeature.ONBOARD_PROFILES, 0x30, sector)

    def _written(self, written, error):
        self._busy = False
        if error is None:
            self._saved = _copy_tables(self._tables)
            if self._device is not None:
                self._device._profiles = self._profiles
            self._status.set_text(_("Saved to the mouse") if written else _("No changes to save"))
        else:
            self._status.set_text(_("Couldn't save: %s") % error)
        self._dpi_shown()  # re-read which DPI speed is in use, since saving restarts the active profile

    def _revert_clicked(self, _widget):
        self._tables = _copy_tables(self._saved)
        self._status.set_text("")
        self._rebuild_dpi()

    # --- DPI steps -------------------------------------------------------------------------------

    def _build_dpi_page(self):
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        intro = Gtk.Label(xalign=0, wrap=True)
        intro.set_text(
            _(
                "The DPI buttons move through these speeds in order. The profile starts on the Start speed, "
                "and holding a DPI shift (sniper) button switches to the Sniper speed."
            )
        )
        intro.get_style_context().add_class("dim-label")
        page.pack_start(intro, False, False, 0)
        self._dpi_grid = Gtk.Grid(column_spacing=12, row_spacing=6)
        page.pack_start(self._dpi_grid, False, False, 4)
        self._dpi_add = Gtk.Button(label=_("Add speed"))
        self._dpi_add.set_halign(Gtk.Align.START)
        self._dpi_add.connect("clicked", self._dpi_add_clicked)
        page.pack_start(self._dpi_add, False, False, 0)
        return page

    def _read_dpi_info(self, device):
        """Runs off the UI thread: the sensor's allowed values and the step the mouse is on now."""
        if not self._allowed_dpi and SupportedFeature.EXTENDED_ADJUSTABLE_DPI in device.features:
            try:
                self._allowed_dpi = settings_templates.produce_dpi_list(
                    SupportedFeature.EXTENDED_ADJUSTABLE_DPI, 0x20, 3, device, 0
                )
            except Exception as e:
                logger.warning("%s: cannot read DPI list: %s", device, e)
        try:
            self._current_dpi_index = device.feature_request(SupportedFeature.ONBOARD_PROFILES, 0xB0)[0]
            sector = common.bytes2int(device.feature_request(SupportedFeature.ONBOARD_PROFILES, 0x40)[:2])
            if sector:  # 0 in host mode, where no profile is active
                self._current_sector = sector
        except Exception:
            self._current_dpi_index = None

    def device_changed(self, device):
        """The mouse changed its DPI or profile by itself: move the "in use now" marker."""
        if device is not self._device or self._profiles is None:
            return False

        def read():
            self._read_dpi_info(device)
            GLib.idle_add(self._update_dpi_marker)

        ui_async(read)
        return False

    def _dpi_shown(self, *_args):
        if self._device is not None and self._profiles is not None:
            device = self._device

            def read():
                self._read_dpi_info(device)
                GLib.idle_add(self._rebuild_dpi)

            ui_async(read)
        self._refresh()

    def _dpi(self):
        return self._tables.get(self._profile, {}).get(DPI)

    def _rebuild_dpi(self):
        for child in self._dpi_grid.get_children():
            self._dpi_grid.remove(child)
        self._dpi_now = []
        dpi = self._dpi()
        if dpi is not None:
            low = self._allowed_dpi[0] if self._allowed_dpi else 100
            high = self._allowed_dpi[-1] if self._allowed_dpi else 25600
            for col, text in enumerate((_("Speed"), _("DPI"), _("Start"), _("Sniper"), "")):
                head = Gtk.Label(label=text, xalign=0)
                head.get_style_context().add_class("dim-label")
                self._dpi_grid.attach(head, col, 0, 1, 1)
            start_group = shift_group = None
            for i, value in enumerate(dpi.steps):
                row = i + 1
                self._dpi_grid.attach(Gtk.Label(label=str(row), xalign=0), 0, row, 1, 1)
                spin = Gtk.SpinButton.new_with_range(low, high, 50)
                spin.set_value(value)
                spin.set_numeric(True)
                spin.connect("value-changed", self._dpi_value_changed, i)
                self._dpi_grid.attach(spin, 1, row, 1, 1)
                start = Gtk.RadioButton.new_from_widget(start_group)
                start_group = start_group or start
                start.set_active(dpi.start == i)
                start.connect("toggled", self._dpi_choice, "start", i)
                self._dpi_grid.attach(start, 2, row, 1, 1)
                shift = Gtk.RadioButton.new_from_widget(shift_group)
                shift_group = shift_group or shift
                shift.set_active(dpi.shift == i)
                shift.connect("toggled", self._dpi_choice, "shift", i)
                self._dpi_grid.attach(shift, 3, row, 1, 1)
                extra = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
                remove = Gtk.Button.new_from_icon_name("list-remove-symbolic", Gtk.IconSize.BUTTON)
                remove.set_tooltip_text(_("Remove this speed"))
                remove.set_sensitive(len(dpi.steps) > 1)
                remove.connect("clicked", self._dpi_remove_clicked, i)
                extra.pack_start(remove, False, False, 0)
                now = Gtk.Label(label=_("in use now"))
                now.get_style_context().add_class("dim-label")
                now.set_no_show_all(True)
                extra.pack_start(now, False, False, 0)
                self._dpi_now.append(now)
                self._dpi_grid.attach(extra, 4, row, 1, 1)
        self._dpi_grid.show_all()
        self._dpi_add.set_visible(dpi is not None and len(dpi.steps) < oa.MAX_DPI_STEPS)
        self._refresh()
        return False

    def _update_dpi_marker(self):
        """Show "in use now" on the speed the mouse is using, if this profile is active and its speeds are saved."""
        dpi = self._dpi()
        saved = self._saved.get(self._profile, {}).get(DPI)
        live = dpi is not None and dpi == saved and self._is_current_profile()
        for i, label in enumerate(self._dpi_now):
            label.set_visible(live and self._current_dpi_index == i)
        return False

    def _is_current_profile(self):
        profile = self._profiles.profiles.get(self._profile) if self._profiles else None
        return profile is not None and profile.sector == self._current_sector

    def _dpi_value_changed(self, spin, index):
        dpi = self._dpi()
        if dpi is None:
            return
        value = oa.snap_dpi(spin.get_value_as_int(), self._allowed_dpi)
        if value != spin.get_value_as_int():
            spin.set_value(value)  # calls back here with the snapped value
            return
        dpi.steps[index] = value
        self._status.set_text("")
        self._refresh()

    def _dpi_choice(self, button, name, index):
        dpi = self._dpi()
        if dpi is not None and button.get_active():
            setattr(dpi, name, index)
            self._status.set_text("")
            self._refresh()

    def _dpi_add_clicked(self, _widget):
        dpi = self._dpi()
        if dpi is not None and len(dpi.steps) < oa.MAX_DPI_STEPS:
            dpi.add(oa.snap_dpi(max(dpi.steps) * 2, self._allowed_dpi))
            self._status.set_text("")
            self._rebuild_dpi()

    def _dpi_remove_clicked(self, _widget, index):
        dpi = self._dpi()
        if dpi is not None and len(dpi.steps) > 1:
            dpi.remove(index)
            self._status.set_text("")
            self._rebuild_dpi()

    # --- editing --------------------------------------------------------------------------------

    def _table(self):
        return self._tables.get(self._profile, {}).get(self._layer)

    def _assign(self, raw):
        table = self._table()
        if table is None:
            return
        table[self._slot] = bytes(raw)
        self._status.set_text("")
        self._refresh()

    def _set_key(self, _widget):
        code = self._key_combo.get_active_id()
        if code is None:
            return
        mods = sum(c._bit for c in self._mods if c.get_active())
        self._assign(oa.key_action(mods, int(code)))

    def _restore_default(self, _widget):
        slot = self._slot_info()
        if slot is not None:
            self._assign(slot.default if self._layer == PRIMARY else oa.UNASSIGNED)

    def _profile_changed(self, combo):
        number = combo.get_active_id()
        if number is None or int(number) == self._profile:
            return
        self._profile = int(number)
        self._profile_combo.set_active_id(number)  # the other tab's picker follows
        self._rebuild_dpi()

    def _layer_changed(self, button):
        if button.get_active():
            self._layer = GSHIFT if button is self._gshift_btn else PRIMARY
            self._refresh()

    def _slot_info(self):
        if not self._layout:
            return None
        return next((s for s in self._layout.slots if s.index == self._slot), None)

    def _dirty(self):
        return self._tables != self._saved

    def _refresh(self):
        loaded = self._profiles is not None
        self._update_dpi_marker()  # hidden while this profile's speeds have unsaved changes
        self._gshift_btn.set_sensitive(loaded and bool(self._profiles and self._profiles.gbuttons))
        self._save.set_sensitive(loaded and not self._busy and self._dirty())
        self._revert.set_sensitive(loaded and not self._busy and self._dirty())
        if loaded and self._dirty() and not self._busy:
            self._status.set_text(_("Unsaved changes"))
        notes = []
        if self._host_mode:
            notes.append(
                _(
                    "Some buttons are diverted to Solaar rules, so the mouse is in host mode "
                    "and ignores these until diversion is off."
                )
            )
        if loaded and self._layer == GSHIFT:
            primary = self._tables.get(self._profile, {}).get(PRIMARY, [])
            if oa.G_SHIFT not in primary:
                notes.append(_("Give a button the G-Shift action in Primary to use this layer."))
        self._note.set_text(" ".join(notes))
        self._note.set_visible(bool(notes))
        slot = self._slot_info()
        table = self._table()
        if slot is None or table is None:
            self._title.set_markup("<b>" + GLib.markup_escape_text(_("Buttons")) + "</b>")
            self._subtitle.set_text("")
            self._current.set_text("")
        else:
            self._title.set_markup(f"<b>{GLib.markup_escape_text(slot.name)}</b>")
            self._subtitle.set_text(_(slot.description))
            self._current.set_markup(
                GLib.markup_escape_text(_("Does: ")) + "<b>" + GLib.markup_escape_text(oa.describe(table[slot.index])) + "</b>"
            )
        self._area.queue_draw()

    # --- drawing --------------------------------------------------------------------------------

    def _positions(self, w, h):
        if not self._layout:
            return []
        slots = self._layout.slots
        if self._layout.drawing:
            return [(s, s.x * w, s.y * h) for s in slots]
        cols = 3
        return [(s, (0.2 + 0.3 * (i % cols)) * w, (0.12 + 0.14 * (i // cols)) * h) for i, s in enumerate(slots)]

    def _draw(self, area, cr):
        w, h = area.get_allocated_width(), area.get_allocated_height()
        style = area.get_style_context()
        fg = style.get_color(style.get_state())
        found, accent = style.lookup_color("theme_selected_bg_color")
        cr.set_line_width(1.2)
        cr.set_source_rgba(fg.red, fg.green, fg.blue, 0.45)
        if self._layout and self._layout.drawing == "g502x":
            _g502x_outline(cr, w, h)
        table = self._table() or []
        for slot, x, y in self._positions(w, h):
            selected = slot.index == self._slot
            changed = self._profile in self._saved and table[slot.index] != self._saved[self._profile][self._layer][slot.index]
            cr.new_path()
            cr.arc(x, y, _RADIUS, 0, 2 * math.pi)
            if selected and found:
                cr.set_source_rgba(accent.red, accent.green, accent.blue, 1)
                cr.fill_preserve()
            elif changed:
                cr.set_source_rgba(fg.red, fg.green, fg.blue, 0.2)
                cr.fill_preserve()
            cr.set_source_rgba(fg.red, fg.green, fg.blue, 0.9 if selected else 0.6)
            cr.stroke()
            layout = area.create_pango_layout(slot.name)
            layout.set_font_description(_SMALL_FONT)
            tw, th = layout.get_pixel_size()
            cr.move_to(x - tw / 2, y - th / 2)
            if selected and found:
                cr.set_source_rgba(1, 1, 1, 1)
            PangoCairo.show_layout(cr, layout)
        return False

    def _hit(self, x, y):
        w, h = self._area.get_allocated_width(), self._area.get_allocated_height()
        for slot, sx, sy in self._positions(w, h):
            if (x - sx) ** 2 + (y - sy) ** 2 <= (_RADIUS + 3) ** 2:
                return slot
        return None

    def _clicked(self, _area, event):
        slot = self._hit(event.x, event.y)
        if slot is not None:
            self._slot = slot.index
            self._refresh()
        return True

    def _tooltip(self, _area, x, y, _keyboard, tooltip):
        slot = self._hit(x, y)
        table = self._table()
        if slot is None or table is None:
            return False
        tooltip.set_text(f"{slot.name} · {_(slot.description)}: {oa.describe(table[slot.index])}")
        return True
