"""The first window is shown at once; its interface is built right after."""

import unittest
from unittest.mock import MagicMock

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Gdk, Gtk

from zashterminal.ui.boot_surface import (
    BOOT_SURFACE_CLASS,
    boot_surface_css,
    make_boot_surface,
)
from zashterminal.window import ZashTerminalWindow

SCHEME = {"background": "#0a0a19"}
_HAS_DISPLAY = Gdk.Display.get_default() is not None


class BootSurfaceTests(unittest.TestCase):
    def test_opaque_terminal_gives_the_plain_background(self):
        css = boot_surface_css(SCHEME, 0)
        self.assertIn("#0a0a19", css)
        self.assertNotIn("color-mix", css)
        self.assertIn(BOOT_SURFACE_CLASS, css)

    def test_transparency_is_applied_like_the_terminal(self):
        self.assertIn("color-mix(in srgb, #0a0a19 70.0%, transparent)", boot_surface_css(SCHEME, 30))

    def test_bad_values_fall_back_to_opaque_black_or_the_scheme(self):
        self.assertNotIn("color-mix", boot_surface_css(SCHEME, "oops"))
        self.assertNotIn("color-mix", boot_surface_css(SCHEME, None))
        self.assertIn("#000000", boot_surface_css({}, 0))
        # out-of-range transparency is clamped, never a negative opacity
        self.assertIn("0.0%", boot_surface_css(SCHEME, 500))

    def test_surface_gets_the_css_and_marker_class_without_a_display(self):
        from unittest import mock

        with mock.patch("zashterminal.ui.boot_surface.Gtk") as gtk:
            surface = make_boot_surface(SCHEME, 30)
        self.assertIs(surface, gtk.Box.return_value)
        surface.add_css_class.assert_called_once_with(BOOT_SURFACE_CLASS)
        css = gtk.CssProvider.return_value.load_from_string.call_args.args[0]
        self.assertIn("color-mix", css)
        surface.get_style_context.return_value.add_provider.assert_called_once()

    @unittest.skipUnless(_HAS_DISPLAY and Gtk.init_check(), "needs a display")
    def test_surface_is_a_widget_with_the_marker_class(self):
        # Creating widgets without a display crashes GTK (segfault), so skip.
        surface = make_boot_surface(SCHEME, 10)
        self.assertIsInstance(surface, Gtk.Widget)
        self.assertTrue(surface.has_css_class(BOOT_SURFACE_CLASS))


def fake_window():
    """A stand-in carrying only what the start-up bookkeeping touches."""
    window = MagicMock()
    window._ui_ready = False
    window._init_cancelled = False
    window._ready_callbacks = []
    window._cleanup_performed = False
    return window


class WhenReadyTests(unittest.TestCase):
    def test_runs_immediately_once_the_interface_exists(self):
        window = fake_window()
        window._ui_ready = True
        calls = []
        ZashTerminalWindow.when_ready(window, lambda: calls.append(1))
        self.assertEqual(calls, [1])

    def test_is_queued_until_the_interface_is_built(self):
        window = fake_window()
        calls = []
        ZashTerminalWindow.when_ready(window, lambda: calls.append("a"))
        ZashTerminalWindow.when_ready(window, lambda: calls.append("b"))
        self.assertEqual(calls, [])
        ZashTerminalWindow._run_ready_callbacks(window)
        self.assertEqual(calls, ["a", "b"])
        self.assertEqual(window._ready_callbacks, [])

    def test_a_failing_queued_action_does_not_stop_the_others(self):
        window = fake_window()
        calls = []
        window._ready_callbacks = [lambda: 1 / 0, lambda: calls.append("ok")]
        ZashTerminalWindow._run_ready_callbacks(window)
        self.assertEqual(calls, ["ok"])
        window.logger.error.assert_called_once()


class CancelledStartTests(unittest.TestCase):
    def test_a_window_closed_before_its_interface_is_never_built(self):
        window = fake_window()
        ZashTerminalWindow._cancel_init(window)
        ZashTerminalWindow._complete_init(window)
        window._create_managers_and_ui.assert_not_called()

    def test_cleanup_before_the_interface_exists_is_a_safe_no_op(self):
        window = fake_window()
        ZashTerminalWindow._perform_cleanup(window)  # terminal_manager is absent
        self.assertTrue(window._init_cancelled)
        window.terminal_manager.cleanup_all_terminals.assert_not_called()


