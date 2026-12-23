# SPDX-License-Identifier: LGPL-2.1-or-later
"""An Assembly document as a Mechanism, and a computed motion shown in it.

FreeCAD's joints are the only source: grounded parts are the ground, Fixed joints weld parts into one
link, and every other joint becomes a joint of the mechanism where it is now. Mass, centre of mass and
inertia come from the solids and the material assigned to them. What cannot be converted is refused with
the name of the part or joint; nothing is guessed, a density least of all.
"""

import math

import FreeCAD as App
import numpy as np

from .motion_core import Joint, Link, Mechanism, MotionError

KINDS = {"Revolute": "revolute", "Slider": "slider", "Cylindrical": "cylindrical", "Ball": "ball",
         "Parallel": "parallel", "Distance": "planar", "Fixed": "fixed"}
OPEN_MM, OPEN_RAD = 0.01, 1e-4      # an assembly whose joints are further open than this has not been solved
# The materials FreeCAD gives a part nobody assigned one to: their density of 1 kg/m^3 is a placeholder
UNASSIGNED = ("7f9fd73b-50c9-41d8-b7b2-575a030c1eeb", "5dbb7be6-8b63-479b-ab4c-87be02ead973")
NO_MATERIAL = "{} has no material, so its mass is unknown. Assign one (Tools > Assign Material), or give its mass with " \
              "Motion > Link."


NO_SOLID = "{} is a surface or a mesh and not a solid, so its mass is unknown. Make a solid of it, or give " \
           "the part's mass with Motion > Link."
# they have a face to pick, but are no parts
DATUMS = ("PartDesign::Plane", "PartDesign::Line", "PartDesign::Point", "PartDesign::CoordinateSystem")


def is_assembly(o):
    return o is not None and o.isDerivedFrom("Assembly::AssemblyObject")


def find_assembly(doc=None):
    """The active assembly, or the document's only one."""
    doc = doc or App.ActiveDocument
    if doc is None:
        raise MotionError("Open an assembly first.")
    if App.GuiUp:
        try:
            import FreeCADGui as Gui
            active = Gui.getDocument(doc.Name).ActiveView.getActiveObject("part")
            if is_assembly(active):
                return active
        except Exception:
            pass
    found = [o for o in doc.Objects if is_assembly(o) and not o.isDerivedFrom("Assembly::AssemblyLink")]
    inside = {c.Name for o in found for c in o.OutListRecursive if c is not o}
    top = [o for o in found if o.Name not in inside]
    if len(top) == 1:
        return top[0]
    raise MotionError("This document has no assembly." if not top else
                      "This document has several assemblies: double-click the one to use.")


def _array(v):
    return np.array([v.x, v.y, v.z])


def _matrix(rotation):
    m = App.Placement(App.Vector(), rotation).toMatrix()
    return np.array([[m.A11, m.A12, m.A13], [m.A21, m.A22, m.A23], [m.A31, m.A32, m.A33]])


def _placement(Q, d):
    m = App.Matrix(*[float(x) for x in (*Q[0], d[0], *Q[1], d[1], *Q[2], d[2], 0, 0, 0, 1)])
    return App.Placement(m)


# --------------------------------------------------------------------------
# Parts
# --------------------------------------------------------------------------
class Component:
    """A part the assembly can move: the object, where its container is in the assembly, and its place there."""

    def __init__(self, obj, base):
        self.obj, self.base = obj, base
        self.placement = App.Placement(obj.Placement)        # what restore() puts back

    @property
    def where(self):
        """The part's placement in the assembly's coordinates when it was read."""
        return self.base.multiply(self.placement)


def components(asm):
    """The parts the assembly's solver moves: also those of flexible sub-assemblies and the elements of link
    arrays, but a rigid sub-assembly as one."""
    out = []

    def walk(objects, base):
        for o in objects:
            if o.isDerivedFrom("Assembly::JointGroup") or o.TypeId in (
                    "Assembly::SimulationGroup", "Assembly::ViewGroup", "Assembly::BomGroup", "App::Origin"):
                continue
            if o.isDerivedFrom("App::DocumentObjectGroup"):
                walk(o.Group, base)
            elif o.isDerivedFrom("Assembly::AssemblyLink") and not getattr(o, "Rigid", True):
                walk(o.Group, base.multiply(o.Placement))
            elif o.TypeId == "App::Link" and getattr(o, "ElementCount", 0) > 0 and o.ElementList:
                walk(o.ElementList, base.multiply(o.Placement))
            elif hasattr(o, "Placement") and (o.isDerivedFrom("App::GeoFeature") or o.TypeId in (
                    "App::Link", "App::LinkElement")):
                out.append(Component(o, base))

    walk(asm.Group, App.Placement())
    return out


