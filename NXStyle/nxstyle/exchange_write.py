# SPDX-License-Identifier: LGPL-2.1-or-later
"""FreeCAD's File > Export and Save Back for Parasolid, JT and PLM XML files.

What is shown is what is written: visible bodies, sheets, meshes and assemblies.  Every
file is written beside its destination, read back with the readers of this add-on and
compared with the document; only then does it take the place of an older file.

An NX ``.prt`` cannot be written, as NX does not publish how it stores its objects.  Save
Back puts a Parasolid file beside it, which NX opens.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import math
import os
import re
import tempfile
from pathlib import Path

import FreeCAD as App

from . import exchange_occt, exchange_read, jt_write, plmxml_write, xt_write
from .exchange_model import ExchangeError, IDENTITY, is_rigid, multiply

#: Extension -> what is written.  Partition files (.p_t, .xmp_txt) hold a history that only Parasolid can make.
FORMATS = {".x_t": "Parasolid text", ".xmt_txt": "Parasolid text", ".x_b": "Parasolid binary", ".xmt_bin": "Parasolid binary",
           ".jt": "JT", ".plmxml": "PLM XML"}
FILTERS = (("Parasolid text", (".x_t", ".xmt_txt")), ("Parasolid binary", (".x_b", ".xmt_bin")), ("JT", (".jt",)),
           ("PLM XML with JT parts", (".plmxml",)))
ANGLE = 15.0                # degrees between neighbouring facets


@dataclass(eq=False)
class Leaf:
    """One object with a shape or facets, in its own coordinates."""

    name: str
    shape: object = None
    mesh: object = None
    colors: list | None = None          # for each face
    color: tuple | None = None
    density: float | None = None


@dataclass(eq=False)
class Part:
    name: str
    leaves: list
    properties: dict = field(default_factory=dict)


@dataclass(eq=False)
class Assembly:
    name: str
    children: list                      # (Part or Assembly, matrix in mm, name)
    properties: dict = field(default_factory=dict)


class Report:
    def __init__(self, path: str) -> None:
        self.path = path
        self.files: list = []
        self.left_out: list = []
        self.notes: list = []
        self.counts: dict = {}

    def leave(self, text: str) -> None:
        if text not in self.left_out:
            self.left_out.append(text)

    def note(self, text: str) -> None:
        if text not in self.notes:
            self.notes.append(text)

    def text(self) -> str:
        what = ", ".join(f"{n} {kind}" for kind, n in self.counts.items() if n)
        lines = [f"Saved {self.path}", f"Format: {FORMATS[Path(self.path).suffix.lower()]}",
                 f"Written, read back and compared: {what}"]
        if len(self.files) > 1:
            lines.append(f"Files: {len(self.files)}, all in {os.path.dirname(self.path)}")
        for title, texts in (("Not written:", self.left_out), ("Good to know:", self.notes)):
            if texts:
                lines += ["", title] + [f"  - {t}" for t in texts]
        return "\n".join(lines)


# ------------------------------------------------------------------ what the document shows

_CONTAINERS = ("App::Part", "Assembly::AssemblyObject")


def _is_container(obj) -> bool:
    return any(obj.isDerivedFrom(t) for t in _CONTAINERS)


def _is_link(obj) -> bool:
    return obj.isDerivedFrom("App::Link") or obj.isDerivedFrom("App::LinkElement")


def _has_faces(obj) -> bool:
    shape = getattr(obj, "Shape", None)
    return shape is not None and hasattr(shape, "Faces") and not shape.isNull() and bool(shape.Faces)


def _is_leaf(obj) -> bool:
    return obj.isDerivedFrom("Mesh::Feature") or _has_faces(obj)


def _matrix(placement) -> tuple:
    return tuple(float(v) for v in placement.toMatrix().A)


class _Collector:
    def __init__(self, report: Report) -> None:
        self.report = report
        self.done: dict = {}

    def shown(self, doc) -> list:
        """The visible objects that are inside nothing else."""
        out = []
        for obj in doc.Objects:
            if not obj.Visibility or obj.getParentGeoFeatureGroup() is not None or obj.getParentGroup() is not None:
                continue
            if not App.GuiUp and self._used(obj):
                continue
            out.append(obj)
        return out

    @staticmethod
    def _used(obj) -> bool:
        """Without a window nothing hides the inputs of a feature, so they are told by who uses them."""
        return any(user.isDerivedFrom("Part::Feature") and not _is_link(user) and _has_faces(user) for user in obj.InList)

    def placed(self, obj, whole=False) -> list:
        """[(item, matrix, name)] of an object; ``whole`` counts the containers around it."""
        if not obj.Visibility and not whole:
            return []
        if _is_link(obj):
            return self._linked(obj, whole)
        if obj.isDerivedFrom("App::DocumentObjectGroup"):
            return [p for child in obj.Group for p in self.placed(child)]
        if not _is_container(obj) and not _is_leaf(obj):
            if getattr(obj, "Shape", None) is not None and hasattr(obj.Shape, "Edges") and not obj.Shape.isNull() and obj.Shape.Edges:
                self.report.leave(f"{obj.Label}: curves and sketches without a face")
            return []
        item = self.item(obj)
        return [(item, self._where(obj, whole), obj.Label)] if item is not None else []

    @staticmethod
    def _where(obj, whole) -> tuple:
        if whole and hasattr(obj, "getGlobalPlacement"):
            return _matrix(obj.getGlobalPlacement())
        return _matrix(obj.Placement) if hasattr(obj, "Placement") else IDENTITY

    def _linked(self, link, whole) -> list:
        target = link.LinkedObject
        if target is None:
            self.report.leave(f"{link.Label}: the object it links to is missing")
            return []
        while _is_link(target) and target.LinkedObject is not None:
            target = target.LinkedObject
        if not _is_container(target) and not _is_leaf(target):
            self.report.leave(f"{link.Label}: a link to something without a shape")
            return []
        item = self.item(target)
        if item is None:
            return []
        place = self._where(link, whole)
        inner = _matrix(target.Placement) if getattr(link, "LinkTransform", False) else IDENTITY
        scale = getattr(link, "ScaleVector", None)
        if scale is not None and tuple(scale) != (1.0, 1.0, 1.0):
            inner = multiply((scale.x, 0, 0, 0, 0, scale.y, 0, 0, 0, 0, scale.z, 0, 0, 0, 0, 1.0), inner)
        count = getattr(link, "ElementCount", 0)
        if count:
            places = list(getattr(link, "PlacementList", ())) or [App.Placement()] * count
            return [(item, multiply(multiply(place, _matrix(p)), inner), f"{link.Label} {i + 1}") for i, p in enumerate(places[:count])]
        return [(item, multiply(place, inner), link.Label)]

    def item(self, obj):
        """The part or assembly an object is, in its own coordinates."""
        key = (obj.Document.Name, obj.Name)
        if key in self.done:
            if self.done[key] is self:
                raise ExchangeError(f"{obj.Label} contains itself.")
            return self.done[key]
        self.done[key] = self
        self.done[key] = made = self._container(obj) if _is_container(obj) else self._leaf(obj)
        return made

    def _container(self, obj):
        direct = [c for c in obj.Group if c.Visibility]
        children = [p for c in direct for p in self.placed(c)]
        if not children:
            return None
        simple = all(isinstance(i, Part) for i, _m, _n in children) and not any(_is_link(c) for c in direct)
        if obj.TypeId == "App::Part" and simple:
            return _joined(obj.Label, children, _properties(obj))
        return Assembly(obj.Label, children, _properties(obj))

    def _leaf(self, obj):
        leaf = Leaf(obj.Label, density=self._density(obj))
        if obj.isDerivedFrom("Mesh::Feature"):
            if not obj.Mesh.CountFacets:
                return None
            leaf.mesh = obj.Mesh.copy()
            leaf.mesh.Placement = obj.Placement.inverse().multiply(leaf.mesh.Placement)
            leaf.name = re.sub(r" \(facets\)$", "", leaf.name)
        else:
            leaf.shape = obj.Shape.copy()
            leaf.shape.Placement = obj.Placement.inverse().multiply(leaf.shape.Placement)
            used = {e.hashCode() for f in leaf.shape.Faces for e in f.Edges}
            if any(e.hashCode() not in used for e in leaf.shape.Edges):
                self.report.leave(f"{obj.Label}: its loose curves")
        leaf.color, leaf.colors = _look(obj, len(leaf.shape.Faces) if leaf.shape else 0)
        return Part(leaf.name, [leaf], _properties(obj))

    @staticmethod
    def _density(obj):
        value = getattr(obj, "NXDensity", None)
        return float(value) if value else None


def _joined(name, children, properties) -> Part:
    """Several parts as the bodies of one."""
    return Part(name, [_moved(leaf, m) for item, m, _n in children for leaf in item.leaves], properties)


def _moved(leaf: Leaf, m) -> Leaf:
    if m == IDENTITY:
        return leaf
    out = Leaf(leaf.name, None, None, leaf.colors, leaf.color, leaf.density)
    if leaf.mesh is not None:
        out.mesh = leaf.mesh.copy()
        out.mesh.transform(App.Matrix(*m))
    elif is_rigid(m):
        out.shape = leaf.shape.copy()
        out.shape.Placement = App.Placement(App.Matrix(*m)).multiply(out.shape.Placement)
    else:
        out.shape = exchange_occt._transformed(leaf.shape, m)
    return out


def _properties(obj) -> dict:
    return {str(k): str(v) for k, v in (getattr(obj, "NXAttributes", None) or {}).items()}


def _look(obj, faces):
    """(colour, colour of each face or None) as the window shows them."""
    view = getattr(obj, "ViewObject", None)
    if view is None:
        return None, None

    def shades(v):
        try:
            return [tuple(m.DiffuseColor[:3]) for m in v.ShapeAppearance]
        except (AttributeError, TypeError):
            color = getattr(v, "ShapeColor", None)
            return [tuple(color[:3])] if color else []

    own = shades(view)
    tip = getattr(obj, "Tip", None)
    inner = shades(tip.ViewObject) if tip is not None and getattr(tip, "ViewObject", None) is not None else []
    for colors in (own, inner):
        if faces > 1 and len(colors) == faces and len(set(colors)) > 1:
            return own[0] if own else None, colors
    return own[0] if own else None, None


def collect(objects, doc, report: Report):
    """The one part or assembly that is to be written."""
    collector = _Collector(report)
    if objects is None:
        found = [p for obj in collector.shown(doc) for p in collector.placed(obj)]
    else:
        found = [p for obj in objects for p in collector.placed(obj, whole=True)]
    if not found:
        raise ExchangeError("Nothing to write: no visible solid, sheet, mesh or assembly"
                            + (" is selected." if objects is not None else " is in this document."))
    if len(found) == 1 and isinstance(found[0][0], Assembly) and found[0][1] == IDENTITY:
        return found[0][0]
    if all(isinstance(item, Part) for item, _m, _n in found) and len({id(item) for item, _m, _n in found}) == len(found):
        if len(found) == 1:
            return Part(found[0][0].name, [_moved(leaf, found[0][1]) for leaf in found[0][0].leaves], found[0][0].properties)
        return _joined(doc.Label, found, {})
    return Assembly(doc.Label, found)


def _rigid(item, done=None):
    """The same tree, with every mirror and scale worked into the shapes: a file may only turn and move a part."""
    done = {} if done is None else done
    if isinstance(item, Part):
        return item
    if id(item) not in done:
        children = []
        for child, m, name in item.children:
            if not is_rigid(m):
                child, m = _baked(child, m), IDENTITY
            children.append((_rigid(child, done), m, name))
        done[id(item)] = Assembly(item.name, children, item.properties)
    return done[id(item)]


def _baked(item, m):
    if isinstance(item, Part):
        return Part(item.name, [_moved(leaf, m) for leaf in item.leaves], item.properties)
    return Assembly(item.name, [(_baked(c, multiply(m, place)), IDENTITY, n) for c, place, n in item.children], item.properties)


# ------------------------------------------------------------------ the formats

class _Writer:
    """Turns a tree into the bytes of files; every part is worked out once."""

    def __init__(self, report: Report) -> None:
        self.report = report
        self.exact: dict = {}
        self.made: dict = {}
        self.plain: set = set()         # parts that JT gets as facets only

    def bodies(self, part: Part) -> list:
        """The exact bodies of a part for Parasolid."""
        from . import brep_export

        if id(part) not in self.exact:
            out = []
            for leaf in part.leaves:
                if leaf.shape is None:
                    continue
                colors = leaf.colors or ([leaf.color] * len(leaf.shape.Faces) if leaf.color else None)
                try:
                    got = brep_export.bodies(leaf.shape, leaf.name, colors, leaf.density)
                except xt_write.XTWriteError as err:
                    raise ExchangeError(f"{leaf.name} cannot be written as a Parasolid body: {err}.") from err
                wide = [f.edge.tolerance for b in got for s in b.shells for face in s for loop in face.loops
                        if isinstance(loop, list) for f in loop if f.edge.tolerance is not None]
                if wide:
                    self.report.note(f"{leaf.name}: {len(wide) // 2 or 1} edges are written as tolerant edges, as their faces meet "
                                     f"within {max(wide) * 1000:.1g} mm and not within Parasolid's 0.00001 mm")
                out += got
            self.exact[id(part)] = out
        return self.exact[id(part)]

    def parasolid(self, root):
        """What ``xt_write`` takes: a body, a list of bodies or an assembly."""
        def assembly(item):
            if id(item) not in self.made:
                if isinstance(item, Part):
                    got = self._only_exact(item)
                    self.made[id(item)] = got[0] if len(got) == 1 else xt_write.Assembly(item.name, [(b, IDENTITY, b.name) for b in got])
                else:
                    self.made[id(item)] = xt_write.Assembly(item.name, [
                        (assembly(c), tuple(v / 1000 if i in (3, 7, 11) else v for i, v in enumerate(m)), n)
                        for c, m, n in item.children if self._has_exact(c)])
            return self.made[id(item)]

        if not self._has_exact(root):
            raise ExchangeError("Parasolid files hold exact geometry, and there are only meshes here. Save them as JT.")
        if isinstance(root, Part):
            got = self._only_exact(root)
            return got[0] if len(got) == 1 else got
        return assembly(root)

    def _has_exact(self, item) -> bool:
        if isinstance(item, Part):
            for leaf in item.leaves:
                if leaf.shape is None:
                    self.report.leave(f"{leaf.name}: a mesh, which Parasolid files do not hold")
            return any(leaf.shape is not None for leaf in item.leaves)
        return any([self._has_exact(c) for c, _m, _n in item.children])

    def _only_exact(self, part) -> list:
        if part.properties:
            self.report.leave(f"{part.name}: its attributes ({', '.join(list(part.properties)[:4])}); Parasolid files get names, "
                              "colours and densities only")
        return self.bodies(part)

    def jt(self, item):
        if id(item) not in self.made:
            if isinstance(item, Assembly):
                self.made[id(item)] = jt_write.Assembly(item.name, [(self.jt(c), m, n) for c, m, n in item.children], item.properties)
            else:
                self.made[id(item)] = self._jt_part(item)
        return self.made[id(item)]

    def _jt_part(self, part: Part):
        xt, exact = None, [leaf for leaf in part.leaves if leaf.shape is not None]
        if exact:
            try:
                got = self.bodies(part)
                xt = xt_write.binary(got[0] if len(got) == 1 else got)
            except (ExchangeError, xt_write.XTWriteError) as err:
                self.plain.add(id(part))
                self.report.leave(f"{part.name}: its exact geometry, so that the file has only facets of it ({err})")
        groups: dict = {}
        chordal = area = 0.0
        for leaf in part.leaves:
            if leaf.shape is not None:
                fine = _fineness(leaf.shape)
                chordal, area = max(chordal, fine), area + leaf.shape.Area
                _facets(leaf, fine, groups)
            else:
                area += leaf.mesh.Area
                points, normals = groups.setdefault(leaf.color, ([], []))
                for facet in leaf.mesh.Facets:
                    points += [tuple(p) for p in facet.Points]
                    normals += [tuple(facet.Normal)] * 3
        if xt and len(exact) < len(part.leaves):
            self.report.note(f"{part.name}: it has meshes beside exact bodies; programs that read the exact geometry may not show the meshes")
        shapes = [jt_write.Shape(p, n, c) for c, (p, n) in groups.items() if p]
        return jt_write.Part(part.name, shapes, xt, area, chordal, ANGLE if chordal else 0.0, part.properties)


def _fineness(shape) -> float:
    return min(0.5, max(0.002, shape.BoundBox.DiagonalLength * 5e-4))


def _facets(leaf: Leaf, fine: float, groups: dict) -> None:
    """Triangles with the true normals of the surfaces, sorted by colour."""
    import MeshPart

    # one net for the whole shape first, so that neighbouring faces share the points on their edges
    try:
        MeshPart.meshFromShape(Shape=leaf.shape, LinearDeflection=fine, AngularDeflection=math.radians(ANGLE), Relative=False)
        nets = [(face.tessellate(1e6), face.getUVNodes()) for face in leaf.shape.Faces]
    except Exception as err:
        raise ExchangeError(f"{leaf.name} cannot be shown as facets, which JT needs ({str(err).strip().rstrip('.')}). "
                            "Part > Check geometry lists the errors in its shape.") from err
    for i, face in enumerate(leaf.shape.Faces):
        (places, triangles), nodes = nets[i]
        if len(nodes) != len(places):
            nodes = None
        points, normals = groups.setdefault(leaf.colors[i] if leaf.colors else leaf.color, ([], []))
        normal: dict = {}
        for triangle in triangles:
            corners = [places[k] for k in triangle]
            flat = (corners[1] - corners[0]).cross(corners[2] - corners[0])
            if flat.Length < 1e-14:
                continue
            flat.normalize()
            for k, p in zip(triangle, corners):
                if k not in normal:
                    try:
                        n = face.normalAt(*nodes[k]) if nodes else flat
                        normal[k] = n if n.Length > 0.5 and n.dot(flat) > 0.0 else flat
                    except Exception:
                        normal[k] = flat        # a pole has no normal of its own
                points.append(tuple(p))
                normals.append(tuple(normal[k]))


# ------------------------------------------------------------------ writing

def write(path: str, doc, objects=None) -> Report:
    """Write the objects, or everything shown, to ``path``; the extension says how."""
    path = os.path.abspath(path)
    ext = os.path.splitext(path)[1].lower()
    if ext not in FORMATS:
        raise ExchangeError(_refusal(ext))
    report = Report(path)
    root = _rigid(collect(objects, doc, report))
    writer, folder, stem = _Writer(report), os.path.dirname(path), os.path.splitext(os.path.basename(path))[0]
    os.makedirs(folder, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".nxstyle-", dir=folder) as work:
        names = [os.path.basename(path)]
        target = os.path.join(work, names[0])
        try:
            if ext == ".jt":
                _save(target, jt_write.data(writer.jt(root), names[0]))
            elif ext == ".plmxml":
                names += _plmxml(writer, root, work, path)
            else:
                binary = FORMATS[ext] == "Parasolid binary"
                model = writer.parasolid(root)
                _save(target, xt_write.header(stem, "binary").encode("ascii") + xt_write.binary(model) if binary
                      else xt_write.text(model, stem))
        except (xt_write.XTWriteError, jt_write.JTWriteError) as err:
            raise ExchangeError(f"{os.path.basename(path)} was not written: {err}.") from err
        _compare(target, root, report, writer.plain if ext in (".jt", ".plmxml") else None)
        for name in reversed(names):            # the parts first, then the file that refers to them
            os.replace(os.path.join(work, name), os.path.join(folder, name))
            report.files.append(os.path.join(folder, name))
    return report


def _save(path: str, data: bytes) -> None:
    with open(path, "wb") as file:
        file.write(data)


def _plmxml(writer: _Writer, root, work: str, path: str) -> list:
    """The structure, and a JT file for each part beside it."""
    folder, stem = os.path.dirname(path), os.path.splitext(os.path.basename(path))[0]
    try:
        old = Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        old = ""
    nodes, files = {}, []

    def file_for(part) -> str:
        clean = re.sub(r"[^\w.-]+", "_", part.name, flags=re.ASCII).strip("._") or "part"
        number, name = 1, f"{stem}_{clean}.jt"
        # a file of the last save is replaced, one that belongs to something else is not
        while name.lower() in {f.lower() for f in files} or os.path.exists(os.path.join(folder, name)) and f'"{name}"' not in old:
            number += 1
            name = f"{stem}_{clean}_{number}.jt"
        files.append(name)
        return name

    def node(item):
        if id(item) not in nodes:
            made = nodes[id(item)] = plmxml_write.Node(item.name, properties=item.properties)
            if isinstance(item, Assembly):
                made.children = [(node(c), m, n) for c, m, n in item.children]
            else:
                made.file, made.box = file_for(item), _box(item)
                _save(os.path.join(work, made.file), jt_write.data(writer.jt(item), made.file))
        return nodes[id(item)]

    _save(os.path.join(work, os.path.basename(path)), plmxml_write.data(node(root)))
    return files


def _box(part) -> tuple:
    boxes = [(leaf.shape or leaf.mesh).BoundBox for leaf in part.leaves]
    return (*(min(getattr(b, n) for b in boxes) for n in ("XMin", "YMin", "ZMin")),
            *(max(getattr(b, n) for b in boxes) for n in ("XMax", "YMax", "ZMax")))


# ------------------------------------------------------------------ the check

def _compare(path: str, root, report: Report, plain) -> None:
    """Read the new file and hold it against the document; ``ExchangeError`` keeps it from replacing anything.

    ``plain`` holds the parts that are in a JT file as facets only; it is None for Parasolid.
    """
    try:
        result = exchange_read.read(path)
    except ExchangeError as err:
        raise ExchangeError(f"The new file could not be read back, so nothing was saved: {err}") from err
    want = _totals(root, plain)
    got: dict = {"solid": [0, 0.0, 0.0], "sheet": [0, 0.0, 0.0], "facets": [0, 0.0, 0.0]}
    shapes: dict = {}

    def add(component) -> None:
        for body in component.bodies:
            if id(body) not in shapes:
                if body.kind == "facets":
                    mesh = exchange_occt.mesh(body)
                    shapes[id(body)] = mesh.Area, 0.0
                else:
                    shape, remarks = exchange_occt.shape(body)
                    if len(shape.Faces) != body.faces:
                        remarks.append(f"{body.faces - len(shape.Faces)} faces are missing")
                    if remarks:
                        report.note(f"{body.name}: read back with a remark: {'; '.join(remarks)}")
                    shapes[id(body)] = shape.Area, sum(s.Volume for s in shape.Solids)
            entry = got[body.kind]
            entry[0], entry[1], entry[2] = entry[0] + 1, entry[1] + shapes[id(body)][0], entry[2] + shapes[id(body)][1]
        for child, _m, _n in component.children:
            add(child)

    try:
        add(result.root)
    except ExchangeError as err:
        raise ExchangeError(f"The new file did not read back as the same geometry, so nothing was saved: {err}") from err
    for kind, (count, area, volume) in want.items():
        n, a, v = got[kind]
        # OpenCASCADE integrates the same spline surfaces up to 1 % differently from one form to another
        if n != count or abs(a - area) > 0.02 * area or abs(v - volume) > 0.02 * volume:
            raise ExchangeError(
                f"The new file did not read back as the same geometry, so nothing was saved: {count} {kind} of {area:.4f} mm2 and "
                f"{volume:.4f} mm3 became {n} of {a:.4f} mm2 and {v:.4f} mm3.")
    if result.missing:
        raise ExchangeError(f"The new file did not read back whole, so nothing was saved: {'; '.join(result.missing[:5])}.")
    report.counts = {f"{kind}{'s' if kind != 'facets' and n != 1 else ''}" if kind != "facets" else "mesh(es)": n
                     for kind, (n, _a, _v) in want.items()}


def _totals(root, plain) -> dict:
    """Count, area and volume by kind, with every use of a part."""
    out: dict = {"solid": [0, 0.0, 0.0], "sheet": [0, 0.0, 0.0], "facets": [0, 0.0, 0.0]}

    def add(kind, area, volume=0.0):
        entry = out[kind]
        entry[0], entry[1], entry[2] = entry[0] + 1, entry[1] + area, entry[2] + volume

    def walk(item):
        if isinstance(item, Assembly):
            for child, _m, _n in item.children:
                walk(child)
            return
        meshes = [leaf.mesh for leaf in item.leaves if leaf.mesh is not None]
        exact = [leaf.shape for leaf in item.leaves if leaf.shape is not None]
        if plain is not None and (id(item) in plain or not exact):
            # without exact geometry a JT part comes back as one body of facets for each colour
            colors = {tuple(round(v, 6) for v in c) if c else None for leaf in item.leaves for c in (leaf.colors or [leaf.color])}
            add("facets", sum(m.Area for m in meshes) + sum(s.Area for s in exact))
            out["facets"][0] += len(colors) - 1
            return
        for shape in exact:
            in_solids: set = set()
            for solid in shape.Solids:
                add("solid", solid.Area, abs(solid.Volume))
                in_solids |= {f.hashCode() for f in solid.Faces}
            for shell in [*shape.Shells, *shape.Faces]:
                faces = [f for f in shell.Faces if f.hashCode() not in in_solids]
                if faces:
                    add("sheet", sum(f.Area for f in faces))
                    in_solids |= {f.hashCode() for f in faces}

    walk(root)
    return out


def _refusal(ext: str) -> str:
    if ext == ".prt":
        return ("NX part files (.prt) cannot be written: NX does not publish how it stores its objects, and only NX can make one. "
                "Save as Parasolid (.x_t); NX opens that with File > Open or File > Import > Parasolid.")
    if ext == ".prtxml":
        return "Files with the extension .prtxml are not written; no published description says what NX expects in them. Save as .plmxml."
    if ext in exchange_read.EXTENSIONS:
        return f"{ext} files hold a session of Parasolid with its history, which only Parasolid can make. Save as .x_t or .x_b."
    return f"{ext or 'A file without an extension'} is not a format that can be written here: use {', '.join(FORMATS)}."


# ------------------------------------------------------------------ Save Back

def _meta(doc):
    from . import step_import
    return doc.getObject(step_import._META_OBJ)


def default_path(doc) -> tuple[str, list]:
    """Where an edited document goes, and why it is not the file that was opened, if it is not."""
    from . import step_import

    meta = step_import.get_exchange_meta(doc)
    if not meta or not meta["source_path"]:
        base = doc.FileName or str(Path.home() / f"{doc.Label or 'part'}")
        return str(Path(base).with_suffix(".x_t")), []
    source = Path(meta["source_path"])
    ext, why = source.suffix.lower(), []
    holder = _meta(doc)
    if ext not in FORMATS:
        if ext in (".step", ".stp"):
            return str(source.with_suffix(".x_t")), []
        why.append(_refusal(ext))
        ext = ".x_t"
    missing = list(getattr(holder, "NotRead", ()))
    if missing:
        why.append("Parts of the file that was opened could not be read and would be lost: " + "; ".join(missing[:5]))
    lost = [t for t in getattr(holder, "Remarks", ()) if t.startswith(("PMI", "all ", "the body is facets")) or "which is not read" in t]
    if lost:
        why.append("The file that was opened holds more than is in this document: " + "; ".join(lost[:5]))
    if source.is_file() and meta["source_sha256"] and _sha256(source) != meta["source_sha256"]:
        why.append("The file that was opened has been changed by something else since")
    target = source.with_suffix(ext)
    if why and (ext == source.suffix.lower() or target.exists()):
        target = source.with_name(f"{source.stem} edited{ext}")
    return str(target), why


def _sha256(path) -> str:
    out = hashlib.sha256()
    with open(path, "rb") as file:
        for block in iter(lambda: file.read(1 << 20), b""):
            out.update(block)
    return out.hexdigest()


def save_back(doc, path: str | None = None) -> Report:
    """Write everything shown to the file it came from, or to ``path``; from then on that file is its source."""
    from . import step_import

    default, why = default_path(doc)
    path = os.path.abspath(path or default)
    report = write(path, doc)
    if why and os.path.normcase(path) == os.path.normcase(default):
        for text in why:
            report.note(text)
    step_import.record_exchange_meta(doc, path, source_format=FORMATS[os.path.splitext(path)[1].lower()])
    holder = _meta(doc)
    for name in ("NotRead", "Remarks"):
        if name in holder.PropertiesList:
            setattr(holder, name, [])
    return report


def export(objects, filename: str) -> None:
    """FreeCAD's File > Export: the selected objects."""
    objects = list(objects or ())
    doc = objects[0].Document if objects else App.ActiveDocument
    report = write(filename, doc, objects or None)
    if App.GuiUp and (report.left_out or report.notes):
        from .commands import show_information
        show_information(report.text())
    else:
        App.Console.PrintMessage(report.text() + "\n")
