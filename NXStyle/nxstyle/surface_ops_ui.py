# SPDX-License-Identifier: LGPL-2.1-or-later
"""Law Extension in files saved by NX-Style 0.2.0 (see sync_ui)."""

from . import direct_feature as df

ParametricLawExtensionProxy = df.legacy(
    lambda _o: df.LawExtension, refs={"Curve": ("Base", "EdgeName"), "Face": ("Base", "FaceName")},
    values={"StartLength": "LengthStart", "EndLength": "LengthEnd", "Angle": "AngleDeg", "Thickness": "Thickness"})