def density(obj):
    """The density in kg/m^3 of the material assigned to ``obj`` (or to what it links to, or to its Body), or None.
    FreeCAD's Default material, which a new part has, does not count as assigned."""
    linked = obj.getLinkedObject(True) or obj
    for o in dict.fromkeys([obj, linked, *[p for p in linked.InList if p.isDerivedFrom("PartDesign::Body")]]):
        material = getattr(o, "ShapeMaterial", None)
        if material is None or material.UUID in UNASSIGNED or not material.UUID:
            continue
        try:
            value = float(App.Units.Quantity(str(material.getPhysicalValue("Density"))).getValueAs("kg/m^3"))
        except Exception:
            try:
                value = float(App.Units.Quantity(material.PhysicalProperties["Density"]).getValueAs("kg/m^3"))
            except Exception:
                continue
        if value > 0:
            return value
    return None


def solids(component, home):
    """[(object, label, shape in assembly coordinates)] of a component's visible solids. ``home`` is the
    assembly's own global placement."""
    from . import claims
    out = []
    back = home.inverse()
    for part in claims.components(component.obj):
        shape = part.Shape.copy()
        shape.Placement = back.multiply(shape.Placement)
        out.append((part.root.getSubObject(part.sub, retType=1) or component.obj, part.Label, shape))
    return out


def without_solid(component):
    """The labels of what is visible in a component with faces or facets, but without a solid: ``solids`` leaves it out."""
    from . import claims
    import Part
    top = component.obj
    root, base = top.Parents[0] if top.Parents else (top, "")
    out = []

    def walk(o, path, depth):
        if depth and claims._is_container(o):
            for name in o.getSubObjects():
                child = root.getSubObject(base + path + name, retType=1)
                if child is not None and getattr(child, "Visibility", True):
                    walk(child, path + name, depth - 1)
            return
        real = o.getLinkedObject(True) or o
        if real.TypeId in DATUMS or real.isDerivedFrom("App::DatumElement"):
            return
        shape, mesh = Part.getShape(root, base + path, transform=True), getattr(real, "Mesh", None)
        if shape.Faces and not shape.Solids or shape.isNull() and getattr(mesh, "CountFacets", 0):
            out.append(o.Label)
    walk(top, "", 12)
    return out


def mass_properties(bodies):
    """(mass, centre, inertia about the centre) in kg, m, kg m^2 of [(density, shape)]."""
    parts = []
    for rho, shape in bodies:
        for s in shape.Solids:
            volume = abs(s.Volume) * 1e-9
            m = s.MatrixOfInertia
            sign = 1.0 if s.Volume >= 0 else -1.0
            tensor = np.array([[m.A11, m.A12, m.A13], [m.A21, m.A22, m.A23], [m.A31, m.A32, m.A33]])
            parts.append((rho * volume, _array(s.CenterOfMass) * 1e-3, sign * rho * tensor * 1e-15))
    mass = sum(p[0] for p in parts)
    if mass <= 0:
        return 0.0, np.zeros(3), np.zeros((3, 3))
    centre = sum(m * c for m, c, _i in parts) / mass
    inertia = np.zeros((3, 3))
    for m, c, i in parts:
        r = c - centre
        inertia += i + m * (r @ r * np.eye(3) - np.outer(r, r))
    return mass, centre, inertia


# --------------------------------------------------------------------------
# Joints
# --------------------------------------------------------------------------
def joint_objects(asm):
    """(grounded joints, joints) of the assembly and its flexible sub-assemblies, without the suppressed ones."""
    grounded, joints = [], []

    def walk(objects):
        for o in objects:
            if o.isDerivedFrom("Assembly::JointGroup"):
                for j in o.Group:
                    if hasattr(j, "ObjectToGround"):
                        grounded.append(j)
                    elif hasattr(j, "JointType") and not getattr(j, "Suppressed", False):
                        joints.append(j)
            elif o.isDerivedFrom("Assembly::AssemblyLink") and not getattr(o, "Rigid", True):
                walk(o.Group)
            elif o.isDerivedFrom("App::DocumentObjectGroup"):
                walk(o.Group)

    walk(asm.Group)
    return grounded, joints


