# SPDX-License-Identifier: LGPL-2.1-or-later
# Tell FreeCAD which files NX-Style opens: STEP with parameters and PMI, Siemens NX parts and
# assemblies, Parasolid, JT and PLM XML. File > Open, File > Import, dropping a file on the
# window and the command line all go by this list.
import FreeCAD

FreeCAD.addImportType("STEP Parametric & PMI (*.step *.stp)", "nxstyle.step_import")
FreeCAD.addExportType("STEP Parametric & PMI (*.step *.stp)", "nxstyle.step_import")
FreeCAD.addImportType("Siemens NX (*.prt)", "nxstyle.nx_prt_import")
FreeCAD.addImportType("Parasolid (*.x_t *.x_b *.xmt_txt *.xmt_bin *.xmt *.p_t *.p_b *.xmp_txt *.xmp_bin)",
                      "nxstyle.nx_prt_import")
FreeCAD.addImportType("JT (*.jt)", "nxstyle.nx_prt_import")
FreeCAD.addImportType("PLM XML (*.plmxml *.prtxml)", "nxstyle.nx_prt_import")
FreeCAD.addExportType("Parasolid text (*.x_t *.xmt_txt)", "nxstyle.exchange_write")
FreeCAD.addExportType("Parasolid binary (*.x_b *.xmt_bin)", "nxstyle.exchange_write")
FreeCAD.addExportType("JT (*.jt)", "nxstyle.exchange_write")
FreeCAD.addExportType("PLM XML with JT parts (*.plmxml)", "nxstyle.exchange_write")
