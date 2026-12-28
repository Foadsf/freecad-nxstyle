# SPDX-License-Identifier: LGPL-2.1-or-later
"""Synchronous features in files saved by NX-Style 0.2.0. FreeCAD looks a feature's class up by this module and these
names when it opens such a file; it becomes the same feature of direct_feature, which is drawn and can be edited."""

from . import direct_feature as df

_TO = {"Replacement": ("TargetObject", "TargetFace")}

ParametricPullFaceProxy = df.legacy(
    lambda obj: df.OffsetRegion if getattr(obj, "Mode", "") == "offset_region" else df.PullFace,
    ["FaceNames"], values={"Distance": "Distance"})
ParametricResizeHoleProxy = df.legacy(lambda _o: df.ResizeFace, ["FaceName"], values={"Diameter": "TargetDiameter"})
ParametricReplaceFaceProxy = df.legacy(lambda _o: df.ReplaceFace, ["SourceFace"], _TO, {"Offset": "Offset"})
ParametricResizeBlendProxy = df.legacy(lambda _o: df.ResizeBlend, ["FaceName"], values={"Radius": "TargetRadius"})
ParametricMakeCoplanarProxy = df.legacy(lambda _o: df.MakeCoplanar, ["MoveFace"], _TO, {"Offset": "Offset"})
ParametricMakeCoaxialProxy = df.legacy(lambda _o: df.MakeCoaxial, ["MoveFace"],
                                       {"Stationary": ("TargetObject", "TargetFace")})
