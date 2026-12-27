# SPDX-License-Identifier: LGPL-2.1-or-later
# Register native Siemens NX (.prt) and Parasolid (.x_b / .x_t) file import
# hooks with FreeCAD so File > Open, File > Import, drag-and-drop and CLI
# opening treat them natively.
import FreeCAD

FreeCAD.addImportType("Siemens NX Part (*.prt)", "nxstyle.nx_prt_import")
FreeCAD.addImportType("Parasolid Binary (*.x_b *.xmt_bin)", "nxstyle.nx_prt_import")
FreeCAD.addImportType("Parasolid Text (*.x_t *.xmt_txt)", "nxstyle.nx_prt_import")
