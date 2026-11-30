"""SSH key tools: parsing with fakes, behaviour with the real ssh-keygen/openssl."""

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from zashterminal.utils import ssh_keys as K

have_ssh = bool(shutil.which("ssh-keygen"))
have_openssl = bool(shutil.which("openssl"))


class ParseTests(unittest.TestCase):
    def test_fingerprint_line_with_and_without_comment(self):
        self.assertEqual(
            K.parse_fingerprint_line("256 SHA256:abc me@host (ED25519)"),
            (256, "SHA256:abc", "me@host", "ED25519"),
        )
        self.assertEqual(
            K.parse_fingerprint_line("4096 SHA256:xyz  (RSA)"), (4096, "SHA256:xyz", "", "RSA")
        )
        self.assertEqual(
            K.parse_fingerprint_line("256 SHA256:q a comment with (parens) too (ECDSA)")[2:],
            ("a comment with (parens) too", "ECDSA"),
        )
        self.assertEqual(K.parse_fingerprint_line("256 SHA256:n no comment (ED25519)")[2], "")
        self.assertIsNone(K.parse_fingerprint_line("garbage"))

    def test_agent_list(self):
        keys = K.parse_agent_list("256 SHA256:a one (ED25519)\n3072 SHA256:b /home/u/.ssh/id_rsa (RSA)\n")
        self.assertEqual([k.comment for k in keys], ["one", "/home/u/.ssh/id_rsa"])
        self.assertIsNone(keys[0].file_path)

    def test_agent_states(self):
        run = lambda rc, out="", err="": mock.Mock(return_value=SimpleNamespace(returncode=rc, stdout=out.encode(), stderr=err.encode()))
        with mock.patch.dict(os.environ, {"SSH_AUTH_SOCK": "/s"}):
            self.assertEqual(K.list_agent_keys(run(1, err="The agent has no identities.")), [])
            self.assertEqual(len(K.list_agent_keys(run(0, "256 SHA256:a c (ED25519)\n"))), 1)
            with self.assertRaises(K.KeyToolError):
                K.list_agent_keys(run(2, err="Error connecting to agent"))
        with mock.patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(K.KeyToolError) as cm:
                K.list_agent_keys(run(0))
            self.assertIn("No SSH agent", str(cm.exception))

    def test_missing_tool_is_a_clean_error(self):
        with self.assertRaises(K.KeyToolError) as cm:
            K._run(mock.Mock(side_effect=FileNotFoundError), ["nope"])
        self.assertIn("not installed", str(cm.exception))


class GenerateCommandTests(unittest.TestCase):
    def test_commands_and_refusals(self):
        with tempfile.TemporaryDirectory() as d:
            path = str(Path(d) / "id_x")
            self.assertEqual(K.generate_command("ed25519", path, "me@h")[:3], ["ssh-keygen", "-t", "ed25519"])
            self.assertIn("4096", K.generate_command("rsa", path, "c"))
            self.assertEqual(K.generate_command("ecdsa", path, "c")[-2:], ["-C", "c"])
            self.assertEqual(K.generate_command("ed25519", path, "a\nb\x00c")[-1], "a b c")
            Path(path).write_text("x")
            with self.assertRaises(K.KeyToolError):
                K.generate_command("ed25519", path, "c")            # exists
            Path(path).unlink(); Path(path + ".pub").write_text("x")
            with self.assertRaises(K.KeyToolError):
                K.generate_command("ed25519", path, "c")            # .pub exists
            for bad in ("relative/key", str(Path(d) / "nodir" / "key")):
                with self.assertRaises(K.KeyToolError):
                    K.generate_command("ed25519", bad, "c")
            with self.assertRaises(K.KeyToolError):
                K.generate_command("dsa", path + "2", "c")

    def test_suggest_path_skips_existing(self):
        with tempfile.TemporaryDirectory() as d:
            ssh = Path(d)
            self.assertEqual(K.suggest_key_path("ed25519", ssh), str(ssh / "id_ed25519"))
            (ssh / "id_ed25519").write_text("x")
            self.assertEqual(K.suggest_key_path("ed25519", ssh), str(ssh / "id_ed25519_2"))
            (ssh / "id_ed25519_2.pub").write_text("x")
            self.assertEqual(K.suggest_key_path("ed25519", ssh), str(ssh / "id_ed25519_3"))


