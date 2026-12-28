# SPDX-License-Identifier: LGPL-2.1-or-later
"""The documentation's pictures, all with one look (docs: writing-docs.adoc, Pictures).

part():   the graphics window alone, 1600 x 1000: the model in Trimetric, filling the picture, its parts in the colours
          of FINISHES, on the studio background. For what a tutorial makes.
window(): the whole main window as the user sees it, with the model fitted when it is small or cut off. For commands
          and dialogs.

Both draw with FreeCAD's own 3D view. What they change for the picture (colours, a finer mesh, hidden sketches and
datums, the camera) is put back afterwards, so the document is as the user's steps left it.
"""

import os
import re

import FreeCAD as App
import FreeCADGui as Gui

from . import pmi_views
from .qt import QtWidgets

SIZE = (1600, 1000)
MARGIN = 0.09                       # clear space round the model, as a share of the picture
FINISHES = {
    "blue": "#5B93BD", "orange": "#E0923A", "steel": "#C3CAD0", "brass": "#D0AC58", "teal": "#3F9C98",
    "graphite": "#66717B", "red": "#C2604F", "green": "#7DA45C", "sand": "#D9CDB4",
}
ORDER = ("blue", "orange", "steel", "brass", "teal", "graphite", "red", "green", "sand")
HIDDEN = ("Sketcher::SketchObject", "App::Origin", "App::OriginFeature", "PartDesign::Plane", "PartDesign::Line",
          "PartDesign::Point", "PartDesign::CoordinateSystem", "App::LocalCoordinateSystem", "App::DatumElement",
          "PartDesign::ShapeBinder", "PartDesign::SubShapeBinder")


def colour(name):
    """A finish's name, or #RRGGBB, as FreeCAD's (r, g, b)."""
    text = FINISHES.get(name, name)
    return tuple(int(text[i:i + 2], 16) / 255 for i in (1, 3, 5))


def pump(times=15):
    for _ in range(times):
        QtWidgets.QApplication.processEvents()


def extents(points, right, up):
    """(centre right, centre up, width, height) of points seen along right x up."""
    rs = [p[0] * right[0] + p[1] * right[1] + p[2] * right[2] for p in points]
    us = [p[0] * up[0] + p[1] * up[1] + p[2] * up[2] for p in points]
    return (min(rs) + max(rs)) / 2, (min(us) + max(us)) / 2, max(rs) - min(rs), max(us) - min(us)


def camera_height(width, height, size=SIZE, margin=MARGIN):
    """The view height of an orthographic camera that shows width x height inside the margin."""
    return max(height, width * size[1] / size[0], 1e-6) / (1.0 - 2.0 * margin)


def small_or_cut(width, height, view_width, view_height):
    """Whether something width x height is lost in, or cut off by, a view of this size."""
    share = max(width / max(view_width, 1e-9), height / max(view_height, 1e-9))
    return share < 0.75 or share > 1.0


# ------------------------------------------------------------------ what is in the view
def shown(obj):
    try:
        return bool(obj.ViewObject.Visibility)
    except Exception:
        return False


def is_helper(obj):
    """Not part of the finished model: sketches, datums, and an assembly's joints with the markers they draw."""
    return any(obj.isDerivedFrom(t) for t in HIDDEN) or hasattr(obj, "JointType") or hasattr(obj, "ObjectToGround")


def models(doc):
    """The visible objects that carry the document's solids: a body once, an assembly's components each."""
    import Part
    out = []

    def add(obj):
        if not shown(obj) or is_helper(obj):
            return
        if obj.isDerivedFrom("App::Part") or obj.isDerivedFrom("App::DocumentObjectGroup"):
            for child in obj.Group:
                add(child)
            return
        try:
            if Part.getShape(obj).Faces:
                out.append(obj)
        except Exception:
            pass
    for obj in doc.Objects:                   # not doc.RootObjects: an assembly that a solution refers to is not one
        if obj.getParentGroup() is None and obj.getParentGeoFeatureGroup() is None:
            add(obj)
    return out


def world_shape(obj):
    """obj's shape where it stands in the document, through the assemblies it is in."""
    import Part
    shape = Part.getShape(obj).copy()
    try:
        shape.Placement = obj.getGlobalPlacement()
    except Exception:
        pass
    return shape


