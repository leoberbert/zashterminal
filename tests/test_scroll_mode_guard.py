"""The wheel goes to applications that enabled mouse tracking."""

import unittest
from unittest.mock import MagicMock

import gi

gi.require_version("Gdk", "4.0")
gi.require_version("Gtk", "4.0")
from gi.repository import Gdk, Gtk

from zashterminal.terminal.scroll_mode_guard import ScrollModeGuard


def tracking(*chunks: bytes) -> bool:
    guard = ScrollModeGuard()
    for chunk in chunks:
        guard.feed(chunk)
    return guard.mouse_tracking


class ScrollModeGuardTests(unittest.TestCase):
    def test_each_mouse_mode_enables_and_disables_tracking(self):
        for mode in (9, 1000, 1001, 1002, 1003):
            on = b"\x1b[?%dh" % mode
            off = b"\x1b[?%dl" % mode
            self.assertTrue(tracking(on), mode)
            self.assertFalse(tracking(on, off), mode)

    def test_other_private_modes_do_not_enable_tracking(self):
        # alternate screen, bracketed paste, SGR encoding (1006) alone
        self.assertFalse(tracking(b"\x1b[?1049h\x1b[?2004h\x1b[?1006h"))

    def test_combined_parameters(self):
        self.assertTrue(tracking(b"\x1b[?1000;1006h"))
        self.assertFalse(tracking(b"\x1b[?1000;1006h\x1b[?1000;1006l"))

    def test_tracking_survives_while_another_mode_stays_on(self):
        self.assertTrue(tracking(b"\x1b[?1000h\x1b[?1002h\x1b[?1000l"))

    def test_leaving_alternate_screen_does_not_clear_tracking(self):
        self.assertTrue(tracking(b"\x1b[?1000h\x1b[?1049l"))

    def test_text_around_sequences_is_ignored(self):
        self.assertTrue(tracking(b"hello \x1b[31mred\x1b[0m \x1b[?1000h world"))

    def test_ris_and_decstr_turn_tracking_off(self):
        self.assertFalse(tracking(b"\x1b[?1003h\x1bc"))
        self.assertFalse(tracking(b"\x1b[?1003h\x1b[!p"))

    def test_state_persists_across_chunks_and_reset_clears_it(self):
        guard = ScrollModeGuard()
        guard.feed(b"\x1b[?1002h")
        guard.feed(b"plain output")
        self.assertTrue(guard.mouse_tracking)
        guard.reset()
        self.assertFalse(guard.mouse_tracking)

    def test_guard_is_per_terminal_and_reused(self):
        class Widget:
            pass

        a, b = Widget(), Widget()
        ScrollModeGuard.for_terminal(a).feed(b"\x1b[?1000h")
        first = ScrollModeGuard.for_terminal(a)
        again = ScrollModeGuard.for_terminal(a)
        self.assertIs(first, again)
        self.assertTrue(again.mouse_tracking)
        self.assertFalse(ScrollModeGuard.for_terminal(b).mouse_tracking)


class WheelProbeTests(unittest.TestCase):
    """wheel_reaches_application() with a stand-in terminal (no widgets)."""

    class Term:
        def __init__(self, cursor=None, error=None):
            self._cursor, self._error = cursor, error

        def get_cursor(self):
            if self._error:
                raise self._error
            return self._cursor

    @staticmethod
    def cursor(name):
        cursor = MagicMock()
        cursor.get_name.return_value = name
        return cursor

    def test_default_arrow_means_the_app_tracks_the_mouse(self):
        term = self.Term(self.cursor("default"))
        self.assertTrue(ScrollModeGuard.wheel_reaches_application(term))

    def test_text_cursor_or_none_do_not(self):
        for cursor in (self.cursor("text"), self.cursor("none"), None):
            self.assertFalse(
                ScrollModeGuard.wheel_reaches_application(self.Term(cursor))
            )

    def test_a_failing_probe_counts_as_not_tracking(self):
        term = self.Term(error=RuntimeError("widget gone"))
        self.assertFalse(ScrollModeGuard.wheel_reaches_application(term))

    def test_the_guard_wins_over_the_cursor(self):
        term = self.Term(self.cursor("text"))
        ScrollModeGuard.for_terminal(term).feed(b"\x1b[?1002h")
        self.assertTrue(ScrollModeGuard.wheel_reaches_application(term))


