"""External launches go through the display's app launch context."""

import unittest
from unittest.mock import MagicMock, patch

from gi.repository import GLib

from zashterminal.utils import launcher


class LauncherTests(unittest.TestCase):
    def test_uri_is_launched_with_the_display_launch_context(self):
        ctx = object()
        with patch.object(launcher, "app_launch_context", return_value=ctx), patch(
            "zashterminal.utils.launcher.Gio.AppInfo.launch_default_for_uri",
            return_value=True,
        ) as launch:
            self.assertTrue(launcher.launch_uri("https://example.com"))
        launch.assert_called_once_with("https://example.com", ctx)

    def test_failed_launch_returns_false_instead_of_raising(self):
        with patch.object(launcher, "app_launch_context", return_value=None), patch(
            "zashterminal.utils.launcher.Gio.AppInfo.launch_default_for_uri",
            side_effect=GLib.Error("no handler"),
        ):
            self.assertFalse(launcher.launch_uri("foo://bar"))

    def test_path_is_opened_as_a_file_uri(self):
        with patch.object(launcher, "launch_uri", return_value=True) as launch:
            self.assertTrue(launcher.launch_path("/tmp/a b.txt"))
        launch.assert_called_once_with("file:///tmp/a%20b.txt")

    def test_app_launch_passes_files_and_context(self):
        ctx = object()
        app = MagicMock()
        app.launch.return_value = True
        with patch.object(launcher, "app_launch_context", return_value=ctx):
            self.assertTrue(launcher.launch_app(app, ("f1", "f2")))
        app.launch.assert_called_once_with(["f1", "f2"], ctx)

    def test_app_launch_failure_returns_false(self):
        app = MagicMock()
        app.launch.side_effect = GLib.Error("boom")
        self.assertFalse(launcher.launch_app(app, []))


class HyperlinkTests(unittest.TestCase):
    def _open(self, uri):
        from zashterminal.terminal.manager_urls import TerminalUrlMixin

        mixin = MagicMock()
        with patch(
            "zashterminal.terminal.manager_urls.launch_uri", return_value=True
        ) as launch:
            result = TerminalUrlMixin._open_hyperlink(mixin, uri)
        return result, launch

    def test_bare_email_gets_mailto_scheme(self):
        result, launch = self._open("me@example.com")
        self.assertTrue(result)
        launch.assert_called_once_with("mailto:me@example.com")

    def test_https_link_is_launched_unchanged(self):
        result, launch = self._open("  https://example.com/x  ")
        self.assertTrue(result)
        launch.assert_called_once_with("https://example.com/x")

    def test_uri_without_scheme_is_rejected(self):
        result, launch = self._open("example.com/path")
        self.assertFalse(result)
        launch.assert_not_called()


if __name__ == "__main__":
    unittest.main()