def joint_frames(joint, home):
    """The joint's two coordinate systems in assembly coordinates."""
    import UtilsAssembly
    back = home.inverse()
    out = []
    for placement, reference in ((joint.Placement1, joint.Reference1), (joint.Placement2, joint.Reference2)):
        if not reference or reference[0] is None:
            raise MotionError(f"{joint.Label} has lost one of its references. Repair the joint.")
        out.append(back.multiply(UtilsAssembly.getJcsGlobalPlc(placement, reference)))
    return out


def _is_plane(reference):
    """Whether a joint's reference is a planar face."""
    import UtilsAssembly
    try:
        obj = UtilsAssembly.getObject(reference)
        name = UtilsAssembly.getElementName(reference[1][0])
        linked = obj.getLinkedObject(True)
        return name.startswith("Face") and linked.Shape.getElement(name).Surface.TypeId == "Part::GeomPlane"
    except Exception:
        return False


def global_placement(asm):
    try:
        return asm.getGlobalPlacement()
    except Exception:
        return App.Placement(asm.Placement)


class Reading:
    """What was read: the mechanism, and which objects its links and joints are."""

    def __init__(self, asm):
        self.asm, self.document = asm, asm.Document
        self.mechanism = None
        self.home = global_placement(asm)
        self.parts = []                                      # Component, in the assembly's order
        self.link_of = {}                                    # component object's Name -> link index
        self.joint_of = {}                                   # joint object's Name -> joint index

    def members(self, link):
        return [c for c in self.parts if self.link_of[c.obj.Name] == link]

    def link_containing(self, obj):
        """The index of the link that ``obj`` (a component, or something inside one) belongs to, or None."""
        if obj.Name in self.link_of:
            return self.link_of[obj.Name]
        for parent in obj.InListRecursive:
            if parent.Name in self.link_of:
                return self.link_of[parent.Name]
        return None

    def show(self, pose, settle=True):
        """Put the parts where ``pose`` has them; the joints are not touched. ``settle=False`` for the frames of an
        animation: until the next recompute FreeCAD gives the shape of a moved link where it was, which a clearance
        check would then measure."""
        for c in self.parts:
            k = self.link_of[c.obj.Name]
            moved = _placement(pose.Q[k], pose.d[k] * 1000.0).multiply(c.where)
            c.obj.Placement = c.base.inverse().multiply(moved)
        if settle:
            self.document.recompute()

    def restore(self):
        """Every part back where it was when the assembly was read."""
        if self.moved():
            self._put_back()
            self.document.recompute()
            self._put_back()                                 # the assembly may solve itself as it recomputes

    def _put_back(self):
        for c in self.parts:
            try:
                if not c.obj.Placement.isSame(c.placement, 0.0):
                    c.obj.Placement = c.placement
            except ReferenceError:                           # deleted meanwhile
                continue

    def moved(self):
        """Whether a part is no longer where it was read."""
        return any(not c.obj.Placement.isSame(c.placement, 0.0) for c in self.parts)


