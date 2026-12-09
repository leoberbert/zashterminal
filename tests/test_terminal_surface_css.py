"""The header, tab strip and rail column are painted like the terminal."""

import threading
import unittest
from unittest.mock import Mock, patch

from zashterminal.utils.theme_engine import ThemeEngine

SCHEME = {
    "background": "#0a0a19",
    "foreground": "#c1c1c5",
    "headerbar_background": "#202030",
    "accent": "#EC2C4D",
    "selection_foreground": "#000000",
}

SURFACE_SELECTORS = (
    "headerbar.main-header-bar",
    ".zash-tabstrip",
    ".zash-rail-column",
)


class TerminalAlphaParamTests(unittest.TestCase):
    def test_terminal_alpha_defaults_to_opaque(self):
        self.assertEqual(ThemeEngine.get_theme_params(SCHEME)["terminal_alpha"], 1.0)

    def test_terminal_alpha_is_passed_through_and_clamped(self):
        for given, expected in ((0.6, 0.6), (1.7, 1.0), (-0.3, 0.0)):
            params = ThemeEngine.get_theme_params(SCHEME, terminal_alpha=given)
            self.assertEqual(params["terminal_alpha"], expected)


class SurfaceCssTests(unittest.TestCase):
    def css(self, alpha, modern):
        params = ThemeEngine.get_theme_params(SCHEME, terminal_alpha=alpha)
        with patch.object(ThemeEngine, "_supports_modern_css", return_value=modern):
            return ThemeEngine._get_surface_css(params)

    def test_opaque_terminal_gives_the_plain_terminal_background(self):
        for modern in (True, False):
            css = self.css(1.0, modern)
            for selector in SURFACE_SELECTORS:
                self.assertIn(selector, css)
            self.assertIn("background-color: #0a0a19;", css)
            self.assertNotIn("color-mix", css)
            self.assertNotIn("alpha(", css)

    def test_transparent_terminal_mixes_the_alpha_with_modern_css(self):
        css = self.css(0.5, True)
        self.assertIn("color-mix(in srgb, #0a0a19 50.0%, transparent)", css)

    def test_transparent_terminal_uses_gtk_alpha_with_legacy_css(self):
        css = self.css(0.5, False)
        self.assertNotIn("color-mix", css)
        self.assertIn("alpha(#0a0a19, 0.500)", css)

    def test_surface_rule_is_part_of_the_generated_app_css(self):
        params = ThemeEngine.get_theme_params(SCHEME, terminal_alpha=0.4)
        with patch.object(ThemeEngine, "_supports_modern_css", return_value=True):
            full = ThemeEngine.generate_app_css(params, "terminal")
        self.assertIn(".zash-rail-column", full)
        self.assertIn("40.0%", full)

    def test_the_header_card_is_the_window_handle_not_the_whole_bar(self):
        # With header transparency on, only the window handle takes the header
        # color; the bar around the card is the terminal surface.
        params = ThemeEngine.get_theme_params(SCHEME, transparency=40)
        with patch.object(ThemeEngine, "_supports_modern_css", return_value=True):
            css = ThemeEngine._get_headerbar_css(params, "terminal")
        self.assertIn("headerbar.main-header-bar > windowhandle,", css)
        self.assertNotIn("window headerbar.main-header-bar,", css)


class ManagerTerminalAlphaTests(unittest.TestCase):
    """SettingsManager hands the terminal's own opacity to the theme engine."""

    @classmethod
    def setUpClass(cls):
        try:
            from zashterminal.settings.manager import SettingsManager
        except Exception as exc:  # no GTK in this environment
            raise unittest.SkipTest(f"SettingsManager unavailable: {exc}")
        cls.manager_class = SettingsManager

    def manager(self, transparency):
        m = self.manager_class.__new__(self.manager_class)
        m._lock = threading.RLock()
        m._settings = {"color_scheme": 0, "gtk_theme": "terminal",
                       "transparency": transparency, "headerbar_transparency": 0}
        m.custom_schemes = {}
        m._wallpaper_checked = None
        m._wallpaper_active = None
        m._theme_css_cache = {}
        m._provider_attached = True
        m._modern_css_supported = True
        m._app_css_provider = Mock()
        m.logger = Mock()
        m.get_color_scheme_data = lambda: dict(SCHEME)
        m._min_ui_luminance = lambda: 0.05
        return m

    def alpha_given_to_engine(self, transparency):
        m = self.manager(transparency)
        with patch("zashterminal.settings.manager.Gdk.Display.get_default",
                   return_value=Mock()), \
                patch.object(ThemeEngine, "get_theme_params",
                             wraps=ThemeEngine.get_theme_params) as spy:
            m._update_app_theme_css()
        return spy.call_args.kwargs["terminal_alpha"]

    def test_no_terminal_transparency_means_opaque_surfaces(self):
        self.assertEqual(self.alpha_given_to_engine(0), 1.0)

    def test_terminal_transparency_is_converted_like_the_terminal_does(self):
        m = self.manager(30)
        expected = m._calculate_adaptive_alpha(SCHEME["background"], 30)
        alpha = self.alpha_given_to_engine(30)
        self.assertEqual(alpha, expected)
        self.assertLess(alpha, 1.0)


if __name__ == "__main__":
    unittest.main()
