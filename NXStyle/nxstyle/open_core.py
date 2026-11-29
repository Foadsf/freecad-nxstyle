# SPDX-License-Identifier: LGPL-2.1-or-later
"""What opening a part file should show (no FreeCAD needed).

NX opens a part with its model on screen. FreeCAD shows the shapes an .FCStd file carries as cached B-rep
(``*.brp``) and recomputes nothing on open. A file written without them (a Document.xml-only .FCStd, as
scripts and generators write it) therefore opens with every feature's shape null and an empty 3D view,
measured in FreeCAD 1.1.4 on a 131-feature enclosure: 131 of 131 null after load, all built by one
recompute. A file FreeCAD saved always carries the shapes of its features, so such a document is the
only kind this rebuilds; a normal file opens exactly as FreeCAD stored it.
"""

SHAPE_PREFIXES = ("Part::", "PartDesign::")
CONTAINERS = ("PartDesign::Body",)      # a Body's shape is its Tip's: not evidence on its own


def shape_features(doc):
    """The document's features whose own geometry FreeCAD caches in the file."""
    found = []
    for obj in getattr(doc, "Objects", ()):
        type_id = getattr(obj, "TypeId", "")
        if type_id.startswith(SHAPE_PREFIXES) and type_id not in CONTAINERS and hasattr(obj, "Shape"):
            found.append(obj)
    return found


def needs_rebuild_on_open(doc):
    """True for a document read from a file that carried no cached shapes: it has features with
    geometry and every one of them is null, so its 3D view stays empty until a recompute."""
    if not getattr(doc, "FileName", ""):
        return False                     # a new document: nothing was loaded
    feats = shape_features(doc)
    if not feats:
        return False                     # a drawing, a spreadsheet, an assembly of links...
    try:
        return all(f.Shape.isNull() for f in feats)
    except Exception:
        return False
