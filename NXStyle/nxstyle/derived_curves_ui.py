# SPDX-License-Identifier: LGPL-2.1-or-later
"""Derived curves in files saved by NX-Style 0.2.0 (see sync_ui): one class and a Mode, now a feature per kind."""

from . import direct_feature as df


class ParametricDerivedCurvesProxy(df.Legacy):
    REFS = {"Faces": ("Base", "FaceName"), "Curves": ("CurveSource", None), "Objects": ("Base", None)}
    VALUES = {"Number": "Count"}

    def choose(self, obj):
        return {"section": df.SectionCurve, "project": df.ProjectCurve}.get(obj.Mode, df.IsoparametricCurve)

    def convert(self, obj, old):
        if old["Mode"] in ("iso_u", "iso_v"):
            obj.Direction = old["Mode"][-1].upper()
        elif old["Direction"].Length > 1e-9:
            setattr(obj, "Normal" if old["Mode"] == "section" else "Along", old["Direction"])
