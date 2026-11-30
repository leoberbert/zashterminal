"""Script language parser and runner (no display needed)."""

import unittest

from zashterminal.terminal.script_engine import (
    Command,
    ScriptRunner,
    parse_script,
)


class ParseTests(unittest.TestCase):
    def test_all_commands_comments_and_blank_lines(self):
        cmds, errs = parse_script(
            '# header\n\nwaitfor "login:" 20\nsendln "admin"  # trailing comment\n'
            'send "a\\tb"\nsleep 1.5\nWAITFOR "ok"\n'
        )
        self.assertEqual(errs, [])
        self.assertEqual(
            cmds,
            [
                Command(3, "waitfor", "login:", 20.0),
                Command(4, "sendln", "admin"),
                Command(5, "send", "a\\tb"),
                Command(6, "sleep", seconds=1.5),
                Command(7, "waitfor", "ok", 30.0),
            ],
        )

    def test_quotes_with_spaces_hash_and_single_quotes(self):
        cmds, errs = parse_script("sendln \"echo 'a # b'\"\nsend 'x y'")
        self.assertEqual(errs, [])
        self.assertEqual([c.text for c in cmds], ["echo 'a # b'", "x y"])

    def test_trailing_spaces_of_waitfor_pattern_ignored(self):
        cmds, _ = parse_script('waitfor "Password: "')
        self.assertEqual(cmds[0].text, "Password:")

    def test_errors_carry_line_numbers_and_do_not_stop_parsing(self):
        cmds, errs = parse_script(
            'foo "x"\nsendln\nsleep abc\nsleep -1\nwaitfor ""\nsendln "unterminated\nsendln "ok"'
        )
        self.assertEqual([c.text for c in cmds], ["ok"])
        self.assertEqual(len(errs), 6)
        self.assertTrue(all(e.startswith(f"line {n}:") for n, e in zip(range(1, 7), errs)))
        self.assertIn("unknown command", errs[0])


class FakeWorld:
    """Virtual clock + scheduler + terminal buffer."""

    def __init__(self):
        self.now, self.sent, self.buffer, self.timers, self.done = 0.0, [], "", [], []
        self._id = 0

    def schedule(self, seconds, fn):
        self._id += 1
        self.timers.append((self.now + seconds, self._id, fn))
        return self._id

    def cancel(self, handle):
        self.timers = [t for t in self.timers if t[1] != handle]

    def advance(self, seconds, step=0.1):
        end = self.now + seconds
        while self.now < end - 1e-9:
            self.now += step
            due = sorted(t for t in self.timers if t[0] <= self.now + 1e-9)
            self.timers = [t for t in self.timers if t not in due]
            for _, _, fn in due:
                fn()

    def runner(self, source):
        cmds, errs = parse_script(source)
        self.assertion = errs
        return ScriptRunner(
            cmds, self.sent.append, lambda: self.buffer, self.schedule, self.cancel,
            self.done.append, lambda: self.now,
        )


class RunnerTests(unittest.TestCase):
    def test_login_dialog_flow(self):
        w = FakeWorld()
        r = w.runner('waitfor "login:"\nsendln "admin"\nwaitfor "Password:"\nsendln "pw"')
        r.start()
        self.assertEqual(w.sent, [])
        w.advance(0.5)
        self.assertEqual(w.sent, [])
        w.buffer += "router login: "
        w.advance(0.3)
        self.assertEqual(w.sent, [b"admin", b"\r"])
        w.buffer += "\nPassword: "
        w.advance(0.3)
        self.assertEqual(w.sent, [b"admin", b"\r", b"pw", b"\r"])
        self.assertEqual(w.done, [None])
        self.assertFalse(r.running)

    def test_text_already_on_screen_does_not_match(self):
        w = FakeWorld()
        w.buffer = "old login: "
        r = w.runner('waitfor "login:" 1\nsend "x"')
        r.start()
        w.advance(0.9)
        self.assertEqual(w.sent, [])
        w.advance(0.5)
        self.assertEqual(w.sent, [])
        self.assertEqual(len(w.done), 1)
        self.assertIn('timed out waiting for "login:"', w.done[0])
        self.assertIn("line 1", w.done[0])

    def test_second_occurrence_matches_even_if_first_is_on_screen(self):
        w = FakeWorld()
        w.buffer = "$ "
        r = w.runner('waitfor "$"\nsend "next"')
        r.start()
        w.advance(0.3)
        self.assertEqual(w.sent, [])
        w.buffer += "ls\nfile\n$ "
        w.advance(0.3)
        self.assertEqual(w.sent, [b"next"])

    def test_sleep_and_inline_pause(self):
        w = FakeWorld()
        r = w.runner('send "a"\nsleep 2\nsend "b\\pc"')
        r.start()
        self.assertEqual(w.sent, [b"a"])
        w.advance(1.9)
        self.assertEqual(w.sent, [b"a"])
        w.advance(0.2)
        self.assertEqual(w.sent, [b"a", b"b"])
        w.advance(0.7)
        self.assertEqual(w.sent, [b"a", b"b"])
        w.advance(0.4)
        self.assertEqual(w.sent, [b"a", b"b", b"c"])
        self.assertEqual(w.done, [None])

    def test_stop_cancels_pending_work_and_reports_once(self):
        w = FakeWorld()
        r = w.runner('sleep 5\nsend "never"')
        r.start()
        r.stop()
        r.stop()
        w.advance(10)
        self.assertEqual(w.sent, [])
        self.assertEqual(w.done, ["stopped"])
        self.assertEqual(w.timers, [])

    def test_empty_script_finishes(self):
        w = FakeWorld()
        w.runner("# nothing").start()
        self.assertEqual(w.done, [None])


if __name__ == "__main__":
    unittest.main()
