import unittest
from types import SimpleNamespace

from zashterminal.ui.dialogs import sizes


def parent(w, h):
    return SimpleNamespace(get_width=lambda: w, get_height=lambda: h)


class KeyWindowSizeTests(unittest.TestCase):
    def test_default_and_unknown_parent(self):
        std = (sizes.KEY_WINDOW_WIDTH, sizes.KEY_WINDOW_HEIGHT)
        self.assertEqual(sizes.fit(parent(2560, 1440)), std)
        self.assertEqual(sizes.fit(None), std)
        self.assertEqual(sizes.fit(parent(1, 1)), std)  # not laid out yet

    def test_capped_to_90_percent_of_the_parent(self):
        self.assertEqual(sizes.fit(parent(600, 500)), (540, 450))

    def test_not_huge(self):
        self.assertLessEqual(sizes.KEY_WINDOW_WIDTH, 700)
        self.assertLessEqual(sizes.KEY_WINDOW_HEIGHT, 600)


if __name__ == "__main__":
    unittest.main()
