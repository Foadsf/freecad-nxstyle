# SPDX-License-Identifier: LGPL-2.1-or-later
"""Variable Radius Blend in files saved by NX-Style 0.2.0 (see sync_ui)."""

from . import direct_feature as df

ParametricVariableBlendProxy = df.legacy(lambda _o: df.VariableBlend, ["EdgeNames"],
                                         values={"StartRadius": "StartRadius", "EndRadius": "EndRadius"})
