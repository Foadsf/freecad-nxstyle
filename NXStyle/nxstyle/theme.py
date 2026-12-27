# SPDX-License-Identifier: LGPL-2.1-or-later
"""The NX theme's colours, light and dark, in one place.

The stylesheets (``nx_theme.qss``, ``ribbon.qss``) name a colour as ``@nx-<token>``; ``stylesheet()``
fills them in from the active variant when it loads the file. Python code that paints or styles a
widget reads TOKENS too: ``set_variant`` rewrites TOKENS in place, so every reader sees the active
variant and a colour is changed here and nowhere else. Original values in the spirit of the NX
light and dark themes; no Siemens assets.
"""

import os
import re

LIGHT = {
    # surfaces
    "chrome": "#F0F4F8",          # window background, bars, ribbon tab row
    "panel": "#FFFFFF",           # navigators, ribbon page, menus
    "panel-alt": "#F7F9FC",       # table headers
    "strip": "#E8EFF5",           # resource bar, inactive document tabs
    "overlay": "rgba(240, 244, 248, 245)",   # chrome over content (ribbon scroll arrows)
    # lines
    "line": "#D6E1EA",            # borders and separators
    "line-soft": "#E5EBF1",       # separators inside a page or menu
    "line-faint": "#EDF1F5",      # table column lines
    "line-disabled": "#E0E6ED",
    "field": "#BCCBD8",           # input and menu borders
    # text
    "text": "#243447",
    "text-tab": "#475569",        # ribbon tab labels
    "muted": "#526579",           # secondary text
    "label": "#526579",           # ribbon group labels
    "disabled": "#8B98A6",
    "disabled-menu": "#8B98A6",
    "on-accent": "#FFFFFF",       # text on the accent colour
    # accent and its tints
    "accent": "#086F7C",          # selected tab, focus, File button, cue line
    "accent-hover": "#075E69",
    "accent-pressed": "#064E59",
    "contextual": "#077C89",      # contextual ribbon tabs (Sketch)
    "tint": "#EAF5F6",            # hover
    "tint-strip": "#DDEEF1",      # hover on the resource bar
    "tint2": "#D5ECEF",           # pressed / selected
    "tintline": "#95C6CC",        # hover border
    "tintline-strong": "#5CABB5",  # pressed border
    "error": "#C62828",           # cue-line refusals
}

# FreeCAD fills these placeholders when it loads one of its own stylesheets; an unfilled one makes Qt
# drop the rules around it. NXStyle fills them with the NX accent tints.
FREECAD_PLACEHOLDERS = {"@ThemeAccentColor1": "accent", "@ThemeAccentColor2": "tintline",
                        "@ThemeAccentColor3": "tint2"}

TOKEN_RE = re.compile(r"@nx-([a-z0-9]+(?:-[a-z0-9]+)*)")
RESOURCES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "resources")
_RAW_CACHE = {}
_SHEET_CACHE = {}


def color(name, variant=None):
    return VARIANTS[variant][name] if variant else TOKENS[name]


def fill(text, variant=None):
    """Replace every @nx-<token> in a stylesheet; an unknown token is an error, not a silent gap."""
    tokens = VARIANTS[variant] if variant else TOKENS
    def sub(m):
        try:
            return tokens[m.group(1)]
        except KeyError:
            raise KeyError(f"unknown theme token @nx-{m.group(1)}") from None
    return TOKEN_RE.sub(sub, text)


def fill_freecad(text, variant=None):
    """FreeCAD's own @ThemeAccentColorN placeholders, filled with the NX tints."""
    tokens = VARIANTS[variant] if variant else TOKENS
    for placeholder, token in FREECAD_PLACEHOLDERS.items():
        text = text.replace(placeholder, tokens[token])
    return text


def stylesheet(name, variant=None):
    """A stylesheet from resources/ with its tokens filled in for a variant (default: active)."""
    resolved = variant or _variant
    key = (name, resolved)
    cached = _SHEET_CACHE.get(key)
    if cached is not None:
        return cached
    raw = _RAW_CACHE.get(name)
    if raw is None:
        with open(os.path.join(RESOURCES, name), encoding="utf-8") as f:
            raw = f.read()
        _RAW_CACHE[name] = raw
    filled = fill(raw, resolved)
    _SHEET_CACHE[key] = filled
    return filled


# The dark variant: same tokens, dark surfaces. The accent is bright enough to read as text on a
# dark panel, so text on the accent (the File button) is dark, not white; both pairings keep the
# 4.5:1 contrast the light theme has (tests/test_theme.py checks both variants).
DARK = {
    "chrome": "#1E242C",
    "panel": "#262E38",
    "panel-alt": "#2C3541",
    "strip": "#232B34",
    "overlay": "rgba(30, 36, 44, 245)",
    "line": "#3A4654",
    "line-soft": "#333E4A",
    "line-faint": "#2E3844",
    "line-disabled": "#39434E",
    "field": "#4A5866",
    "text": "#E6EDF3",
    "text-tab": "#C2D2DE",
    "muted": "#B7C9D6",
    "label": "#B7C9D6",
    "disabled": "#7C8B99",
    "disabled-menu": "#7C8B99",
    "on-accent": "#0B2229",
    "accent": "#4CC4D4",
    "accent-hover": "#63D2E0",
    "accent-pressed": "#35B6C6",
    "contextual": "#63D2E0",
    "tint": "#2E3D47",
    "tint-strip": "#31424E",
    "tint2": "#2A3F4A",
    "tintline": "#3E7C8A",
    "tintline-strong": "#4FA3B3",
    "error": "#FFA79E",
}

VARIANTS = {"light": LIGHT, "dark": DARK}
MODES = ("light", "dark", "system")     # the user's choice; "system" follows the OS colour scheme
_variant = "light"
TOKENS = dict(LIGHT)                    # the active variant, rewritten in place by set_variant


def variant():
    """The active variant: "light" or "dark"."""
    return _variant


def set_variant(name):
    """Make "light"/"dark" active. TOKENS is rewritten in place (same dict object), so modules
    that read theme.TOKENS[...] when they paint follow without re-importing. Returns the variant."""
    global _variant
    if name not in VARIANTS:
        raise ValueError(f"unknown theme variant {name!r}")
    _variant = name
    TOKENS.clear()
    TOKENS.update(VARIANTS[name])
    return name


def resolve_mode(mode, system_dark=False):
    """The variant a mode ("light"/"dark"/"system") means now; unknown modes read as light, so a
    hand-edited setting cannot leave the shell unstyled."""
    if mode == "dark" or (mode == "system" and system_dark):
        return "dark"
    return "light"
