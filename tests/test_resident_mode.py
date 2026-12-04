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


class InstanceClientUnitTests(unittest.TestCase):
    """Cover the client without a session bus."""

    def test_is_instance_running_reads_the_name_owner_reply(self):
        from unittest.mock import patch

        for owned in (True, False):
            bus = MagicMock()
            bus.call_sync.return_value.unpack.return_value = (owned,)
            with patch(
                "zashterminal.utils.instance_client.Gio.bus_get_sync", return_value=bus
            ):
                self.assertEqual(is_instance_running("org.example.App"), owned)

    def test_is_instance_running_is_false_without_a_bus(self):
        from unittest.mock import patch

        from gi.repository import GLib

        with patch(
            "zashterminal.utils.instance_client.Gio.bus_get_sync",
            side_effect=GLib.Error("no bus"),
        ):
            self.assertFalse(is_instance_running("org.example.App"))

    def test_nothing_is_forwarded_when_no_instance_is_running(self):
        from unittest.mock import patch

        with patch(
            "zashterminal.utils.instance_client.is_instance_running", return_value=False
        ):
            self.assertIsNone(forward_to_running_instance("org.example.App", ["z"]))

    def _forward(self, *, register=True, remote=True, register_error=None):
        from unittest.mock import patch

        from zashterminal.utils import instance_client as ic

        with patch.object(ic, "is_instance_running", return_value=True), patch.object(
            ic._ForwardingApplication, "register", side_effect=register_error,
            return_value=register,
        ), patch.object(
            ic._ForwardingApplication, "get_is_remote", return_value=remote
        ), patch.object(ic._ForwardingApplication, "run", return_value=7) as run:
            return forward_to_running_instance("org.example.App", ["z", "-w", "/x"]), run

    def test_remote_instance_gets_the_arguments_and_its_status_is_returned(self):
        status, run = self._forward()
        self.assertEqual(status, 7)
        run.assert_called_once_with(["z", "-w", "/x"])

    def test_becoming_primary_by_race_falls_back_to_a_normal_start(self):
        status, run = self._forward(remote=False)
        self.assertIsNone(status)
        run.assert_not_called()

    def test_failed_registration_falls_back_to_a_normal_start(self):
        from gi.repository import GLib

        status, _run = self._forward(register_error=GLib.Error("boom"))
        self.assertIsNone(status)

    def _platform_data(self, env, app_id, clear=False):
        from unittest.mock import patch

        from gi.repository import GLib

        from zashterminal.utils.instance_client import _ForwardingApplication

        builder = GLib.VariantBuilder.new(GLib.VariantType.new("a{sv}"))
        with patch.dict(os.environ, env, clear=clear):
            _ForwardingApplication.do_add_platform_data(
                _ForwardingApplication(application_id=app_id), builder
            )
        return builder.end().unpack()

    def test_activation_token_is_passed_to_the_running_instance(self):
        data = self._platform_data(
            {"XDG_ACTIVATION_TOKEN": "tok", "DESKTOP_STARTUP_ID": "sid"},
            "org.example.Tok",
        )
        self.assertEqual(data["activation-token"], "tok")
        self.assertEqual(data["desktop-startup-id"], "sid")

    def test_without_token_nothing_extra_is_sent(self):
        env = {
            k: v
            for k, v in os.environ.items()
            if k not in ("XDG_ACTIVATION_TOKEN", "DESKTOP_STARTUP_ID")
        }
        data = self._platform_data(env, "org.example.NoTok", clear=True)
        self.assertNotIn("activation-token", data)
        self.assertNotIn("desktop-startup-id", data)

    def test_a_late_primary_application_rejects_the_command_line(self):
        from zashterminal.utils.instance_client import _ForwardingApplication

        app = _ForwardingApplication(application_id="org.example.Late")
        self.assertEqual(app.do_command_line(MagicMock()), 1)