def read(asm, gravity=(0.0, 0.0, -9.80665), overrides=None, masses=True):
    """Convert ``asm``. ``overrides`` {component object's Name: {"density": kg/m^3} or {"mass", "com", "inertia"} in
    kg, m (assembly coordinates) and kg m^2} for parts without a material or with a mass of their own.
    ``masses=False`` skips the solids, for kinematics alone."""
    overrides = overrides or {}
    out = Reading(asm)
    out.parts = components(asm)
    if not out.parts:
        raise MotionError(f"{asm.Label} has no parts.")
    index = {c.obj.Name: i for i, c in enumerate(out.parts)}
    grounded, joints = joint_objects(asm)

    # ---- links: parts welded by Fixed joints, or to the ground
    parent = list(range(len(out.parts) + 1))                 # the last one is the ground
    ground = len(out.parts)

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def part_of(obj, name):
        for o in [obj, *(obj.InList if obj is not None else [])]:
            if o.Name in index:
                return index[o.Name]
        raise MotionError(f"{name} refers to {obj.Label if obj else 'nothing'}, which is not a part of {asm.Label}.")

    for g in grounded:
        target = g.ObjectToGround
        if target is not None:
            parent[find(part_of(target, g.Label))] = find(ground)
    if find(ground) == ground and not any(find(i) == ground for i in range(len(out.parts))):
        raise MotionError(f"No part of {asm.Label} is grounded. Fix one first (Assemblies > Fix / Ground).")
    moving = []
    for j in joints:
        sides = [part_of(r[0] if r else None, j.Label) for r in (j.Reference1, j.Reference2)]
        if j.JointType not in KINDS:
            raise MotionError(f"{j.Label} is a {j.JointType} joint, which the Motion application cannot convert yet. "
                              "Suppress it, or drive the joints it couples.")
        frames = joint_frames(j, out.home)
        kind = KINDS[j.JointType]
        if kind == "planar" and not (_is_plane(j.Reference1) and _is_plane(j.Reference2)):
            raise MotionError(f"{j.Label} is a Distance joint that is not between two planar faces; only those can be "
                              "converted.")
        if sides[0] == sides[1]:
            raise MotionError(f"{j.Label} connects {out.parts[sides[0]].obj.Label} with itself.")
        converted = _convert(j, kind, frames)
        if kind == "fixed":
            parent[find(sides[0])] = find(sides[1])
        else:
            moving.append((j, sides, converted))

    order = {find(ground): 0}
    for i in range(len(out.parts)):
        order.setdefault(find(i), len(order))
    groups = [[] for _ in order]
    for i, c in enumerate(out.parts):
        k = order[find(i)]
        groups[k].append(c)
        out.link_of[c.obj.Name] = k

    links, empty_parts = [Link("ground", "Ground", parts=[c.obj.Label for c in groups[0]])], set()
    jointed = {order[find(s)] for _j, sides, _c in moving for s in sides}
    for k, members in enumerate(groups[1:], 1):
        labels = [c.obj.Label for c in members]
        link = Link(members[0].obj.Name, labels[0] + (f" + {len(labels) - 1}" if len(labels) > 1 else ""), parts=labels)
        if masses:
            bodies, given, sources, empty = [], [], [], True
            for c in members:
                own = overrides.get(c.obj.Name, {})
                if "mass" in own:
                    given.append((float(own["mass"]), np.array(own["com"], float), np.array(own["inertia"], float)))
                    sources.append(f"{c.obj.Label}: given mass")
                    empty = False
                    continue
                hollow = without_solid(c)
                if hollow:
                    raise MotionError(NO_SOLID.format(hollow[0]))
                for obj, label, shape in solids(c, out.home):
                    empty = False
                    rho = own.get("density") or density(obj)
                    if not rho:
                        raise MotionError(NO_MATERIAL.format(label))
                    bodies.append((rho, shape))
                    sources.append(f"{rho:g} kg/m3")
            if empty:
                if k in jointed:
                    raise MotionError(f"{link.label} has no solid, so it has no mass. A moving part needs one, or "
                                      "its mass from Motion > Link.")
                empty_parts.update(c.obj.Name for c in members)      # a sketch or a datum in the assembly's tree
                continue
            total = mass_properties(bodies)
            for one in given:
                total = _add(total, one)
            link.mass, link.com, link.inertia = total
            link.source = ", ".join(dict.fromkeys(sources))
            if link.mass <= 0:
                raise MotionError(f"{link.label} has no mass.")
        links.append(link)
        for c in members:
            out.link_of[c.obj.Name] = len(links) - 1
        order[find(index[members[0].obj.Name])] = len(links) - 1
    out.parts = [c for c in out.parts if c.obj.Name not in empty_parts]
    for name in empty_parts:
        del out.link_of[name]

    used = []
    for j, sides, converted in moving:
        a, b = (order[find(s)] for s in sides)
        if a == b:
            raise MotionError(f"{j.Label} connects two parts that are fixed to each other.")
        converted.a, converted.b = a, b
        out.joint_of[j.Name] = len(used)
        used.append(converted)
    out.mechanism = Mechanism(links, used, gravity, asm.Label)
    return out


NATIVE = {"revolute": "Revolute", "slider": "Slider", "cylindrical": "Cylindrical", "ball": "Ball", "planar": "Planar",
          "parallel": "Parallel", "fixed": "Fixed", "free": "Free"}


def describe(reading):
    """The mechanism in words, for the Information window: links with their mass, joints with where they are."""
    m = reading.mechanism
    lines = [m.report(), "", f"{'Link':<28} {'Mass kg':>10}  Centre of mass mm (assembly)        Mass from"]
    lines.append(f"{'Ground':<28} {'':>10}  {', '.join(m.links[0].parts)}")
    for k in m.links[1:]:
        centre = ", ".join(f"{x * 1000:.2f}" for x in k.com)
        lines.append(f"{k.label[:28]:<28} {k.mass:>10.4g}  {centre:<34}  {k.source}")
    lines += ["", f"{'Joint':<20} {'Kind':<12} {'Between':<40} Position and limits"]
    for j in m.joints:
        between = f"{m.links[j.a].label} - {m.links[j.b].label}"
        where = []
        for row, unit, scale in (("rz", "deg", math.degrees(1)), ("tz", "mm", 1000.0)):
            if row in j.free and j.kind in ("revolute", "slider", "cylindrical"):
                low, high = j.limits.get(row, (None, None))
                text = f"{j.zero[row] * scale:.4g} {unit}"
                if low is not None or high is not None:
                    ends = ["-" if x is None else f"{x * scale:.4g}" for x in (low, high)]
                    text += f" (from {ends[0]} to {ends[1]})"
                where.append(text)
        lines.append(f"{j.label[:20]:<20} {NATIVE[j.kind]:<12} {between[:40]:<40} {', '.join(where)}")
    return "\n".join(line.rstrip() for line in lines)


