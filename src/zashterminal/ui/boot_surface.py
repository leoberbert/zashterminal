# zashterminal/ui/boot_surface.py

"""The blank terminal-coloured surface shown while the window UI is built.

The first window is presented straight away with this surface and the real
interface (header, tabs, panels, terminal) is assembled right after, so the user
sees the terminal appear immediately instead of waiting for the whole UI.
"""

from typing import Any, Mapping

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gtk

BOOT_SURFACE_CLASS = "zash-boot-surface"


def boot_surface_css(scheme: Mapping[str, Any], transparency: float = 0) -> str:
    """CSS painting the surface like the terminal background (with its opacity)."""
    background = scheme.get("background") or "#000000"
    try:
        alpha = 1.0 - max(0.0, min(100.0, float(transparency))) / 100.0
    except (TypeError, ValueError):
        alpha = 1.0
    if alpha >= 1.0:
        color = background
    else:
        color = f"color-mix(in srgb, {background} {alpha * 100:.1f}%, transparent)"
    return f".{BOOT_SURFACE_CLASS} {{ background-color: {color}; }}"


def make_boot_surface(scheme: Mapping[str, Any], transparency: float = 0) -> Gtk.Widget:
    """A widget filled like the terminal, to use as the window content."""
    surface = Gtk.Box()
    surface.add_css_class(BOOT_SURFACE_CLASS)
    provider = Gtk.CssProvider()
    provider.load_from_string(boot_surface_css(scheme, transparency))
    surface.get_style_context().add_provider(
        provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
    )
    return surface
