"""Resident mode: --background, staying alive without windows, fast forwarding."""

import os
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
import uuid
from unittest.mock import MagicMock

from zashterminal.utils.cli_args import parse_launch_cli_args
from zashterminal.utils.instance_client import (
    forward_to_running_instance,
    is_instance_running,
)

_PRIMARY = textwrap.dedent(
    """
    import sys
    from gi.repository import Gio, GLib
    app_id, out = sys.argv[1], sys.argv[2]
    app = Gio.Application(application_id=app_id,
                          flags=Gio.ApplicationFlags.HANDLES_COMMAND_LINE)
    def on_cmd(app, cl):
        with open(out, "w") as f:
            f.write("\\n".join(cl.get_arguments()) + "\\n" + (cl.get_cwd() or ""))
        GLib.timeout_add(200, app.quit)
        return 0
    app.connect("command-line", on_cmd)
    app.hold()
    print("ready", flush=True)
    app.run([])
    """
)


class BackgroundFlagTests(unittest.TestCase):
    def test_background_flag_is_parsed(self):
        self.assertTrue(parse_launch_cli_args(["zashterminal", "--background"])["background"])

    def test_normal_launch_is_not_background(self):
        self.assertFalse(parse_launch_cli_args(["zashterminal", "-w", "/tmp"])["background"])


class ResidentHoldTests(unittest.TestCase):
    def _app(self, resident_setting, background):
        from zashterminal.app import ZashTerminalApp

        app = MagicMock()
        app._resident_held = False
        app._background_requested = background
        app.settings_manager.get.side_effect = lambda key, default=None: (
            resident_setting if key == "resident_mode" else default
        )
        return ZashTerminalApp, app

    def test_nothing_requested_does_not_hold(self):
        cls, app = self._app(False, False)
        cls._update_resident_hold(app)
        app.hold.assert_not_called()

    def test_setting_or_background_holds_once(self):
        for setting, background in ((True, False), (False, True), (True, True)):
            cls, app = self._app(setting, background)
            cls._update_resident_hold(app)
            cls._update_resident_hold(app)
            app.hold.assert_called_once_with()
            self.assertTrue(app._resident_held)

    def test_turning_the_setting_off_releases(self):
        cls, app = self._app(True, False)
        cls._update_resident_hold(app)
        app.settings_manager.get.side_effect = lambda key, default=None: False
        cls._update_resident_hold(app)
        app.release.assert_called_once_with()
        self.assertFalse(app._resident_held)

    def test_background_keeps_holding_when_the_setting_is_off(self):
        cls, app = self._app(False, True)
        cls._update_resident_hold(app)
        app.settings_manager.get.side_effect = lambda key, default=None: False
        cls._update_resident_hold(app)
        app.release.assert_not_called()


class ForwardingTests(unittest.TestCase):
    def setUp(self):
        self.app_id = f"org.leoberbert.zashterminal.test{uuid.uuid4().hex[:8]}"

    def test_no_running_instance_means_start_normally(self):
        if not os.environ.get("DBUS_SESSION_BUS_ADDRESS"):
            self.skipTest("needs a session bus")
        self.assertFalse(is_instance_running(self.app_id))
        self.assertIsNone(forward_to_running_instance(self.app_id, ["zashterminal"]))

    def test_command_line_reaches_the_running_instance(self):
        if not os.environ.get("DBUS_SESSION_BUS_ADDRESS"):
            self.skipTest("needs a session bus")
        with tempfile.TemporaryDirectory() as tmp:
            out = os.path.join(tmp, "args")
            primary = subprocess.Popen(
                [sys.executable, "-c", _PRIMARY, self.app_id, out],
                stdout=subprocess.PIPE,
                text=True,
            )
            try:
                self.assertEqual(primary.stdout.readline().strip(), "ready")
                deadline = time.time() + 5
                while not is_instance_running(self.app_id) and time.time() < deadline:
                    time.sleep(0.05)
                status = forward_to_running_instance(
                    self.app_id, ["zashterminal", "--ssh", "me@host"]
                )
                self.assertEqual(status, 0)
                with open(out) as handle:
                    lines = handle.read().split("\n")
                self.assertEqual(lines[:3], ["zashterminal", "--ssh", "me@host"])
                self.assertEqual(lines[3], os.getcwd())
            finally:
                primary.terminate()
                primary.wait(5)


if __name__ == "__main__":
    unittest.main()
