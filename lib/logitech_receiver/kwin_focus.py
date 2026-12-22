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

"""Active window tracking on KDE Plasma (KWin, X11 or Wayland) for the Process rule condition.

Wayland does not let ordinary programs ask which window has focus.  KWin scripts can see
it, so Solaar loads a small KWin script that reports each focus change back to Solaar
over D-Bus.  Nothing needs to be installed: the script is loaded at runtime and unloaded
when Solaar exits.
"""

import atexit
import logging
import os
import tempfile

import psutil

logger = logging.getLogger(__name__)

BUS_NAME = "io.github.pwr_solaar.solaar.KWinFocus"
OBJECT_PATH = "/io/github/pwr_solaar/solaar/KWinFocus"
INTERFACE = "io.github.pwr_solaar.solaar.KWinFocus"
PLUGIN_NAME = "solaar-focus"

SCRIPT = f"""
function report(w) {{
    if (!w) {{
        callDBus("{BUS_NAME}", "{OBJECT_PATH}", "{INTERFACE}", "Focus", "", "", "", "0");
        return;
    }}
    callDBus("{BUS_NAME}", "{OBJECT_PATH}", "{INTERFACE}", "Focus",
             String(w.resourceClass || ""), String(w.resourceName || ""), "", String(w.pid || 0));
}}
workspace.windowActivated.connect(report);
report(workspace.activeWindow);
"""

_state = None  # None: not tried yet, False: unavailable, True: running
_focus = None  # (resource class, resource name, pid) of the active window
_service = None
_script_path = None
_owner = False  # True once this process holds the bus name, so the KWin script is ours to unload


def is_kde():
    return "KDE" in os.getenv("XDG_CURRENT_DESKTOP", "").upper().split(":")


def setup():
    """Start tracking the active window.  Returns True if it is available."""
    global _state, _service, _script_path, _owner
    if _state is not None:
        return _state
    _state = False
    if not is_kde():
        return False
    try:
        import dbus
        import dbus.service

        from dbus.mainloop.glib import DBusGMainLoop

        DBusGMainLoop(set_as_default=True)
        bus = dbus.SessionBus()

        class FocusService(dbus.service.Object):
            @dbus.service.method(INTERFACE, in_signature="ssss", out_signature="")
            def Focus(self, resource_class, resource_name, caption, pid):
                global _focus
                # the caption (window title) is not kept: it can hold private text and rules do not use it
                _focus = (str(resource_class), str(resource_name), int(pid or 0))
                if logger.isEnabledFor(logging.DEBUG):
                    logger.debug("KWin active window: %s %s", resource_class, resource_name)

        try:
            name = dbus.service.BusName(BUS_NAME, bus, do_not_queue=True)
        except dbus.exceptions.NameExistsException:
            # another Solaar (usually the running app, when this is the command line) already tracks it
            logger.info("active window is already tracked by another Solaar process")
            return False
        _owner = True
        _service = (name, FocusService(bus, OBJECT_PATH))

        fd, _script_path = tempfile.mkstemp(prefix="solaar-kwin-", suffix=".js")
        with os.fdopen(fd, "w") as f:
            f.write(SCRIPT)

        scripting = dbus.Interface(bus.get_object("org.kde.KWin", "/Scripting", introspect=False), "org.kde.kwin.Scripting")
        if scripting.isScriptLoaded(PLUGIN_NAME):
            scripting.unloadScript(PLUGIN_NAME)
        script_id = int(scripting.loadScript(_script_path, PLUGIN_NAME))
        if script_id < 0:
            raise RuntimeError("KWin refused to load the focus script")
        script = bus.get_object("org.kde.KWin", f"/Scripting/Script{script_id}", introspect=False)
        try:
            dbus.Interface(script, "org.kde.kwin.Script").run()
        except dbus.exceptions.DBusException:  # older KWin
            scripting.start()
        atexit.register(teardown)
        _state = True
        logger.info("tracking the active window through a KWin script")
    except Exception as e:
        logger.warning("cannot track the active window in KDE: %s", e)
        teardown()
    return _state


def teardown():
    global _state, _script_path, _owner
    if not _owner:  # never unload a script that another Solaar process loaded
        return
    _owner = False
    try:
        import dbus

        bus = dbus.SessionBus()
        scripting = dbus.Interface(bus.get_object("org.kde.KWin", "/Scripting", introspect=False), "org.kde.kwin.Scripting")
        if scripting.isScriptLoaded(PLUGIN_NAME):
            scripting.unloadScript(PLUGIN_NAME)
    except Exception:
        pass
    if _script_path:
        try:
            os.unlink(_script_path)
        except OSError:
            pass
        _script_path = None
    if _state:
        _state = False


def focus_prog():
    """(resource class, resource name, process name) of the active window, like the X11 version."""
    if not setup() or not _focus:
        return None
    resource_class, resource_name, pid = _focus
    try:
        name = psutil.Process(pid).name() if pid else ""
    except Exception:
        name = ""
    result = tuple(s for s in (resource_class, resource_name, name) if s)
    return result or None
