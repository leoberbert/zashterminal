# zashterminal/utils/instance_client.py

"""Hand a launch to an already running instance without loading GTK.

A second ``zashterminal`` normally pays for the interpreter, GTK, libadwaita
and the whole application before D-Bus forwards its command line to the first
instance. Forwarding needs only Gio, so this client does it before any of that
is imported; with a resident instance the launch costs a fraction of a second.
"""

import os
import sys
from typing import Optional, Sequence

from gi.repository import Gio, GLib

_DBUS = "org.freedesktop.DBus"


def is_instance_running(app_id: str) -> bool:
    """True when *app_id* currently owns its name on the session bus."""
    try:
        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        reply = bus.call_sync(
            _DBUS,
            "/org/freedesktop/DBus",
            _DBUS,
            "NameHasOwner",
            GLib.Variant("(s)", (app_id,)),
            GLib.VariantType("(b)"),
            Gio.DBusCallFlags.NONE,
            500,
            None,
        )
        return bool(reply.unpack()[0])
    except GLib.Error:
        return False


class _ForwardingApplication(Gio.Application):
    """Plain Gio application that forwards the command line it was given."""

    def do_add_platform_data(self, builder):
        Gio.Application.do_add_platform_data(self, builder)
        # The running GtkApplication reads these to focus the window it shows.
        token = os.environ.get("XDG_ACTIVATION_TOKEN")
        if token:
            builder.add_value(
                GLib.Variant("{sv}", ("activation-token", GLib.Variant("s", token)))
            )
        startup_id = os.environ.get("DESKTOP_STARTUP_ID")
        if startup_id:
            builder.add_value(
                GLib.Variant(
                    "{sv}", ("desktop-startup-id", GLib.Variant("s", startup_id))
                )
            )

    def do_command_line(self, command_line):  # only reached if nobody else is primary
        return 1


def forward_to_running_instance(app_id: str, argv: Sequence[str]) -> Optional[int]:
    """Forward *argv* to the running instance. ``None`` means: start normally."""
    if not is_instance_running(app_id):
        return None
    app = _ForwardingApplication(
        application_id=app_id, flags=Gio.ApplicationFlags.HANDLES_COMMAND_LINE
    )
    try:
        if not app.register(None) or not app.get_is_remote():
            return None
    except GLib.Error:
        return None
    return app.run(list(argv))
