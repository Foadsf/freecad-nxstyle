# SPDX-License-Identifier: LGPL-2.1-or-later
"""Divide Face and Emboss in files saved by NX-Style 0.2.0 (see sync_ui)."""

from . import design_shape
from . import direct_feature as df


def _crossed(base, old):
    """0.2.0 divided every face the divider crossed when no face was named."""
    return design_shape.crossed(base.Shape, old["Divider"].Shape) if old.get("Divider") is not None else []


def _under(base, old):
    """and embossed the nearest face when none was named."""
    return [design_shape.face_under(base.Shape, old["Profile"].Shape)] if old.get("Profile") is not None else []


ParametricDivideFaceProxy = df.legacy(lambda _o: df.DivideFace, ["FaceName"], {"Dividers": ("Divider", None)},
                                      guess=_crossed)
ParametricEmbossProxy = df.legacy(lambda _o: df.Emboss, ["TargetFace"], {"Section": ("Profile", None)},
                                  {"Height": "Depth", "Draft": "DraftAngle"}, guess=_under)
