"""Exiting a window's last shell closes that window only, not the application."""

import unittest
from unittest.mock import MagicMock

from zashterminal.window import ZashTerminalWindow


class WindowShellExitTests(unittest.TestCase):
    def _run(self, window_count):
        application = MagicMock()
        open_windows = [MagicMock() for _ in range(window_count)]
        window = open_windows[0]
        window.get_application.return_value = application
        window.destroy.side_effect = lambda: open_windows.remove(window)
        application.quit.side_effect = open_windows.clear
        ZashTerminalWindow._on_quit_application_requested(window)
        return open_windows, application

    def test_other_windows_survive(self):
        remaining, application = self._run(2)
        self.assertEqual(len(remaining), 1)
        application.quit.assert_not_called()

    def test_single_window_is_destroyed(self):
        remaining, application = self._run(1)
        self.assertEqual(remaining, [])
        application.quit.assert_not_called()


if __name__ == "__main__":
    unittest.main()