@unittest.skipUnless(have_ssh, "ssh-keygen required")
class RealToolTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.d = Path(cls.tmp.name)
        gen = lambda *a: subprocess.run(["ssh-keygen", "-q", *a], check=True)
        gen("-t", "ed25519", "-N", "", "-C", "plain@t", "-f", str(cls.d / "plain"))
        gen("-t", "ed25519", "-N", "s3cret", "-C", "enc@t", "-f", str(cls.d / "enc"))
        os.remove(cls.d / "enc.pub")
        gen("-t", "rsa", "-b", "2048", "-N", "", "-C", "rsa@t", "-m", "PEM", "-f", str(cls.d / "rsa"))
        (cls.d / "putty.ppk").write_text("PuTTY-User-Key-File-3: ssh-ed25519\n")
        (cls.d / "notes.txt").write_text("hello\n")

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_inspect_plain_private_key(self):
        i = K.inspect_key(str(self.d / "plain"))
        self.assertEqual((i.key_type, i.bits, i.comment, i.is_private, i.encrypted), ("ED25519", 256, "plain@t", True, False))
        self.assertTrue(i.fingerprint.startswith("SHA256:"))
        self.assertEqual(i.public_line, (self.d / "plain.pub").read_text().strip())

    def test_inspect_public_key(self):
        i = K.inspect_key(str(self.d / "plain.pub"))
        self.assertFalse(i.is_private)
        self.assertEqual(i.fingerprint, K.inspect_key(str(self.d / "plain")).fingerprint)

    def test_encrypted_key_is_detected_without_asking_a_passphrase(self):
        i = K.inspect_key(str(self.d / "enc"))
        self.assertTrue(i.encrypted)
        self.assertEqual(i.comment, "")            # hidden by encryption: "no comment" is not shown
        self.assertIsNone(i.public_line)           # no .pub and cannot decrypt
        (self.d / "enc.pub").write_text("ssh-ed25519 AAAA enc@t\n")
        self.assertEqual(K.inspect_key(str(self.d / "enc")).public_line, "ssh-ed25519 AAAA enc@t")
        os.remove(self.d / "enc.pub")

    def test_permission_warning(self):
        os.chmod(self.d / "rsa", 0o644)
        self.assertIn("permissions", K.inspect_key(str(self.d / "rsa")).warnings)
        os.chmod(self.d / "rsa", 0o600)
        self.assertEqual(K.inspect_key(str(self.d / "rsa")).warnings, [])

    def test_bad_files(self):
        for name, text in (("putty.ppk", "PuTTY"), ("notes.txt", "SSH key"), ("missing", "does not exist")):
            with self.assertRaises(K.KeyToolError) as cm:
                K.inspect_key(str(self.d / name))
            self.assertIn(text, str(cm.exception))

    def test_backup_and_convert(self):
        backup = K.backup_key(str(self.d / "rsa"))
        self.assertEqual(Path(backup).read_bytes(), (self.d / "rsa").read_bytes())
        self.assertEqual(os.stat(backup).st_mode & 0o777, 0o600)
        self.assertEqual(K.convert_command(str(self.d / "rsa"))[:3], ["ssh-keygen", "-p", "-o"])
        with self.assertRaises(K.KeyToolError):
            K.convert_command(str(self.d / "plain.pub"))
        # the command really converts a PEM key to the OpenSSH format
        work = self.d / "toconvert"; shutil.copy(self.d / "rsa", work)
        subprocess.run(K.convert_command(str(work)) + ["-N", "", "-P", ""], check=True, capture_output=True)
        self.assertTrue(work.read_text().startswith("-----BEGIN OPENSSH PRIVATE KEY-----"))

    def test_generate_command_really_generates(self):
        target = self.d / "gen_ed"
        cmd = K.generate_command("ed25519", str(target), "gen@t") + ["-N", ""]
        subprocess.run(cmd, check=True, capture_output=True)
        self.assertEqual(K.inspect_key(str(target)).comment, "gen@t")

    def test_fingerprint_map_finds_key_files_and_skips_the_rest(self):
        found = K.fingerprint_map(self.d)
        plain = K.inspect_key(str(self.d / "plain")).fingerprint
        self.assertEqual(found[plain], str(self.d / "plain.pub"))      # .pub preferred
        self.assertEqual(found[K.inspect_key(str(self.d / "rsa")).fingerprint], str(self.d / "rsa.pub"))
        self.assertEqual(found[K.inspect_key(str(self.d / "enc")).fingerprint], str(self.d / "enc"))  # no .pub: the private key
        self.assertNotIn(str(self.d / "notes.txt"), found.values())
        self.assertNotIn(str(self.d / "putty.ppk"), found.values())
        self.assertEqual(K.fingerprint_map(self.d / "nope"), {})

    def test_agent_roundtrip_with_a_private_agent(self):
        if not shutil.which("ssh-agent"):
            self.skipTest("ssh-agent required")
        out = subprocess.run(["ssh-agent", "-s"], capture_output=True, text=True, check=True).stdout
        env = dict(os.environ)
        sock = next(l.split("=")[1].split(";")[0] for l in out.splitlines() if l.startswith("SSH_AUTH_SOCK"))
        pid = next(l.split("=")[1].split(";")[0] for l in out.splitlines() if l.startswith("SSH_AGENT_PID"))
        try:
            with mock.patch.dict(os.environ, {"SSH_AUTH_SOCK": sock}):
                self.assertEqual(K.list_agent_keys(), [])
                subprocess.run(["ssh-add", str(self.d / "plain")], check=True, capture_output=True)
                keys = K.list_agent_keys()
                self.assertEqual([k.comment for k in keys], [str(self.d / "plain")] if keys[0].comment.startswith("/") else ["plain@t"])
                # the agent's comment is "plain@t", not a path: the key is still found by fingerprint
                target = K.fingerprint_map(self.d)[keys[0].fingerprint]
                K.remove_agent_key(target)
                self.assertEqual(K.list_agent_keys(), [])
                subprocess.run(["ssh-add", str(self.d / "plain")], check=True, capture_output=True)
                K.remove_all_agent_keys()
                self.assertEqual(K.list_agent_keys(), [])
                with self.assertRaises(K.KeyToolError):
                    K.remove_agent_key(str(self.d / "plain"))     # not loaded any more
        finally:
            os.kill(int(pid), 15)