def points(doc):
    """Points on the outline of everything drawn: the parts' edges, point clouds and the PMI's labels."""
    out = []
    for obj in models(doc):
        shape = world_shape(obj)
        edges = shape.Edges
        if not edges or len(edges) > 4000:
            bb = shape.BoundBox
            out += [(x, y, z) for x in (bb.XMin, bb.XMax) for y in (bb.YMin, bb.YMax) for z in (bb.ZMin, bb.ZMax)]
            continue
        for e in edges:
            try:
                out += [tuple(p) for p in e.discretize(12)]
            except Exception:
                out += [tuple(v.Point) for v in e.Vertexes]
    for obj in doc.Objects:
        if obj.isDerivedFrom("Points::Feature") and shown(obj):
            cloud = obj.Points.Points
            out += [tuple(p) for p in cloud[::max(1, len(cloud) // 2000)]]
    from . import pmi_draw, pmi_ui
    for p in pmi_ui.all_pmi(doc):
        if not shown(p):
            continue
        scene = pmi_draw.scene(p)
        if scene:
            plane, (w, h), c = scene["plane"], scene["size"], scene["label"]
            out += [tuple(c + plane.r * (w * i / 2) + plane.u * (h * j / 2)) for i in (-1, 1) for j in (-1, 1)]
            out += [tuple(q) for line in scene["lines"] for q in line]
    return out


def _source(obj):
    """What a component shows: the part a link stands for."""
    seen = obj
    for _ in range(8):
        nxt = getattr(seen, "LinkedObject", None)
        if nxt is None:
            return seen
        seen = nxt[0] if isinstance(nxt, tuple) else nxt
    return seen


def _painted(obj):
    """The view objects whose colour is seen for obj: itself, and a body's features."""
    out = [obj.ViewObject]
    if obj.isDerivedFrom("PartDesign::Body"):
        out += [f.ViewObject for f in obj.Group if f.isDerivedFrom("PartDesign::Feature")]
    elif obj.isDerivedFrom("App::Part"):
        out = [v for child in obj.Group if shown(child) for v in _painted(child)]
    return [v for v in out if "ShapeAppearance" in v.PropertiesList]


class _Kept:
    """Properties changed for a picture, put back after it."""

    def __init__(self):
        self.values = []

    def set(self, view_object, name, value):
        if name in view_object.PropertiesList:
            self.values.append((view_object, name, getattr(view_object, name)))
            setattr(view_object, name, value)

    def restore(self):
        for view_object, name, value in reversed(self.values):
            try:
                setattr(view_object, name, value)
            except Exception:
                pass


def unpainted(rgb, default):
    """Whether a part has the colour of new parts, so nobody gave it one. default: the preference, 0xRRGGBBAA."""
    return all(abs(c - (default >> shift & 255) / 255) < 0.01 for c, shift in zip(rgb, (24, 16, 8)))


FINE_PARTS = 40         # with more parts a finer mesh of each costs more memory than a replay may use, and shows less


def finish(doc, finishes=None, keep=None, plain=False):
    """Colour the parts: finishes maps a label (or the start of one) to a finish; the others take ORDER's in turn, one
    colour for every copy of a part. A part whose faces have their own colours keeps them. plain: only colour the parts
    that nobody gave a colour, and leave the mesh."""
    keep = keep or _Kept()
    parts = models(doc)
    fine = not plain and len(parts) <= FINE_PARTS
    given, by_source = dict(finishes or {}), {}
    order = [c for c in ORDER if c not in given.values()] or list(ORDER)
    new = App.ParamGet("User parameter:BaseApp/Preferences/View").GetUnsigned("DefaultShapeColor", 0xCCCCCCFF)
    for obj in parts:
        src = _source(obj)
        name = next((c for key, c in given.items() if obj.Label.startswith(key) or src.Label.startswith(key)), None)
        if name is None:
            name = by_source.setdefault((src.Document.Name, src.Name), order[len(by_source) % len(order)])
        for vo in _painted(src):
            if len(vo.ShapeAppearance) > 1 or plain and not unpainted(vo.ShapeAppearance[0].DiffuseColor, new):
                continue
            rgb = colour(name)
            keep.set(vo, "ShapeAppearance", (App.Material(
                DiffuseColor=rgb, AmbientColor=tuple(0.6 * c for c in rgb), SpecularColor=(0.55, 0.55, 0.55),
                Shininess=0.55),))
            if fine:
                keep.set(vo, "AngularDeflection", 5.0)
                keep.set(vo, "Deviation", 0.05)
    return keep


# ------------------------------------------------------------------ the pictures
def aim(view, doc, look, size=SIZE, margin=MARGIN):
    """Point an orthographic camera at the document: look is a standard view's name, a (direction, up) pair or None for
    the direction it has. The model fills the picture."""
    view.setCameraType("Orthographic")
    if look is not None:
        view.setCameraOrientation(pmi_views.quaternion(*(pmi_views.STANDARD[look] if isinstance(look, str) else look)))
    pump()
    pts = points(doc)
    if not pts:
        view.fitAll()
        return
    turn = App.Rotation(*view.getCameraOrientation().Q)
    right, up, back = (turn.multVec(App.Vector(*v)) for v in ((1, 0, 0), (0, 1, 0), (0, 0, 1)))
    cr, cu, w, h = extents(pts, tuple(right), tuple(up))
    depth = [App.Vector(*p).dot(back) for p in pts]
    reach = max(max(depth) - min(depth), w, h)
    cam = view.getCameraNode()
    at = right * cr + up * cu + back * (max(depth) + reach)
    cam.position.setValue(at.x, at.y, at.z)
    cam.focalDistance.setValue(reach + (max(depth) - min(depth)) / 2)
    cam.height.setValue(camera_height(w, h, size, margin))
    pump()


def part(path, look="Trimetric", finishes=None, size=SIZE, margin=MARGIN, hide=(), doc=None):
    """The model alone, in the pictures' look. hide: labels left out."""
    doc = doc or App.ActiveDocument
    view = Gui.getDocument(doc.Name).ActiveView
    camera, keep = view.getCamera(), _Kept()
    try:
        for obj in doc.Objects:
            if shown(obj) and (obj.Label in hide or is_helper(obj)):
                keep.set(obj.ViewObject, "Visibility", False)
        finish(doc, finishes, keep)
        aim(view, doc, look, size, margin)
        view.saveImage(path, size[0], size[1], "Current")
    finally:
        keep.restore()
        view.setCamera(camera)
        pump()
    return os.path.exists(path)


def navigator_width(mw, share=0.29):
    """Dialogs with wide contents push the dock at the left open; bring it back to its usual width."""
    from .qt import QtCore
    for _ in range(4):                      # a dialog just closed holds its width until its tab is laid out again
        wide = [d for d in mw.findChildren(QtWidgets.QDockWidget)
                if d.isVisible() and not d.isFloating() and mw.dockWidgetArea(d) == QtCore.Qt.LeftDockWidgetArea
                and d.width() > (share + 0.03) * mw.width()]
        if not wide:
            return True
        mw.resizeDocks(wide, [int(share * mw.width())] * len(wide), QtCore.Qt.Horizontal)
        pump()
    App.Console.PrintLog("Pictures: the left dock stays " + ", ".join(
        f"{d.width()} px ({d.objectName()}, at least {d.minimumSizeHint().width()})" for d in wide) + "\n")
    return False


def window(path, fit=True, widget=None):
    """The main window as the user sees it, parts without a colour of their own in the pictures' colours; fit: the
    model fitted first when it is small in the view or cut off."""
    mw = Gui.getMainWindow()
    view = getattr(Gui.ActiveDocument, "ActiveView", None)
    camera, keep = None, _Kept()
    if widget is None:
        navigator_width(mw)
        if hasattr(view, "getCameraNode"):
            finish(App.ActiveDocument, keep=keep, plain=True)
    if fit and widget is None and hasattr(view, "getCameraNode") and not editing():
        cam, doc = view.getCameraNode(), App.ActiveDocument
        if hasattr(cam, "height"):
            pts = points(doc)
            w, h = view.getSize()
            if pts and w > 0 and h > 0:
                turn = App.Rotation(*view.getCameraOrientation().Q)
                right, up = (tuple(turn.multVec(App.Vector(*v))) for v in ((1, 0, 0), (0, 1, 0)))
                _, _, wide, tall = extents(pts, right, up)
                height = cam.height.getValue() * max(1.0, h / w)
                if small_or_cut(wide, tall, height * w / h, height):
                    camera = view.getCamera()
                    aim(view, doc, None, (w, h), 0.1)
    try:
        for _ in range(3):
            Gui.updateGui()
            pump()
        return (widget or mw).grab().save(path)
    finally:
        keep.restore()
        if camera is not None:
            view.setCamera(camera)
            pump()


def editing():
    """Whether something is being edited in the view; an active assembly is not, FreeCAD only keeps it open."""
    inside = Gui.ActiveDocument.getInEdit()
    return inside is not None and getattr(getattr(inside, "Object", None), "TypeId", "") != "Assembly::AssemblyObject"


def is_result(doc=None):
    """Whether the window shows a finished state worth a part() picture: a model, no dialog, no sketch being edited."""
    doc = doc or App.ActiveDocument
    try:
        return doc is not None and Gui.Control.activeDialog() in (None, False) and \
            not editing() and hasattr(Gui.ActiveDocument.ActiveView, "getCameraNode") and \
            not Gui.Selection.getSelection() and bool(models(doc))
    except Exception:
        return False


def beside(path):
    """The name of the part() picture that goes with a window() picture."""
    return re.sub(r"\.png$", "-part.png", path)
