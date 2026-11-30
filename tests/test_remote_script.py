import shlex
import unittest
from types import SimpleNamespace

from zashterminal.terminal.remote_script import (
    build_scp_command,
    build_which_command,
    remote_path_for,
    remote_run_line,
)


def session(**kw):
    base = dict(host="srv.example", user="ubuntu", port=22, proxy_jump="", auth_value="",
                uses_key_auth=lambda: False)
    base.update(kw)
    return SimpleNamespace(**base)


class RemoteScriptTests(unittest.TestCase):
    def test_remote_path_is_unique_safe_and_in_tmp(self):
        p = remote_path_for("it's; rm -rf ~ .sh", "ab12cd34")
        self.assertRegex(p, r"^/tmp/zash-ab12cd34-[A-Za-z0-9._-]+$")
        self.assertNotEqual(remote_path_for("a.sh", "t1"), remote_path_for("a.sh", "t2"))
        self.assertEqual(remote_path_for("...", "t"), "/tmp/zash-t-script")
        self.assertEqual(remote_path_for("..hidden.py", "t"), "/tmp/zash-t-hidden.py")
        self.assertLessEqual(len(remote_path_for("x" * 500 + ".sh", "t")), 80)

    def test_scp_reuses_the_connection_and_never_prompts(self):
        cmd = build_scp_command(session(), "/c/cm_1", "/home/me/my script.sh", "/tmp/zash-t-a.sh")
        self.assertEqual(cmd[:2], ["scp", "-q"])
        for opt in ("ControlPath=/c/cm_1", "ControlMaster=no", "BatchMode=yes"):
            self.assertIn(opt, cmd)
        self.assertEqual(cmd[-3:], ["--", "/home/me/my script.sh", "ubuntu@srv.example:/tmp/zash-t-a.sh"])
        self.assertNotIn("-P", cmd)

    def test_port_key_and_jump(self):
        s = session(port=2222, proxy_jump="bastion", auth_value="/k/id", uses_key_auth=lambda: True)
        scp = build_scp_command(s, "/c", "f.sh", "/tmp/x")
        self.assertEqual(scp[scp.index("-P") + 1], "2222")
        self.assertEqual(scp[scp.index("-i") + 1], "/k/id")
        self.assertIn("ProxyJump=bastion", scp)
        ssh = build_which_command(s, "/c", "perl")
        self.assertEqual(ssh[ssh.index("-p") + 1], "2222")
        self.assertEqual(ssh[-2:], ["ubuntu@srv.example", "command -v perl >/dev/null 2>&1"])

    def test_which_quotes_program(self):
        ssh = build_which_command(session(), "/c", "python3; reboot")
        self.assertEqual(shlex.split(ssh[-1])[:3], ["command", "-v", "python3; reboot"])

    def test_hostile_host_or_user_rejected(self):
        for bad in ("-oProxyCommand=x", "a b", "a;b", ""):
            with self.assertRaises(ValueError):
                build_scp_command(session(host=bad), "/c", "f", "/tmp/x")
        with self.assertRaises(ValueError):
            build_scp_command(session(user="-oFoo"), "/c", "f", "/tmp/x")

    def test_run_line_runs_then_deletes(self):
        line = remote_run_line("python3", "/tmp/zash-t-a.py")
        self.assertEqual(line, "python3 /tmp/zash-t-a.py; rm -f /tmp/zash-t-a.py")
        self.assertEqual(shlex.split(remote_run_line("bash", "/tmp/a b.sh")), ["bash", "/tmp/a b.sh;", "rm", "-f", "/tmp/a b.sh"])


if __name__ == "__main__":
    unittest.main()
