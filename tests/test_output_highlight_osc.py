"""Output highlighting must never put color codes inside OSC sequences."""

import unittest

try:
    import regex  # noqa: F401  (optional "performance" extra; the highlighter needs it)
except ImportError:
    raise unittest.SkipTest("the optional `regex` module is not installed")

from zashterminal.terminal.highlighter.output import get_output_highlighter

ESC = "\x1b"
ST = ESC + "\\"


class HighlightSkipsOscTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.h = get_output_highlighter()

    def hl(self, line):
        # Not highlight_line(): it re-takes a non-reentrant lock it already holds.
        return self.h._apply_highlighting_to_line(line, self.h._global_rules)

    def test_osc_payload_with_keyword_is_untouched(self):
        osc = f"{ESC}]3008;end=1;exit=failure;status=1{ST}"
        self.assertTrue(self.hl(osc + "prompt $ ").startswith(osc))

    def test_bel_terminated_osc_untouched_but_text_after_is_highlighted(self):
        osc = f"{ESC}]0;title success\x07"
        out = self.hl(osc + " error here")
        self.assertTrue(out.startswith(osc))
        self.assertIn(f"{ESC}[", out[len(osc):])

    def test_osc8_url_untouched_link_text_highlighted(self):
        line = f"{ESC}]8;;http://x/error{ST}link error{ESC}]8;;{ST}"
        out = self.hl(line)
        self.assertTrue(out.startswith(f"{ESC}]8;;http://x/error{ST}"))
        self.assertIn("error", out.split(ST, 1)[1])
        self.assertIn(f"{ESC}[", out.split(ST, 1)[1])

    def test_unterminated_osc_at_end_of_line_untouched(self):
        line = f"ok failed {ESC}]0;status failure"
        out = self.hl(line)
        self.assertTrue(out.endswith(f"{ESC}]0;status failure"))

    def test_plain_line_still_highlighted(self):
        self.assertIn(f"{ESC}[", self.hl("plain error here"))


if __name__ == "__main__":
    unittest.main()
