import unittest
from types import SimpleNamespace

from zashterminal.ui.dialogs import sizes


def parent(w, h):
    return SimpleNamespace(get_width=lambda: w, get_height=lambda: h)


class SizesTests(unittest.TestCase):
    def test_standard_when_parent_is_big_or_unknown(self):
        std = (sizes.STANDARD_WIDTH, sizes.STANDARD_HEIGHT)
        self.assertEqual(sizes.fit(parent(2560, 1440)), std)
        self.assertEqual(sizes.fit(None), std)
        self.assertEqual(sizes.fit(parent(1, 1)), std)       # not laid out yet

    def test_never_bigger_than_90_percent_of_the_parent(self):
        self.assertEqual(sizes.fit(parent(800, 500)), (720, 450))
        self.assertEqual(sizes.fit(parent(600, 900)), (540, 600))

    def test_preferences_has_its_own_larger_size_but_is_also_capped(self):
        w, h = sizes.fit(parent(3000, 2000), sizes.PREFERENCES_WIDTH, sizes.PREFERENCES_HEIGHT)
        self.assertEqual((w, h), (960, 680))
        self.assertEqual(sizes.fit(parent(900, 700), 960, 680), (810, 630))

    def test_old_saved_sizes_are_capped(self):
        self.assertEqual(sizes.cap_saved(1800, 1200), (720, 600))
        self.assertEqual(sizes.cap_saved(500, 400), (500, 400))
        self.assertEqual(sizes.cap_saved("900", "300"), (720, 300))

    def test_standard_is_not_huge(self):
        self.assertLessEqual(sizes.STANDARD_WIDTH, 800)
        self.assertLessEqual(sizes.STANDARD_HEIGHT, 700)


if __name__ == "__main__":
    unittest.main()
