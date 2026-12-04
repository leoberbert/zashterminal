"""Output highlighting must never put color codes inside OSC sequences."""

import unittest

from zashterminal.terminal.highlighter.constants import drop_matches_in_osc

ESC = "\x1b"
ST = ESC + "\\"


def _highlight(line, words=("error", "failed", "failure", "success")):
    """Wrap every word in color codes the way the highlighter would, minus OSC spans."""
    matches = []
    for word in words:
        start = line.find(word)
        while start != -1:
            matches.append((start, start + len(word), f"{ESC}[31m"))
            start = line.find(word, start + 1)
    kept = sorted(drop_matches_in_osc(line, matches))
    out, last = [], 0
    for start, end, color in kept:
        out += [line[last:start], color, line[start:end], f"{ESC}[0m"]
        last = end
    return "".join(out) + line[last:]


class HighlightSkipsOscTests(unittest.TestCase):
    def hl(self, line):
        return _highlight(line)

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


try:
    import regex  # noqa: F401  (optional "performance" extra)
except ImportError:
    regex = None


@unittest.skipIf(regex is None, "the optional `regex` module is not installed")
class RealHighlighterSkipsOscTests(unittest.TestCase):
    def test_osc_payload_is_untouched_but_text_is_highlighted(self):
        from zashterminal.terminal.highlighter.output import get_output_highlighter

        h = get_output_highlighter()
        osc = f"{ESC}]3008;end=1;exit=failure;status=1{ST}"
        # Not highlight_line(): it re-takes a non-reentrant lock it already holds.
        out = h._apply_highlighting_to_line(osc + "prompt error $ ", h._global_rules)
        self.assertTrue(out.startswith(osc))
        self.assertIn(f"{ESC}[", out[len(osc):])


if __name__ == "__main__":
    unittest.main()
