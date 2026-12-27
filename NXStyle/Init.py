# SPDX-License-Identifier: LGPL-2.1-or-later
# Register first-class native STEP (parametric + PMI) and Siemens NX (.prt) /
# Parasolid (.x_b / .x_t) file handlers with FreeCAD so File > Open, File > Import,
# File > Export, drag-and-drop, and CLI opening treat them natively.
import FreeCAD

FreeCAD.addImportType("STEP Parametric & PMI (*.step *.stp)", "nxstyle.step_import")
FreeCAD.addExportType("STEP Parametric & PMI (*.step *.stp)", "nxstyle.step_import")
FreeCAD.addImportType("Siemens NX Part (*.prt)", "nxstyle.nx_prt_import")
FreeCAD.addImportType("Parasolid Binary (*.x_b *.xmt_bin)", "nxstyle.nx_prt_import")
FreeCAD.addImportType("Parasolid Text (*.x_t *.xmt_txt)", "nxstyle.nx_prt_import")
