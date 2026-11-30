"""Telnet/raw/serial sessions and SSH host key helpers (no display needed)."""

import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from zashterminal.sessions.models import SessionItem
from zashterminal.terminal.device_command import (
    DeviceCommandError,
    build_device_argv,
    startup_command_for,
)
from zashterminal.utils import host_key
from zashterminal.utils.security import validate_session_data


def have(*names):
    return lambda n: f"/usr/bin/{n}" if n in names else None


def serial(**kw):
    base = dict(session_type="serial", serial_device="/dev/ttyUSB0")
    base.update(kw)
    return SessionItem(name="s", **base)


class DeviceCommandTests(unittest.TestCase):
    def test_telnet_and_raw(self):
        t = SessionItem(name="t", session_type="telnet", host="sw1", port=2323)
        self.assertEqual(build_device_argv(t, have("telnet")), ["telnet", "sw1", "2323"])
        r = SessionItem(name="r", session_type="raw", host="10.0.0.1", port=9100)
        self.assertEqual(build_device_argv(r, have("nc")), ["nc", "10.0.0.1", "9100"])
        self.assertEqual(build_device_argv(r, have("ncat", "nc"))[0], "ncat")

    def test_missing_client(self):
        t = SessionItem(name="t", session_type="telnet", host="sw1", port=23)
        with self.assertRaises(DeviceCommandError):
            build_device_argv(t, have())

    def test_host_cannot_inject_options(self):
        for bad in ("-oProxyCommand=x", "a;b", "a b", ""):
            t = SessionItem(name="t", session_type="telnet", host=bad, port=23)
            with self.assertRaises(DeviceCommandError):
                build_device_argv(t, have("telnet"))

    def test_serial_picocom(self):
        s = serial(serial_baud=115200, serial_parity="even", serial_stop_bits=2,
                   serial_flow="rtscts", serial_data_bits=7)
        self.assertEqual(
            build_device_argv(s, have("picocom")),
            ["picocom", "-b", "115200", "-d", "7", "-p", "2", "-y", "e", "-f", "h", "/dev/ttyUSB0"],
        )

    def test_serial_screen_fallback(self):
        s = serial(serial_parity="odd", serial_flow="xonxoff")
        self.assertEqual(
            build_device_argv(s, have("screen")),
            ["screen", "/dev/ttyUSB0", "38400,cs8,parenb,parodd,-cstopb,ixon,ixoff"],
        )

    def test_serial_rejects_bad_device(self):
        for bad in ("ttyUSB0", "/etc/passwd", "/dev/../etc/passwd", "/dev/tty;ls"):
            with self.assertRaises(DeviceCommandError):
                build_device_argv(serial(serial_device=bad), have("picocom"))

    def test_startup_command_quotes_and_never_raises(self):
        t = SessionItem(name="t", session_type="telnet", host="sw1", port=23)
        self.assertEqual(startup_command_for(t, have("telnet")), "exec telnet sw1 23")
        msg = startup_command_for(t, have())
        self.assertTrue(msg.startswith("printf"))
        self.assertIsNone(startup_command_for(SessionItem(name="l", session_type="local")))
        loc = SessionItem(name="l", session_type="local", local_startup_command="htop")
        self.assertEqual(startup_command_for(loc), "htop")


class SessionModelTests(unittest.TestCase):
    def test_roundtrip(self):
        s = serial(serial_baud=9600, serial_parity="odd", serial_stop_bits=2, serial_flow="xonxoff")
        r = SessionItem.from_dict(s.to_dict())
        self.assertEqual((r.session_type, r.serial_device, r.serial_baud, r.serial_parity,
                          r.serial_stop_bits, r.serial_flow),
                         ("serial", "/dev/ttyUSB0", 9600, "odd", 2, "xonxoff"))
        self.assertTrue(r.is_device() and not r.is_ssh() and not r.is_local())

    def test_legacy_dict_gets_serial_defaults(self):
        d = SessionItem(name="x", session_type="ssh", host="h", user="u").to_dict()
        for k in [k for k in d if k.startswith("serial_")]:
            del d[k]
        self.assertEqual(SessionItem.from_dict(d).serial_baud, 38400)

    def test_validation(self):
        self.assertEqual(serial().get_validation_errors(), [])
        self.assertTrue(serial(serial_device="/tmp/x").get_validation_errors())
        self.assertTrue(serial(serial_parity="mark").get_validation_errors())
        self.assertTrue(serial(serial_baud=1).get_validation_errors())
        self.assertEqual(SessionItem(name="t", session_type="telnet", host="sw", port=23)
                         .get_validation_errors(), [])
        self.assertTrue(SessionItem(name="t", session_type="telnet", host="", port=23)
                        .get_validation_errors())

    def test_connection_string(self):
        self.assertEqual(serial().get_connection_string(), "/dev/ttyUSB0 @ 38400")
        self.assertEqual(SessionItem(name="t", session_type="telnet", host="sw", port=23)
                         .get_connection_string(), "sw:23")

    def test_session_data_validation_needs_no_user_for_telnet_or_serial(self):
        ok, errs = validate_session_data(
            SessionItem(name="t", session_type="telnet", host="sw", port=23).to_dict())
        self.assertTrue(ok, errs)
        ok, errs = validate_session_data(serial().to_dict())
        self.assertTrue(ok, errs)
        ok, _ = validate_session_data(
            SessionItem(name="s", session_type="ssh", host="h", user="").to_dict())
        self.assertFalse(ok)  # ssh still requires a username


