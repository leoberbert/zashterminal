"""Configuration passphrase for saved passwords (no display needed)."""

import logging
import unittest
from unittest import mock

from zashterminal.sessions.models import SessionItem
from zashterminal.sessions.operations import SessionOperations
from zashterminal.utils import crypto
from zashterminal.utils.crypto import (
    decrypt_session_password,
    encrypt_session_password,
    get_active_passphrase,
    make_passphrase_check,
    set_active_passphrase,
    verify_passphrase,
)
from zashterminal.utils.exceptions import ZashterminalError

needs_crypto = unittest.skipUnless(
    crypto.is_session_password_encryption_available(), "pycryptodomex required"
)


@needs_crypto
class ActivePassphraseTests(unittest.TestCase):
    def tearDown(self):
        set_active_passphrase("")

    def test_default_is_empty_and_roundtrips(self):
        self.assertEqual(get_active_passphrase(), "")
        self.assertEqual(decrypt_session_password(encrypt_session_password("pw")), "pw")

    def test_active_passphrase_is_used_and_required(self):
        set_active_passphrase("hunter2")
        blob = encrypt_session_password("pw")
        self.assertEqual(decrypt_session_password(blob, "hunter2"), "pw")
        with self.assertRaises(ZashterminalError):
            decrypt_session_password(blob, "")
        set_active_passphrase("")
        with self.assertRaises(ZashterminalError):  # locked: cannot read it
            decrypt_session_password(blob)

    def test_empty_passphrase_blob_still_opens_after_passphrase_set(self):
        legacy = encrypt_session_password("old", "")  # saved/imported before
        set_active_passphrase("hunter2")
        self.assertEqual(decrypt_session_password(legacy), "old")

    def test_check_value_verifies_only_the_right_passphrase(self):
        check = make_passphrase_check("s3cret")
        self.assertTrue(verify_passphrase(check, "s3cret"))
        self.assertFalse(verify_passphrase(check, "S3cret"))
        self.assertFalse(verify_passphrase(check, ""))
        self.assertFalse(verify_passphrase("not-a-blob", "s3cret"))
        self.assertNotIn("s3cret", check)


@needs_crypto
class ChangePassphraseTests(unittest.TestCase):
    def setUp(self):
        set_active_passphrase("")
        self.addCleanup(set_active_passphrase, "")
        self.sessions = []
        for name, pw in (("a", "pw-a"), ("b", "pw-b")):
            s = SessionItem(name=name, session_type="ssh", host="h", user="u", auth_type="password")
            s.auth_value = pw
            self.sessions.append(s)
        self.sessions.append(SessionItem(name="key", session_type="ssh", host="h", user="u", auth_type="key"))
        ops = SessionOperations.__new__(SessionOperations)
        ops.session_store = self.sessions
        ops.logger = logging.getLogger("t")
        ops._save_changes = mock.Mock(return_value=True)
        self.ops = ops

    def test_reencrypts_all_password_sessions(self):
        changed, failed = self.ops.change_config_passphrase("", "newpass")
        self.assertEqual((changed, failed), (2, 0))
        set_active_passphrase("newpass")
        self.assertEqual([s.auth_value for s in self.sessions[:2]], ["pw-a", "pw-b"])
        set_active_passphrase("")
        self.assertEqual(self.sessions[0].auth_value, "")  # unreadable without it
        self.ops._save_changes.assert_called_once()

    def test_remove_passphrase(self):
        set_active_passphrase("p1")
        for s in self.sessions[:2]:
            s.auth_value = "x-" + s.name
        self.ops.change_config_passphrase("p1", "")
        set_active_passphrase("")
        self.assertEqual(self.sessions[0].auth_value, "x-a")

    def test_undecryptable_password_is_counted_and_left_alone(self):
        broken = self.sessions[1]
        broken.encrypted_password = "02:" + "00" * 32
        before = broken.encrypted_password
        changed, failed = self.ops.change_config_passphrase("", "np")
        self.assertEqual((changed, failed), (1, 1))
        self.assertEqual(broken.encrypted_password, before)

    def test_save_failure_rolls_back(self):
        before = [s.encrypted_password for s in self.sessions[:2]]
        self.ops._save_changes.return_value = False
        with self.assertRaises(RuntimeError):
            self.ops.change_config_passphrase("", "np")
        self.assertEqual([s.encrypted_password for s in self.sessions[:2]], before)
        self.assertEqual(self.sessions[0].auth_value, "pw-a")

    def test_key_sessions_untouched(self):
        self.assertEqual(self.sessions[2].encrypted_password, "")


if __name__ == "__main__":
    unittest.main()
