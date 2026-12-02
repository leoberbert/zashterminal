"""'Test Connection' button: command construction and result handling.

Run with: PYTHONPATH=src python3 -m unittest tests.test_ssh_connection_test -v
"""

from __future__ import annotations

import subprocess
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from zashterminal.sessions.models import SessionItem
from zashterminal.terminal.spawner import get_spawner


def make_session(**kwargs) -> SessionItem:
    params = dict(
        name="t",
        session_type="ssh",
        host="host.example",
        user="alice",
        port=22,
        auth_type="password",
        auth_value="s3cret",
    )
    params.update(kwargs)
    return SessionItem(**params)


def completed(returncode=0, stderr=""):
    return subprocess.CompletedProcess([], returncode, stdout="", stderr=stderr)


class TestSSHConnectionTest(unittest.TestCase):
    def setUp(self):
        self.spawner = get_spawner()
        patches = [
            patch.object(self.spawner, "_validate_ssh_session"),
            patch("zashterminal.terminal.spawner.has_command", return_value=True),
            patch(
                "zashterminal.utils.platform.shutil.which",
                side_effect=lambda c: f"/usr/bin/{c}",
            ),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def run_test(self, session, result=None, side_effect=None):
        with patch("zashterminal.terminal.spawner.subprocess.run") as run:
            if side_effect is not None:
                run.side_effect = side_effect
            else:
                run.return_value = result or completed()
            outcome = self.spawner.test_ssh_connection(session)
        return outcome, run

    @staticmethod
    def options(cmd):
        return {cmd[i + 1] for i, a in enumerate(cmd) if a == "-o"}

    def test_password_auth_allows_prompt_and_hides_password(self):
        (ok, _msg), run = self.run_test(make_session())
        self.assertTrue(ok)
        cmd = run.call_args.args[0]
        self.assertEqual(cmd[:2], ["sshpass", "-e"])
        opts = self.options(cmd)
        # BatchMode would disable password prompts and make sshpass useless.
        self.assertNotIn("BatchMode=yes", opts)
        self.assertIn("NumberOfPasswordPrompts=1", opts)
        # Same auth methods as the real connection (no forced restriction).
        self.assertFalse([o for o in opts if o.startswith(("PubkeyAuth", "PreferredAuth"))])
        self.assertNotIn("s3cret", " ".join(cmd))
        self.assertEqual(run.call_args.kwargs["env"]["SSHPASS"], "s3cret")
        self.assertEqual(cmd[-1], "exit")

    def test_key_auth_is_batch_mode_with_identity(self):
        session = make_session(auth_type="key", auth_value="/k/id_ed25519", port=2200)
        (ok, _msg), run = self.run_test(session)
        self.assertTrue(ok)
        cmd = run.call_args.args[0]
        self.assertNotEqual(cmd[0], "sshpass")
        self.assertIn("BatchMode=yes", self.options(cmd))
        self.assertIn("PasswordAuthentication=no", self.options(cmd))
        self.assertEqual(cmd[cmd.index("-i") + 1], "/k/id_ed25519")
        self.assertEqual(cmd[cmd.index("-p") + 1], "2200")
        self.assertIsNone(run.call_args.kwargs["env"])

    def test_never_touches_known_hosts(self):
        _, run = self.run_test(make_session())
        opts = self.options(run.call_args.args[0])
        self.assertIn("UserKnownHostsFile=/dev/null", opts)
        self.assertIn("LogLevel=ERROR", opts)

    def test_proxy_jump_and_x11_are_honoured(self):
        session = make_session(proxy_jump="bastion", x11_forwarding=True)
        _, run = self.run_test(session)
        cmd = run.call_args.args[0]
        self.assertIn("ProxyJump=bastion", self.options(cmd))
        self.assertIn("ForwardX11=yes", self.options(cmd))
        self.assertIn("-Y", cmd)

    def test_network_device_authenticates_without_exit(self):
        session = make_session(ssh_connection_mode="network_device")
        # Device CLIs often return non-zero on EOF: authentication is what counts.
        (ok, _msg), run = self.run_test(
            session, completed(255, "debug1: Authenticated to host ([1.2.3.4]:22).")
        )
        self.assertTrue(ok)
        cmd = run.call_args.args[0]
        self.assertNotIn("exit", cmd)
        self.assertIn("-v", cmd)

    def test_network_device_timeout_after_auth_is_success(self):
        session = make_session(ssh_connection_mode="network_device")
        exc = subprocess.TimeoutExpired("ssh", 15, stderr=b"debug1: Authenticated to h")
        (ok, _msg), _run = self.run_test(session, side_effect=exc)
        self.assertTrue(ok)

    def test_network_device_failure_hides_debug_noise(self):
        session = make_session(ssh_connection_mode="network_device")
        stderr = (
            "debug1: Connecting\nWarning: Permanently added 'h' (ED25519) to the list of known hosts.\nPseudo-terminal will not be allocated because "
            "stdin is not a terminal.\nPermission denied, please try again.\n"
        )
        (ok, msg), _run = self.run_test(session, completed(255, stderr))
        self.assertFalse(ok)
        self.assertEqual(msg, "Permission denied, please try again.")

    def test_timeout_reports_clear_message(self):
        exc = subprocess.TimeoutExpired("ssh", 15)
        (ok, msg), _run = self.run_test(make_session(), side_effect=exc)
        self.assertFalse(ok)
        self.assertIn("15", msg)
        self.assertIn("timed out", msg)

    def test_failure_without_stderr_still_explains(self):
        (ok, msg), _run = self.run_test(make_session(), completed(255, ""))
        self.assertFalse(ok)
        self.assertIn("255", msg)

    def test_sshpass_wrong_password_is_explained(self):
        (ok, msg), _run = self.run_test(make_session(), completed(5, ""))
        self.assertFalse(ok)
        self.assertIn("password is incorrect", msg)

    def test_failure_returns_ssh_error_text(self):
        (ok, msg), _run = self.run_test(
            make_session(), completed(255, "Permission denied (password).\n")
        )
        self.assertFalse(ok)
        self.assertEqual(msg, "Permission denied (password).")

    def test_empty_password_does_not_spawn_ssh(self):
        (ok, msg), run = self.run_test(make_session(auth_value=""))
        self.assertFalse(ok)
        self.assertIn("password", msg.lower())
        run.assert_not_called()

    def test_missing_sshpass_does_not_spawn_ssh(self):
        with patch("zashterminal.terminal.spawner.has_command", return_value=False):
            (ok, msg), run = self.run_test(make_session())
        self.assertFalse(ok)
        self.assertIn("sshpass", msg)
        run.assert_not_called()

    def test_non_ssh_session_is_rejected(self):
        (ok, _msg), run = self.run_test(make_session(session_type="local"))
        self.assertFalse(ok)
        run.assert_not_called()


class TestDialogTestSession(unittest.TestCase):
    def test_session_mirrors_dialog_fields(self):
        from zashterminal.ui.dialogs.session_edit_dialog import SessionEditDialog

        def entry(text):
            return MagicMock(get_text=MagicMock(return_value=text))

        dialog = SimpleNamespace(
            auth_combo=MagicMock(get_selected=MagicMock(return_value=1)),
            ssh_mode_combo=MagicMock(get_selected=MagicMock(return_value=0)),
            host_entry=entry(" h.example "),
            user_entry=entry("bob"),
            port_entry=MagicMock(get_value=MagicMock(return_value=2222)),
            proxy_jump_entry=entry(" jump "),
            x11_switch=MagicMock(get_active=MagicMock(return_value=True)),
            _get_auth_value=lambda: "pw",
        )
        session = SessionEditDialog._create_session_from_fields(dialog)
        self.assertEqual(
            (session.host, session.user, session.port, session.auth_type),
            ("h.example", "bob", 2222, "password"),
        )
        self.assertEqual(session.proxy_jump, "jump")
        self.assertTrue(session.x11_forwarding)
        self.assertEqual(session.ssh_connection_mode, "shell")

        dialog.ssh_mode_combo.get_selected.return_value = 1
        session = SessionEditDialog._create_session_from_fields(dialog)
        self.assertEqual(session.ssh_connection_mode, "network_device")
        self.assertFalse(session.x11_forwarding)


if __name__ == "__main__":
    unittest.main()
