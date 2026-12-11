"""Start-up cost: deferred desktop icon theme and lazily imported heavy modules."""

import subprocess
import sys
import unittest
from unittest.mock import MagicMock

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gtk

from zashterminal.utils import icons


class FakeSettings:
    def __init__(self, theme):
        self.theme = theme

    def get_property(self, name):
        assert name == "gtk-icon-theme-name"
        return self.theme

    def set_property(self, name, value):
        assert name == "gtk-icon-theme-name"
        self.theme = value


class DeferSystemIconThemeTests(unittest.TestCase):
    def setUp(self):
        icons._system_icon_theme_name = None
        icons._system_icon_theme = None

    tearDown = setUp

    def test_heavy_desktop_theme_is_swapped_for_the_light_one_and_remembered(self):
        settings = FakeSettings("Papirus-Dark")
        self.assertTrue(icons.defer_system_icon_theme(settings))
        self.assertEqual(settings.theme, icons.LIGHT_ICON_THEME)
        self.assertEqual(icons._system_icon_theme_name, "Papirus-Dark")

    def test_light_or_unknown_theme_is_left_alone(self):
        for theme in (icons.LIGHT_ICON_THEME, "", None):
            settings = FakeSettings(theme)
            self.assertFalse(icons.defer_system_icon_theme(settings))
            self.assertEqual(settings.theme, theme)
            self.assertIsNone(icons._system_icon_theme_name)
        self.assertFalse(icons.defer_system_icon_theme(None))

    def test_system_icons_strategy_gets_the_desktop_theme_back(self):
        settings = FakeSettings("Papirus-Dark")
        icons.defer_system_icon_theme(settings)
        icons.restore_system_icon_theme(settings)
        self.assertEqual(settings.theme, "Papirus-Dark")
        self.assertIsNone(icons._system_icon_theme_name)
        icons.restore_system_icon_theme(settings)  # nothing remembered: no-op
        self.assertEqual(settings.theme, "Papirus-Dark")

    def test_without_a_deferred_theme_images_use_gtk_normally(self):
        image = MagicMock()
        icons.set_image_from_system_icon(image, "text-x-python")
        image.set_from_icon_name.assert_called_once_with("text-x-python")

    def test_deferred_theme_icons_come_from_a_separate_theme_instance(self):
        icons._system_icon_theme_name = "Adwaita"
        image = MagicMock()
        image.get_pixel_size.return_value = 0
        image.get_scale_factor.return_value = 1
        icons.set_image_from_system_icon(image, "text-x-generic")
        image.set_from_icon_name.assert_not_called()
        image.set_from_paintable.assert_called_once()
        first_theme = icons._system_icon_theme
        self.assertIsInstance(first_theme, Gtk.IconTheme)
        icons.set_image_from_system_icon(image, "folder")
        self.assertIs(icons._system_icon_theme, first_theme)  # loaded once


class LazyImportTests(unittest.TestCase):
    """The heavy third-party modules must not load at import time."""

    def imported_after(self, code):
        script = (
            "import sys\n" + code + "\n"
            "print(','.join(m for m in ('requests','Cryptodome') if m in sys.modules))"
        )
        out = subprocess.run(
            [sys.executable, "-c", script], capture_output=True, text=True,
            env={**__import__("os").environ, "PYTHONPATH": "src"},
        )
        self.assertEqual(out.returncode, 0, out.stderr)
        return out.stdout.strip()

    def test_updater_does_not_import_requests_at_load(self):
        self.assertEqual(self.imported_after("import zashterminal.utils.updater"), "")

    def test_session_operations_do_not_import_cryptodome_at_load(self):
        self.assertEqual(self.imported_after("import zashterminal.sessions.operations"), "")

    def test_updater_helper_still_returns_requests(self):
        from zashterminal.utils.updater import _http

        self.assertTrue(hasattr(_http(), "get"))


if __name__ == "__main__":
    unittest.main()
