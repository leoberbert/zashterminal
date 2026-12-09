# zashterminal/utils/launcher.py

"""Open links and files through the display's app launch context.

On Wayland the launch context carries an activation token, so the browser or
file manager that is started comes to the front instead of opening behind the
terminal. Every launch of an external application goes through this module.
"""

from typing import Iterable, Optional

import gi

gi.require_version("Gdk", "4.0")
from gi.repository import Gdk, Gio, GLib

from .logger import get_logger

logger = get_logger("zashterminal.launcher")


def app_launch_context() -> Optional[Gio.AppLaunchContext]:
    """The default display's launch context, or None without a display."""
    display = Gdk.Display.get_default()
    return display.get_app_launch_context() if display is not None else None


def launch_uri(uri: str) -> bool:
    """Open *uri* with the default handler. Returns False when it cannot be launched."""
    try:
        return bool(Gio.AppInfo.launch_default_for_uri(uri, app_launch_context()))
    except GLib.Error as exc:
        logger.error(f"Failed to open {uri}: {exc.message}")
        return False


def launch_path(path) -> bool:
    """Open a local file or folder with its default application."""
    uri = Gio.File.new_for_path(str(path)).get_uri()
    return launch_uri(uri)


def launch_app(app_info: Gio.AppInfo, files: Iterable[Gio.File]) -> bool:
    """Open *files* with *app_info*. Returns False when it cannot be launched."""
    try:
        return bool(app_info.launch(list(files), app_launch_context()))
    except GLib.Error as exc:
        logger.error(f"Failed to launch {app_info.get_name()}: {exc.message}")
        return False
