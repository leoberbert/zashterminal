import shlex
import unittest

from zashterminal.terminal.script_files import (
    SUPPORTED_SUFFIXES,
    command_line_for,
    interpreter_for,
    is_supported,
)


class ScriptFilesTests(unittest.TestCase):
    def test_supported_set(self):
        self.assertEqual(set(SUPPORTED_SUFFIXES), {".zs", ".sh", ".py", ".pl"})
        for p in ("a.zs", "a.SH", "/x/y.Py", "z.PL"):
            self.assertTrue(is_supported(p), p)
        for p in ("a.txt", "a.rb", "noext", "a.sh.bak", ".sh"):
            self.assertFalse(is_supported(p), p)

    def test_interpreters(self):
        self.assertEqual(interpreter_for("a.sh"), "bash")
        self.assertEqual(interpreter_for("A.PY"), "python3")
        self.assertEqual(interpreter_for("a.pl"), "perl")
        self.assertIsNone(interpreter_for("a.zs"))

    def test_command_line_quotes_hostile_paths(self):
        path = "/tmp/my dir/it's; rm -rf ~.sh"
        parts = shlex.split(command_line_for(path))
        self.assertEqual(parts, ["bash", path])
        with self.assertRaises(ValueError):
            command_line_for("a.zs")


if __name__ == "__main__":
    unittest.main()