def _add(one, two):
    mass = one[0] + two[0]
    centre = (one[0] * one[1] + two[0] * two[1]) / mass
    inertia = np.zeros((3, 3))
    for m, c, i in (one, two):
        r = c - centre
        inertia += i + m * (r @ r * np.eye(3) - np.outer(r, r))
    return mass, centre, inertia


def _turn_within(angle, low, high):
    """``angle`` (from -pi to pi) plus the fewest whole turns that bring it within the limits, or itself. How often a part
    has turned cannot be seen from where it is."""
    slack = 1e-6
    turns = max(1, *(int(abs(x) / (2 * math.pi)) + 2 for x in (low, high) if x is not None), 1)
    for k in sorted(range(-turns, turns + 1), key=abs):
        value = angle + 2 * math.pi * k
        if (low is None or value >= low - slack) and (high is None or value <= high + slack):
            return value
    return angle


def _convert(joint, kind, frames):
    """The core Joint of a FreeCAD joint (its links are filled in later), after checking that it is closed."""
    one, two = frames
    ea, eb = _matrix(one.Rotation), _matrix(two.Rotation)
    pa, pb = _array(one.Base) * 1e-3, _array(two.Base) * 1e-3
    if kind != "ball" and ea[:, 2] @ eb[:, 2] < 0:           # FreeCAD's joints also close with Z against Z
        eb = eb * np.array([1.0, -1.0, -1.0])
    delta = ea.T @ (pb - pa)
    angle = math.atan2(ea[:, 1] @ eb[:, 0], ea[:, 0] @ eb[:, 0])
    out = Joint(joint.Name, kind, 0, 1, pa, ea, joint.Label)
    gaps = {"tx": delta[0], "ty": delta[1], "tz": 0.0 if kind == "planar" else delta[2],
            "rx": -ea[:, 1] @ eb[:, 2], "ry": ea[:, 0] @ eb[:, 2], "rz": angle}
    # a Fixed or Slider joint also holds the angle about its axis; the parts keep the one they have
    length = max((abs(gaps[r]) for r in out.locks if r[0] == "t"), default=0.0) * 1000
    turn = max((abs(gaps[r]) for r in out.locks if r in ("rx", "ry")), default=0.0)
    if length > OPEN_MM or turn > OPEN_RAD:
        size = f"{length:.3g} mm" if length > OPEN_MM else f"{math.degrees(turn):.3g} degrees"
        raise MotionError(f"{joint.Label} is open by {size}: the parts are not where their joints want them. Solve the "
                          "assembly first (Assemblies > Solve).")
    if kind in ("revolute", "cylindrical"):
        low = math.radians(float(joint.AngleMin)) if getattr(joint, "EnableAngleMin", False) else None
        high = math.radians(float(joint.AngleMax)) if getattr(joint, "EnableAngleMax", False) else None
        out.limits["rz"] = (low, high)
        angle = _turn_within(angle, low, high)
    if "rz" not in out.locks:
        out.zero["rz"] = angle
    if "tz" not in out.locks:
        out.zero["tz"] = float(delta[2])
    if kind in ("slider", "cylindrical"):
        low = float(joint.LengthMin) * 1e-3 if getattr(joint, "EnableLengthMin", False) else None
        high = float(joint.LengthMax) * 1e-3 if getattr(joint, "EnableLengthMax", False) else None
        out.limits["tz"] = (low, high)
    for row, (low, high) in out.limits.items():
        if low is not None and high is not None and low >= high:
            raise MotionError(f"{joint.Label}: the lower limit is not below the upper one.")
        value, slack = out.zero[row], 1e-6
        if (low is not None and value < low - slack) or (high is not None and value > high + slack):
            raise MotionError(f"{joint.Label} is outside its own limits. Solve the assembly first.")
    return out