class FirstPaintTriggerTests(unittest.TestCase):
    """The interface is built after the boot surface was painted, or on a timeout."""

    def setUp(self):
        from unittest import mock

        self.mock = mock
        self.window = fake_window()
        self.window.FIRST_PAINT_TIMEOUT_MS = 600
        self.clock = MagicMock()
        self.window.get_frame_clock.return_value = self.clock
        patcher = mock.patch("zashterminal.window.GLib")
        self.glib = patcher.start()
        self.addCleanup(patcher.stop)
        self.glib.SOURCE_REMOVE = False
        ZashTerminalWindow._complete_init_after_first_paint(self.window)
        self.on_map = self.window.connect.call_args.args[1]
        self.timeout_go = self.glib.timeout_add.call_args.args[1]

    def after_paint_handler(self):
        self.on_map()
        return self.clock.connect.call_args.args[1]

    def test_nothing_is_built_before_the_first_frame_is_painted(self):
        self.glib.idle_add.assert_not_called()
        self.assertEqual(self.glib.timeout_add.call_args.args[0], 600)

    def test_first_paint_schedules_the_build_once_and_disconnects(self):
        go = self.after_paint_handler()
        go()
        go()  # later frames, and the timeout, must not build twice
        self.timeout_go()
        self.glib.idle_add.assert_called_once_with(self.window._complete_init)
        self.clock.disconnect.assert_called_once()

    def test_timeout_builds_when_no_frame_is_ever_painted(self):
        self.timeout_go()
        self.glib.idle_add.assert_called_once_with(self.window._complete_init)

    def test_a_window_without_a_frame_clock_waits_for_the_timeout(self):
        self.window.get_frame_clock.return_value = None
        self.on_map()
        self.clock.connect.assert_not_called()
        self.timeout_go()
        self.glib.idle_add.assert_called_once()


class CatchUpTests(unittest.TestCase):
    def window(self, realized, mapped, detached=False):
        window = fake_window()
        window._is_for_detached_tab = detached
        window.get_realized.return_value = realized
        window.get_mapped.return_value = mapped
        return window

    def test_handlers_missed_while_the_surface_was_shown_are_replayed(self):
        window = self.window(True, True)
        ZashTerminalWindow._catch_up_on_window_state(window)
        window.apply_background_blur.assert_called_once()
        window._claim_niri_server_decorations.assert_called_once()
        window._on_window_mapped.assert_called_once_with(window)

    def test_nothing_is_replayed_for_a_window_not_shown_yet(self):
        window = self.window(False, False)
        ZashTerminalWindow._catch_up_on_window_state(window)
        window.apply_background_blur.assert_not_called()
        window._on_window_mapped.assert_not_called()

    def test_detached_tab_windows_are_left_alone(self):
        window = self.window(True, True, detached=True)
        ZashTerminalWindow._catch_up_on_window_state(window)
        window._on_window_mapped.assert_not_called()


class AppDeferralTests(unittest.TestCase):
    def test_only_the_first_window_defers_its_interface(self):
        from zashterminal.app import ZashTerminalApp

        app = MagicMock()
        app.get_windows.return_value = []
        app.settings_manager.get.return_value = "new_tab"
        ZashTerminalApp._process_and_execute_args(app, ["zashterminal"], None)
        self.assertTrue(app.create_new_window.call_args.kwargs["defer_ui"])

        app = MagicMock()
        app.get_windows.return_value = [MagicMock()]
        app.settings_manager.get.return_value = "new_window"
        ZashTerminalApp._process_and_execute_args(app, ["zashterminal"], None)
        self.assertFalse(app.create_new_window.call_args.kwargs["defer_ui"])

    def test_a_new_tab_waits_for_a_window_that_is_still_building(self):
        from zashterminal.app import ZashTerminalApp

        app = MagicMock()
        window = MagicMock()
        app.get_windows.return_value = [window]
        app.settings_manager.get.return_value = "new_tab"
        app._normalize_working_directory_arg = lambda path: path
        ZashTerminalApp._process_and_execute_args(app, ["zashterminal", "-w", "/tmp"], None)
        window.create_local_tab.assert_not_called()
        window.when_ready.call_args.args[0]()
        window.create_local_tab.assert_called_once_with("/tmp")


if __name__ == "__main__":
    unittest.main()
