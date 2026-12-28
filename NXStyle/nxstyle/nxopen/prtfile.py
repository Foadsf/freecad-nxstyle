# SPDX-License-Identifier: LGPL-2.1-or-later
"""Opening a part or assembly written by Siemens NX: the .FCStd beside it is made from the .prt.

``nx_prt_import`` reads the file.  The result holds the bodies and the components, not the features.
"""

import os

import FreeCAD as App

from .core import NXException, notes


def convert(path):
    """Write the .FCStd beside the .prt; returns its path."""
    from .. import nx_prt_import

    out = os.path.splitext(path)[0] + ".FCStd"
    if os.path.exists(out):
        raise NXException(f"{out} is there already")
    was = App.ActiveDocument
    doc = App.newDocument("NXPart", os.path.splitext(os.path.basename(path))[0], True, True)
    try:
        report = nx_prt_import.import_into_document(doc, path)
        doc.saveAs(out)
    except Exception as err:
        raise NXException(f"{os.path.basename(path)} cannot be opened: {err}") from None
    finally:
        App.closeDocument(doc.Name)
        if was is not None:
            App.setActiveDocument(was.Name)
    text = f"{os.path.basename(path)} was converted to {out}: its bodies and components, without its features"
    if report.missing:
        text += ". INCOMPLETE, not read: " + "; ".join(report.missing)
    notes.add(text)
    return out
