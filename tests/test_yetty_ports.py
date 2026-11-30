"""Send-string escapes, multi-line paste guard and natural session sorting."""

import unittest

from zashterminal.data.command_manager_models import CommandButton
from zashterminal.helpers import natural_sort_key
from zashterminal.terminal.paste_guard import needs_paste_confirmation
from zashterminal.terminal.send_string import PAUSE_SECONDS, parse_send_string


class SendStringTests(unittest.TestCase):
    def test_escapes(self):
        self.assertEqual(parse_send_string(r"a\r\n\t\e\b\\"), [b"a\r\n\t\x1b\x08\\"])

    def test_pause_splits_chunks(self):
        self.assertEqual(
            parse_send_string(r"ls\r\pexit\r"), [b"ls\r", PAUSE_SECONDS, b"exit\r"]
        )

    def test_unknown_escape_and_trailing_backslash_are_literal(self):
        self.assertEqual(parse_send_string(r"\d\x" "\\"), [b"\\d\\x\\"])

    def test_escaped_backslash_then_p_is_not_a_pause(self):
        self.assertEqual(parse_send_string(r"\\p"), [b"\\p"])

    def test_utf8(self):
        self.assertEqual(parse_send_string("ç\\n"), ["ç\n".encode()])

    def test_empty(self):
        self.assertEqual(parse_send_string(""), [])

    def test_command_button_roundtrip_and_default(self):
        cmd = CommandButton(
            id="x", name="n", description="", command_template="a\\p",
            send_string_escapes=True,
        )
        self.assertTrue(CommandButton.from_dict(cmd.to_dict()).send_string_escapes)
        legacy = cmd.to_dict()
        del legacy["send_string_escapes"]
        self.assertFalse(CommandButton.from_dict(legacy).send_string_escapes)


class PasteGuardTests(unittest.TestCase):
    def test_cases(self):
        self.assertFalse(needs_paste_confirmation(""))
        self.assertFalse(needs_paste_confirmation("ls -l"))
        self.assertFalse(needs_paste_confirmation("ls -l\n"))
        self.assertFalse(needs_paste_confirmation("ls -l\r\n"))
        self.assertTrue(needs_paste_confirmation("a\nb"))
        self.assertTrue(needs_paste_confirmation("a\r\nb\r\n"))
        self.assertTrue(needs_paste_confirmation("a\rb"))


class NaturalSortTests(unittest.TestCase):
    def test_order(self):
        names = ["host10", "Host2", "host1", "alpha", "host02"]
        self.assertEqual(
            sorted(names, key=natural_sort_key),
            ["alpha", "host1", "Host2", "host02", "host10"],
        )


if __name__ == "__main__":
    unittest.main()
