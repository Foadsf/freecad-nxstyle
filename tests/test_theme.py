# SPDX-License-Identifier: LGPL-2.1-or-later
"""Theme colour tokens: one definition (theme.py), used by both stylesheets and the Python code."""

import os
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "NXStyle"))

from nxstyle import theme  # noqa: E402

PKG = Path(__file__).resolve().parents[1] / "NXStyle" / "nxstyle"
SHEETS = ("nx_theme.qss", "ribbon.qss")
LITERAL = re.compile(r"#[0-9A-Fa-f]{3,8}\b|rgba?\(|\b(?:white|black)\b")
# chrome/theme modules: their colours must come from theme.TOKENS (engineering colours elsewhere, such as
# PMI validity red or the graphics backgrounds, are not theme chrome)
CHROME_MODULES = ("shell.py", "ribbon.py", "finder.py", "plm.py",
                  "customize_ui.py", "measure_ui.py", "clip_ui.py")


def strip_comments(qss):
    return re.sub(r"/\*.*?\*/", "", qss, flags=re.S)


class Tokens(unittest.TestCase):
    def test_stylesheets_name_tokens_not_colours(self):
        for name in SHEETS:
            with self.subTest(sheet=name):
                text = strip_comments((PKG / "resources" / name).read_text(encoding="utf-8"))
                self.assertEqual(LITERAL.findall(text), [])
                self.assertTrue(theme.TOKEN_RE.search(text))

    def test_every_token_used_is_defined(self):
        for name in SHEETS:
            with self.subTest(sheet=name):
                filled = theme.stylesheet(name)            # raises on an unknown token
                self.assertNotIn("@nx-", strip_comments(filled))

    def test_unknown_token_is_an_error(self):
        with self.assertRaises(KeyError):
            theme.fill("QWidget { color: @nx-no-such-colour; }")

    def test_longer_token_names_are_not_cut_short(self):
        self.assertEqual(theme.fill("@nx-tint2 @nx-tint @nx-tintline-strong"),
                         f"{theme.TOKENS['tint2']} {theme.TOKENS['tint']} {theme.TOKENS['tintline-strong']}")

    def test_freecad_placeholders_filled(self):
        out = theme.fill_freecad("a { color: @ThemeAccentColor1; b: @ThemeAccentColor2; c: @ThemeAccentColor3 }")
        self.assertNotIn("@Theme", out)
        self.assertIn(theme.TOKENS["accent"], out)

    def test_values_are_colours(self):
        for variant in ("light", "dark"):
            for k, v in theme.VARIANTS[variant].items():
                with self.subTest(variant=variant, token=k):
                    self.assertRegex(v, r"^(#[0-9A-F]{6}|rgba\(\d+, \d+, \d+, \d+\))$")

    def test_dark_variant_has_the_same_tokens(self):
        self.assertEqual(set(theme.LIGHT), set(theme.DARK))

    def test_variant_switch_rewrites_tokens_in_place(self):
        tokens = theme.TOKENS
        try:
            self.assertEqual(theme.set_variant("dark"), "dark")
            self.assertIs(theme.TOKENS, tokens)          # readers of TOKENS follow
            self.assertEqual(theme.color("panel"), theme.DARK["panel"])
            self.assertIn(theme.DARK["accent"], theme.stylesheet("ribbon.qss"))
            self.assertIn(theme.LIGHT["accent"], theme.stylesheet("ribbon.qss", "light"))
        finally:
            theme.set_variant("light")
        self.assertEqual(theme.color("panel"), theme.LIGHT["panel"])
        with self.assertRaises(ValueError):
            theme.set_variant("sepia")

    def test_resolve_mode(self):
        self.assertEqual(theme.resolve_mode("dark"), "dark")
        self.assertEqual(theme.resolve_mode("system", system_dark=True), "dark")
        self.assertEqual(theme.resolve_mode("system", system_dark=False), "light")
        self.assertEqual(theme.resolve_mode("bogus", system_dark=True), "light")

    def test_readable_text_on_each_surface(self):
        def luminance(hex_color):
            channels = [int(hex_color[i:i + 2], 16) / 255 for i in (1, 3, 5)]
            linear = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
            return sum(c * weight for c, weight in zip(linear, (0.2126, 0.7152, 0.0722)))

        def contrast(a, b):
            lo, hi = sorted((luminance(a), luminance(b)))
            return (hi + 0.05) / (lo + 0.05)

        # Positive/negative controls exercise the same measurement as the palette.
        self.assertAlmostEqual(contrast("#000000", "#FFFFFF"), 21)
        self.assertLess(contrast("#FFFFFF", "#FFFFFF"), 4.5)
        for variant in ("light", "dark"):
            for text in ("text", "text-tab", "muted", "label", "accent", "error"):
                for surface in ("panel", "panel-alt", "chrome", "tint", "tint2"):
                    with self.subTest(variant=variant, text=text, surface=surface):
                        self.assertGreaterEqual(
                            contrast(theme.color(text, variant), theme.color(surface, variant)), 4.5)
            for surface in ("accent", "accent-hover", "accent-pressed"):
                with self.subTest(variant=variant, surface=surface):
                    self.assertGreaterEqual(
                        contrast(theme.color("on-accent", variant), theme.color(surface, variant)), 4.5)

    def test_chrome_modules_have_no_literal_colours(self):
        for name in CHROME_MODULES:
            with self.subTest(module=name):
                src = (PKG / name).read_text(encoding="utf-8")
                self.assertEqual(re.findall(r"[\"']#[0-9A-Fa-f]{6}[\"']", src), [])


if __name__ == "__main__":
    unittest.main()
