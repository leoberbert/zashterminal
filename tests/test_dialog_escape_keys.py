"""Escape/Ctrl+K handling in dialogs (key controllers, issue #122)."""

from __future__ import annotations

import gc
import os
import unittest
import weakref
from unittest.mock import MagicMock

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, GLib, Gtk

_HAS_DISPLAY = Gdk.Display.get_default() is not None or bool(
    os.environ.get("WAYLAND_DISPLAY") or os.environ.get("DISPLAY")
)
NO_MODS = Gdk.ModifierType(0)


def _pump(iterations: int = 20) -> None:
    ctx = GLib.MainContext.default()
    for _ in range(iterations):
        ctx.iteration(False)


def _key_controller(window: Gtk.Window) -> Gtk.EventControllerKey:
    """The app's bubble-phase key controller (GTK's own one captures)."""
    controllers = [
        c
        for c in window.observe_controllers()
        if isinstance(c, Gtk.EventControllerKey)
        and c.get_propagation_phase() == Gtk.PropagationPhase.BUBBLE
    ]
    assert len(controllers) == 1, f"expected 1 bubble key controller, got {len(controllers)}"
    return controllers[0]


@unittest.skipUnless(_HAS_DISPLAY and Gtk.init_check(), "needs a display")
class CloseOnEscapeTests(unittest.TestCase):
    def setUp(self):
        Adw.init()
        from zashterminal.ui.dialogs.base_dialog import close_on_escape

        self.closed = []
        closed = self.closed

        class Win(Gtk.Window):
            def close(self):
                closed.append(1)

        self.entry = Gtk.SearchEntry()
        self.window = Win()
        self.window.set_child(self.entry)
        close_on_escape(self.window)
        self.window.present()
        _pump()
        self.controller = _key_controller(self.window)

    def tearDown(self):
        self.window.destroy()
        _pump()

    def test_escape_closes_only_without_modifiers(self):
        self.assertTrue(
            self.controller.emit("key-pressed", Gdk.KEY_Escape, 9, NO_MODS)
        )
        self.assertEqual(self.closed, [1])
        self.assertFalse(
            self.controller.emit(
                "key-pressed", Gdk.KEY_Escape, 9, Gdk.ModifierType.CONTROL_MASK
            )
        )
        self.assertEqual(self.closed, [1])

    def test_other_keys_propagate(self):
        self.assertFalse(self.controller.emit("key-pressed", Gdk.KEY_a, 38, NO_MODS))
        self.assertEqual(self.closed, [])

    def test_stop_search_clears_text_then_closes(self):
        self.entry.set_text("x")
        self.entry.emit("stop-search")
        self.assertEqual(self.entry.get_text(), "")
        self.assertEqual(self.closed, [])
        self.entry.emit("stop-search")
        self.assertEqual(self.closed, [1])

    def test_window_is_collected_after_destroy(self):
        ref = weakref.ref(self.window)
        self.window.destroy()
        del self.window, self.controller, self.entry
        for _ in range(5):
            gc.collect()
            _pump(5)
        self.assertIsNone(ref())
        self.window = Gtk.Window()  # keep tearDown valid


class _FakeParent(Adw.Window):
    """Parent exposing the blur API PreferencesDialog reads while building."""

    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)
        if name == "background_blur_strength":
            return 5
        return MagicMock(return_value=False)


@unittest.skipUnless(_HAS_DISPLAY and Gtk.init_check(), "needs a display")
class PreferencesDialogKeyTests(unittest.TestCase):
    def setUp(self):
        Adw.init()
        import tempfile

        self._tmp = tempfile.TemporaryDirectory()
        self._old_xdg = os.environ.get("XDG_CONFIG_HOME")
        os.environ["XDG_CONFIG_HOME"] = self._tmp.name

        from zashterminal.settings.manager import SettingsManager
        from zashterminal.ui.dialogs.preferences_dialog import PreferencesDialog

        self.parent = _FakeParent()
        self.dialog = PreferencesDialog(self.parent, SettingsManager())
        self.closed = []
        self.dialog.close = lambda: self.closed.append(1)
        self.dialog.present()
        _pump()
        self.controller = _key_controller(self.dialog)

    def tearDown(self):
        del self.dialog.close
        self.dialog.destroy()
        self.parent.destroy()
        _pump()
        if self._old_xdg is None:
            os.environ.pop("XDG_CONFIG_HOME", None)
        else:
            os.environ["XDG_CONFIG_HOME"] = self._old_xdg
        self._tmp.cleanup()

    def test_ctrl_k_moves_focus_to_search(self):
        entry = self.dialog.search_entry
        self.dialog.set_focus(None)
        self.assertTrue(
            self.controller.emit(
                "key-pressed", Gdk.KEY_k, 45, Gdk.ModifierType.CONTROL_MASK
            )
        )
        focus = self.dialog.get_focus()
        self.assertIsNotNone(focus)
        self.assertTrue(focus is entry or focus.is_ancestor(entry))

    def test_escape_clears_search_then_closes(self):
        self.dialog.search_entry.set_text("abc")
        self.assertTrue(self.controller.emit("key-pressed", Gdk.KEY_Escape, 9, NO_MODS))
        self.assertEqual(self.dialog.search_entry.get_text(), "")
        self.assertEqual(self.closed, [])
        self.assertTrue(self.controller.emit("key-pressed", Gdk.KEY_Escape, 9, NO_MODS))
        self.assertEqual(self.closed, [1])

    def test_unrelated_keys_and_modified_escape_propagate(self):
        self.assertFalse(self.controller.emit("key-pressed", Gdk.KEY_a, 38, NO_MODS))
        self.assertFalse(
            self.controller.emit(
                "key-pressed", Gdk.KEY_Escape, 9, Gdk.ModifierType.SHIFT_MASK
            )
        )
        self.assertEqual(self.closed, [])


if __name__ == "__main__":
    unittest.main()