class TerminalScrollRoutingTests(unittest.TestCase):
    """TabManager._on_terminal_scroll: wheel for the app vs. for history."""

    def _scroll(self, *, tracking_on, upper, page=20, cursor_name=None):
        from zashterminal.terminal.tabs import TabManager

        adjustment = MagicMock()
        adjustment.get_upper.return_value = upper
        adjustment.get_page_size.return_value = page
        adjustment.get_value.return_value = 0
        adjustment.get_step_increment.return_value = 1
        scrolled = MagicMock(spec=Gtk.ScrolledWindow)
        scrolled.get_vadjustment.return_value = adjustment
        class FakeTerminal:  # a MagicMock would fake any guard attribute
            cursor_name = None

            def get_parent(self):
                return scrolled

            def get_cursor(self):
                if self.cursor_name is None:
                    return None
                cursor = MagicMock()
                cursor.get_name.return_value = self.cursor_name
                return cursor

        terminal = FakeTerminal()
        terminal.cursor_name = cursor_name
        controller = MagicMock()
        controller.get_widget.return_value = terminal
        controller.get_current_event.return_value = None
        guard = ScrollModeGuard.for_terminal(terminal)
        if tracking_on:
            guard.feed(b"\x1b[?1000h")
        manager = MagicMock()
        manager.terminal_manager.settings_manager.get.return_value = 30.0
        result = TabManager._on_terminal_scroll(manager, controller, 0, 1)
        return result, adjustment, Gdk.EVENT_PROPAGATE, Gdk.EVENT_STOP

    def test_mouse_tracking_app_receives_the_wheel_despite_history(self):
        result, adjustment, propagate, _ = self._scroll(tracking_on=True, upper=500)
        self.assertEqual(result, propagate)
        adjustment.set_value.assert_not_called()

    def test_vte_default_arrow_cursor_means_tracking_without_a_guard_tap(self):
        result, adjustment, propagate, _ = self._scroll(
            tracking_on=False, upper=500, cursor_name="default"
        )
        self.assertEqual(result, propagate)
        adjustment.set_value.assert_not_called()

    def test_text_cursor_or_hidden_pointer_keeps_scrollback_scrolling(self):
        for name in ("text", "none", None):
            result, adjustment, _, stop = self._scroll(
                tracking_on=False, upper=500, cursor_name=name
            )
            self.assertEqual(result, stop, name)

    def test_no_history_leaves_the_wheel_to_vte(self):
        result, adjustment, propagate, _ = self._scroll(tracking_on=False, upper=20)
        self.assertEqual(result, propagate)
        adjustment.set_value.assert_not_called()

    def test_history_without_tracking_scrolls_the_scrollback(self):
        result, adjustment, _, stop = self._scroll(tracking_on=False, upper=500)
        self.assertEqual(result, stop)
        adjustment.set_value.assert_called_once()


class InstalledVteTests(unittest.TestCase):
    """The cursor probe must agree with the installed VTE."""

    def test_vte_switches_cursor_with_mouse_tracking(self):
        gi.require_version("Vte", "3.91")
        from gi.repository import GLib, Vte

        if Gdk.Display.get_default() is None:
            self.skipTest("needs a display")
        app = Gtk.Application(application_id="org.leoberbert.zashterminal.scrolltest")
        seen = {}

        def activate(application):
            window = Gtk.ApplicationWindow(application=application)
            term = Vte.Terminal()
            window.set_child(term)
            window.present()

            def probe(data, key, nxt):
                # VTE parses fed data on the main loop: let it run, then read.
                def run():
                    if data:
                        term.feed(data)

                    def read():
                        seen[key] = ScrollModeGuard.wheel_reaches_application(term)
                        nxt() if nxt else application.quit()
                        return False

                    GLib.timeout_add(150, read)
                    return False

                return run

            def stage3():
                GLib.idle_add(probe(b"\x1b[?1000l", "off", None))

            def stage2():
                GLib.idle_add(probe(b"\x1b[?1000h", "on", stage3))

            GLib.timeout_add(300, probe(None, "start", stage2))

        app.connect("activate", activate)
        app.run([])
        self.assertEqual(seen, {"start": False, "on": True, "off": False})


if __name__ == "__main__":
    unittest.main()