class HostKeyTests(unittest.TestCase):
    def test_host_spec(self):
        self.assertEqual(host_key.host_spec("h", 22), "h")
        self.assertEqual(host_key.host_spec("h", 2222), "[h]:2222")

    def test_is_host_known(self):
        ok = SimpleNamespace(returncode=0, stdout="# Host h found\nh ssh-ed25519 AAA\n")
        miss = SimpleNamespace(returncode=1, stdout="")
        self.assertTrue(host_key.is_host_known("h", 22, run=mock.Mock(return_value=ok)))
        self.assertFalse(host_key.is_host_known("h", 22, run=mock.Mock(return_value=miss)))
        # cannot run ssh-keygen -> never block the connection
        self.assertTrue(host_key.is_host_known("h", 22, run=mock.Mock(side_effect=OSError)))

    def test_scan_parses_keys_and_skips_junk(self):
        scan = SimpleNamespace(returncode=0, stdout="# h:22 SSH-2.0\nh ssh-ed25519 AAAA\n\nbad\n")
        fp = SimpleNamespace(returncode=0, stdout="256 SHA256:abc h (ED25519)\n")

        def run(cmd, **kw):
            return scan if cmd[0] == "ssh-keyscan" else fp

        keys = host_key.scan_host_keys("h", 22, run=run)
        self.assertEqual([(k.key_type, k.fingerprint, k.line) for k in keys],
                         [("ED25519", "SHA256:abc", "h ssh-ed25519 AAAA")])

    def test_scan_failure_is_empty(self):
        self.assertEqual(host_key.scan_host_keys("h", 22, run=mock.Mock(side_effect=subprocess.TimeoutExpired("x", 1))), [])

    def test_scan_passes_host_after_double_dash(self):
        run = mock.Mock(return_value=SimpleNamespace(returncode=0, stdout=""))
        host_key.scan_host_keys("h", 2200, run=run)
        cmd = run.call_args[0][0]
        self.assertEqual(cmd[-2:], ["--", "h"])
        self.assertIn("2200", cmd)

    def test_trust_appends_with_private_permissions(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / ".ssh" / "known_hosts"
            path.parent.mkdir()
            path.write_text("old ssh-rsa X")  # no trailing newline
            host_key.trust_host_keys([host_key.HostKey("ED25519", "SHA256:a", "h ssh-ed25519 A")], path)
            self.assertEqual(path.read_text(), "old ssh-rsa X\nh ssh-ed25519 A\n")
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)

    def test_real_ssh_keygen_roundtrip(self):
        """Uses the real binaries: a trusted key must then be found by -F."""
        import shutil
        if not shutil.which("ssh-keygen"):
            self.skipTest("ssh-keygen missing")
        with tempfile.TemporaryDirectory() as d:
            key = Path(d) / "k"
            subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(key)], check=True)
            pub = key.with_suffix(".pub").read_text().split()
            line = f"[host.test]:2222 {pub[0]} {pub[1]}"
            kh = Path(d) / "known_hosts"
            self.assertFalse(host_key.is_host_known("host.test", 2222, kh))
            fp = host_key._fingerprint(line, subprocess.run)
            self.assertEqual(fp.key_type, "ED25519")
            host_key.trust_host_keys([fp], kh)
            self.assertTrue(host_key.is_host_known("host.test", 2222, kh))
            self.assertFalse(host_key.is_host_known("host.test", 22, kh))


if __name__ == "__main__":
    unittest.main()