@unittest.skipUnless(have_ssh and have_openssl, "ssh-keygen and openssl required")
class CertificateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.d = Path(cls.tmp.name)
        o = lambda *a: subprocess.run(["openssl", *a], check=True, capture_output=True)
        o("req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", str(cls.d / "rsa.key"), "-out", str(cls.d / "rsa.crt"), "-subj", "/CN=t", "-days", "2")
        o("req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256", "-nodes", "-keyout", str(cls.d / "ec.key"), "-out", str(cls.d / "ec.crt"), "-subj", "/CN=t", "-days", "2")
        o("req", "-x509", "-newkey", "ed25519", "-nodes", "-keyout", str(cls.d / "ed.key"), "-out", str(cls.d / "ed.crt"), "-subj", "/CN=t", "-days", "2")
        o("x509", "-in", str(cls.d / "rsa.crt"), "-outform", "DER", "-out", str(cls.d / "rsa.der"))
        o("pkcs12", "-export", "-out", str(cls.d / "rsa.p12"), "-inkey", str(cls.d / "rsa.key"), "-in", str(cls.d / "rsa.crt"), "-passout", "pass:")
        o("pkcs12", "-export", "-out", str(cls.d / "locked.p12"), "-inkey", str(cls.d / "rsa.key"), "-in", str(cls.d / "rsa.crt"), "-passout", "pass:pw")
        (cls.d / "junk.pem").write_text("-----BEGIN CERTIFICATE-----\nnope\n-----END CERTIFICATE-----\n")

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_each_format_and_key_type(self):
        for name, prefix in (("rsa.crt", "ssh-rsa "), ("rsa.der", "ssh-rsa "), ("rsa.p12", "ssh-rsa "),
                             ("ec.crt", "ecdsa-sha2-nistp256 "), ("ed.crt", "ssh-ed25519 ")):
            line, fp = K.certificate_public_key(str(self.d / name))
            self.assertTrue(line.startswith(prefix), (name, line[:30]))
            self.assertTrue(fp.startswith("SHA256:"), name)

    def test_same_key_from_every_container(self):
        a = K.certificate_public_key(str(self.d / "rsa.crt"))
        self.assertEqual(a, K.certificate_public_key(str(self.d / "rsa.der")))
        self.assertEqual(a, K.certificate_public_key(str(self.d / "rsa.p12")))

    def test_matches_the_private_key_it_belongs_to(self):
        pub = subprocess.run(["ssh-keygen", "-y", "-f", str(self.d / "ed.key")], capture_output=True, text=True)
        if pub.returncode == 0:  # openssl PKCS#8 -> ssh-keygen can read it in this version
            self.assertEqual(K.certificate_public_key(str(self.d / "ed.crt"))[0].split()[1], pub.stdout.split()[1])

    def test_errors(self):
        for name in ("junk.pem", "locked.p12", "missing.crt"):
            with self.assertRaises(K.KeyToolError, msg=name):
                K.certificate_public_key(str(self.d / name))

    def test_ed25519_builder_rejects_other_keys(self):
        with self.assertRaises(K.KeyToolError):
            K._ed25519_line(b"\x30\x00")


if __name__ == "__main__":
    unittest.main()
