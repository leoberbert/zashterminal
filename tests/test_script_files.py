import shlex
import unittest

from zashterminal.terminal.script_files import (
    SUPPORTED_SUFFIXES,
    command_line_for,
    quiet_command,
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


class QuietCommandTests(unittest.TestCase):
    def prefix_rows(self, line):
        import re
        return int(re.match(r"printf '\\033\[(\d+)F\\033\[\d+G\\033\[J\\n'; ", line).group(1))

    def test_single_row_when_it_fits(self):
        line = quiet_command("bash /tmp/x.sh; rm -f /tmp/x.sh", 16, 200)
        self.assertEqual(self.prefix_rows(line), 1)
        self.assertTrue(line.endswith("bash /tmp/x.sh; rm -f /tmp/x.sh"))

    def test_rows_cover_the_whole_wrapped_echo(self):
        cmd = "python3 /tmp/zash-0123abcd-some_long_name.py; rm -f /tmp/zash-0123abcd-some_long_name.py"
        for col in (0, 15, 70, 119):
            for columns in (40, 80, 120):
                line = quiet_command(cmd, col, columns)
                rows = self.prefix_rows(line)
                total = col + len(line)  # what the shell echoes after the prompt
                self.assertEqual(rows, (total - 1) // columns + 1, (col, columns))

    def test_prompt_is_kept_and_output_starts_on_a_new_row(self):
        line = quiet_command("bash x.sh", 15, 200)
        self.assertIn("\\033[16G", line)   # 1-based column right after the prompt
        self.assertTrue(line.startswith("printf '\\033[1F\\033[16G\\033[J\\n'; "))

    def test_degenerate_width_does_not_crash(self):
        self.assertTrue(quiet_command("bash x.sh", 5, 0).startswith("printf"))


if __name__ == "__main__":
    unittest.main()
