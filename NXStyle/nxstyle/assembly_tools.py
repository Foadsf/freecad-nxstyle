# SPDX-License-Identifier: LGPL-2.1-or-later
"""What Mirror Assembly, Replace Component, Reference Sets, Arrangements and Show Degrees of Freedom do to an assembly.

No window here, and no transaction: the caller (a dialog's session, or a test) wraps one around a call, so a whole
command is one undo step. Everything works on the components of one assembly (assembly_host.components), never on
whatever else the document holds.
"""

import json

import FreeCAD as App

from . import assembly_config_core as config
from . import assembly_host as host
from . import direct_feature

V = App.Vector
SET_PROP = "NXReferenceSet"                # on a component: the set it shows
SETS_PROP = "NXReferenceSets"              # on a part: the sets it defines itself
STORE_PROP = "NXArrangements"              # on an assembly
OLD_STORE = "NXArrangementsStore"          # a document object, in files of version 0.2.0


def component_of(asm, obj, sub=""):
    """(component, rest of the sub-name) for a pick anywhere in the assembly, or (None, "")."""
    names = {c.Name: c for c in host.components(asm)}
    if obj is not None and obj.Name in names:
        return names[obj.Name], sub
    path = (sub or "").split(".")
    for i, name in enumerate(path):
        if name in names:
            return names[name], ".".join(path[i + 1:])
    seen = obj                                             # something inside a component, picked in the tree
    while seen is not None:
        group = seen.getParentGeoFeatureGroup()
        if group is not None and group.Name in names:
            return names[group.Name], (obj.Name + "." + sub) if sub else ""
        seen = group
    return None, ""


class _In:
    """Stands for an object inside a container, to ask direct_feature for coordinates there."""

    def __init__(self, container):
        self.container = container

    def getParentGeoFeatureGroup(self):
        return self.container


def plane_in(container, target, sub):
    """(point, normal) of a planar face or datum plane, in the container's coordinates."""
    return direct_feature.plane(_In(container), target, sub)


def _add(container, doc, type_id, name):
    return container.newObject(type_id, name) if container is not None else doc.addObject(type_id, name)


# ------------------------------------------------------------------ Mirror Assembly
def reflection(point, normal):
    n = V(normal).normalize()
    m = App.Matrix(1 - 2 * n.x * n.x, -2 * n.x * n.y, -2 * n.x * n.z, 0,
                   -2 * n.y * n.x, 1 - 2 * n.y * n.y, -2 * n.y * n.z, 0,
                   -2 * n.z * n.x, -2 * n.z * n.y, 1 - 2 * n.z * n.z, 0, 0, 0, 0, 1)
    shift = V(point) - m.multVec(V(point))
    m.A14, m.A24, m.A34 = shift
    return m


def symmetry_plane(shape):
    """((point, normal), exact): the plane through the middle a shape is symmetric about, else the one it comes
    nearest to. Tried: the axes of its own coordinates and its principal axes."""
    solids = shape.Solids or [shape]
    volume = sum(s.Volume for s in solids) or 1.0
    middle = V(0, 0, 0)
    for s in solids:
        middle += s.CenterOfMass * (s.Volume / volume)
    size = max(shape.BoundBox.DiagonalLength, 1e-6)
    faces = [(f.Area, f.CenterOfMass) for f in shape.Faces]
    corners = [v.Point for v in shape.Vertexes]
    axes = [V(1, 0, 0), V(0, 1, 0), V(0, 0, 1)]
    if len(solids) == 1:
        p = solids[0].PrincipalProperties
        axes += [V(p[k]) for k in ("FirstAxisOfInertia", "SecondAxisOfInertia", "ThirdAxisOfInertia")]
    best = None
    for axis in axes:
        m = reflection(middle, axis)
        worst = 0.0
        for area, c in faces:
            image = m.multVec(c)
            worst = max(worst, min((image - other).Length + abs(area - a) / size for a, other in faces))
        for c in corners:
            image = m.multVec(c)
            worst = max(worst, min((image - other).Length for other in corners))
        if best is None or worst < best[0] - 1e-9 * size:
            best = worst, (middle, V(axis))
    return best[1], best[0] <= 1e-5 * size


def mirror(doc, asm, comps, point, normal, mode="reuse", axis=None, plane=None):
    """The mirrored components, in the assembly, and remarks. mode "reuse": the same part again, placed as its mirror
    image, which is exact for a part that is symmetric itself; "associative": a part of the opposite hand that follows
    the original, and the plane when that is given as (object, sub-name)."""
    made, notes = [], []
    if not comps:
        raise ValueError("select the components to mirror")
    across = reflection(point, normal)
    for comp in comps:
        if getattr(comp, "Shape", None) is None or comp.Shape.isNull():
            raise ValueError(f"{comp.Label} has no shape to mirror")
        if mode == "associative":
            new = _add(asm, doc, "Part::FeaturePython", "OppositeHand")
            direct_feature.OppositeHand(new)
            new.Source, new.Point, new.Normal = [(comp, "")], V(point), V(normal)
            if plane is not None:
                new.Plane = [plane]
            new.Label = f"{comp.Label} (opposite hand)"
            direct_feature.attach_view(new)
        else:
            at = comp.Placement.toMatrix()
            own = comp.Shape.copy()
            own.transformShape(at.inverse(), True)         # the part in its own coordinates
            if axis is None:
                (middle, way), exact = symmetry_plane(own)
            else:
                (middle, _way), exact = symmetry_plane(own)
                way = {"X": V(1, 0, 0), "Y": V(0, 1, 0), "Z": V(0, 0, 1)}[axis]
                exact = True
            if not exact:
                notes.append(f"{comp.Label} is not symmetric: the same part can only be turned into place, not mirrored. "
                             "Associative Mirror makes its opposite hand")
            new = _add(asm, doc, "App::Link", "Mirrored")
            new.LinkedObject = comp.LinkedObject if comp.TypeId == "App::Link" else comp
            if comp.TypeId == "App::Link":
                new.LinkTransform = comp.LinkTransform
            new.Placement = App.Placement(across.multiply(at).multiply(reflection(middle, way)))
            new.Label = f"{comp.Label} (mirrored)"
        made.append(new)
    return made, notes


# ------------------------------------------------------------------ Replace Component
def replaceable_with(doc):
    """[(label, object)] of the parts of the open documents a component can show: what is nobody's child."""
    out = []
    for d in App.listDocuments().values():
        for o in d.Objects:
            if o.TypeId == "Assembly::AssemblyObject" and d is doc:
                continue
            if o.TypeId not in ("PartDesign::Body", "App::Part", "Assembly::AssemblyObject") \
                    and not o.isDerivedFrom("Part::Feature"):
                continue
            if o.getParentGeoFeatureGroup() is not None or any(p.isDerivedFrom("Part::Feature") for p in o.InList
                                                              if p.Document is d and not p.isDerivedFrom("App::Link")):
                continue
            shape = getattr(o, "Shape", None)
            if shape is not None and not shape.isNull() and not shape.Solids:
                continue
            out.append((o.Label if d is doc else f"{o.Label} ({d.Label})", o))
    return sorted(out, key=lambda item: item[0].lower())


def occurrences(asm, comp):
    """Every component of the assembly that shows the same part."""
    part = comp.LinkedObject if comp.TypeId == "App::Link" else comp
    return [c for c in host.components(asm) if c is part or getattr(c, "LinkedObject", None) is part]


def replace(doc, asm, comps, part, keep_joints=True):
    """The components now showing part, and remarks. A component keeps its place, its name and its constraints."""
    if part is None:
        raise ValueError("choose the replacement part")
    if part is asm or asm in getattr(part, "OutListRecursive", []):
        raise ValueError(f"{part.Label} contains this assembly")
    if part.Document is not doc and not (part.Document.FileName and doc.FileName):
        raise ValueError("save both documents first: a component can only refer to a part in a file")
    out, notes = [], []
    for comp in comps:
        if comp is part or getattr(comp, "LinkedObject", None) is part:
            raise ValueError(f"{comp.Label} is {part.Label} already")
        mine = [j for j in host.joints(asm) if comp.Name in _joint_parts(asm, j)]
        if comp.TypeId == "App::Link":
            place = App.Placement(comp.Placement)
            comp.LinkedObject = part
            comp.Placement = place
            new = comp
        else:                                               # the part itself was the component: show the other instead
            new = asm.newObject("App::Link", "Component")
            new.LinkedObject, new.Placement, new.Label = part, comp.Placement, part.Label
            for j in mine:
                if host.is_grounded_joint(j):
                    j.ObjectToGround = new
                    continue
                for prop in ("Reference1", "Reference2"):
                    ref = getattr(j, prop, None)
                    if ref and host.ref_component_name(ref, {comp.Name}) == comp.Name:
                        setattr(j, prop, [new, _without(ref[1], comp.Name)])
            asm.removeObject(comp)
            if App.GuiUp:
                comp.ViewObject.Visibility = False
        doc.recompute()
        for j in mine:
            if host.is_grounded_joint(j):
                continue
            if not keep_joints:
                doc.removeObject(j.Name)
                continue
            reason = host.joint_broken_reason(doc, asm, j)
            if reason:
                notes.append(f"{j.Label}: {reason}")
            elif hasattr(j.Proxy, "updateJCSPlacements"):
                try:
                    j.Proxy.updateJCSPlacements(j)
                except Exception as e:
                    notes.append(f"{j.Label}: {e}")
        out.append(new)
    host._solve(doc, asm)
    if keep_joints:
        rows = {r["name"]: r for r in host.diagnose(doc, asm)["constraints"]}
        notes += [f"{r['label']} is {r['status']} now" for r in rows.values()
                  if r["status"] == "conflicting" and not any(n.startswith(r["label"] + ":") for n in notes)]
    return out, notes


def _without(subs, name):
    return [s[len(name) + 1:] if (s or "").startswith(name + ".") else s for s in subs or []]


def _joint_parts(asm, joint):
    names = {c.Name for c in host.components(asm)}
    if host.is_grounded_joint(joint):
        return [joint.ObjectToGround.Name] if joint.ObjectToGround is not None else []
    return [host.ref_component_name(getattr(joint, a, None), names) for a in ("Reference1", "Reference2")]


# ------------------------------------------------------------------ Reference Sets
def part_of(comp):
    linked = comp.getLinkedObject(True) if comp.TypeId == "App::Link" else comp
    return linked or comp


def _inside(part):
    out, todo = [], list(getattr(part, "Group", None) or [])
    while todo:
        o = todo.pop(0)
        if o in out:
            continue
        out.append(o)
        if o.TypeId != "App::Origin":
            todo += getattr(o, "Group", None) or []
    return out


def own_sets(part):
    """{name: [object names]} the part defines beside the ones every part has."""
    try:
        return dict(json.loads(getattr(part, SETS_PROP, "") or "{}"))
    except ValueError:
        return {}


def define_set(part, name, objects):
    """Make, change or (objects None) drop a reference set of a part."""
    name = name.strip()
    if not name or name in config.REFERENCE_SETS:
        raise ValueError(f"{name or 'an empty name'} cannot be used for a set of your own")
    sets = own_sets(part)
    if objects is None:
        sets.pop(name, None)
    else:
        inside = {o.Name for o in _inside(part)}
        strange = [o.Label for o in objects if o.Name not in inside]
        if strange:
            raise ValueError(f"{', '.join(strange)} is not in {part.Label}")
        if not objects:
            raise ValueError("select the objects of the set")
        sets[name] = [o.Name for o in objects]
    if SETS_PROP not in part.PropertiesList:
        part.addProperty("App::PropertyString", SETS_PROP, "NXStyle", "Reference sets of this part", 4)
    setattr(part, SETS_PROP, json.dumps(sets))


def set_names(comp):
    return [*config.REFERENCE_SETS, *sorted(own_sets(part_of(comp)))]


def shown_set(comp):
    return getattr(comp, SET_PROP, "") or "Entire Part"


def members(part, name):
    """The names of what is inside the part and belongs to the set; features that only lead up to a Body's result
    belong to none."""
    if name in own_sets(part):
        return set(own_sets(part)[name])
    out = set()
    for o in _inside(part):
        body = direct_feature.body_of(o)
        solid = o.isDerivedFrom("PartDesign::Feature") or (body is not None and o.isDerivedFrom("Part::Feature")
                                                           and bool(getattr(o.Shape, "Solids", None)))
        if solid and body is not None and o is not body and o is not body.Tip:
            continue
        if o.TypeId == "App::Origin" or (o.InList and any(p.TypeId == "App::Origin" for p in o.InList)):
            continue
        if any(p.isDerivedFrom("Part::Boolean") or p.isDerivedFrom("Part::Mirroring") or direct_feature.is_direct(p)
               for p in o.InList) and body is None:
            continue
        if config.classify_for_reference_set(o.TypeId, name):
            out.add(o.Name)
    return out


def show_set(asm, comp, name):
    """Replace the reference set of a component. Returns the other components that change with it: FreeCAD draws the
    inside of a part once, for all its components; only Empty hides one component by itself."""
    if name not in set_names(comp):
        raise ValueError(f"{part_of(comp).Label} has no reference set {name}")
    part = part_of(comp)
    also = []
    if name != "Empty":
        wanted = members(part, name)
        for o in _inside(part):
            if o.TypeId == "App::Origin" or any(p.TypeId == "App::Origin" for p in o.InList):
                continue
            if o.Visibility != (o.Name in wanted):
                o.Visibility = o.Name in wanted
        if part is not comp and not part.Visibility and part.Document is comp.Document and _inside(part) == []:
            pass                                           # the original stays hidden: only its components show
        also = [c for c in occurrences(asm, comp) if c is not comp and shown_set(c) not in ("Empty", name)] \
            if asm is not None else []
    for c in (comp, *also):
        if SET_PROP not in c.PropertiesList:
            c.addProperty("App::PropertyString", SET_PROP, "NXStyle", "The reference set this component shows")
        setattr(c, SET_PROP, name)
    if comp.Visibility != (name != "Empty"):
        comp.Visibility = name != "Empty"
    return also


# ------------------------------------------------------------------ Arrangements
def arrangements(asm):
    """The assembly's store. One that never had any starts with Default, as it is now."""
    text = getattr(asm, STORE_PROP, "")
    if text:
        return config.ArrangementStore.from_json(text)
    old = asm.Document.getObject(OLD_STORE)
    names = {c.Name for c in host.components(asm)}
    if old is not None and len(host.assemblies(asm.Document)) == 1:
        store = config.ArrangementStore.from_json(getattr(old, "ArrangementJson", ""))
        for entry in store.arrangements.values():          # it kept every object of the document
            entry["placements"] = {n: p for n, p in entry["placements"].items() if n in names}
            entry["suppressed"] = [n for n in entry["suppressed"] if n in names]
        if store.arrangements:
            return store
    store = config.ArrangementStore()
    store.save("Default", **state(asm))
    store.default = "Default"
    return store


def keep_arrangements(asm, store):
    if STORE_PROP not in asm.PropertiesList:
        asm.addProperty("App::PropertyString", STORE_PROP, "NXStyle", "The arrangements of this assembly", 4)
    setattr(asm, STORE_PROP, store.to_json())


def state(asm):
    """Where the components are now, what is suppressed, and the values of the constraints."""
    placements, joints, suppressed = {}, {}, []
    for c in host.components(asm):
        q = c.Placement.Rotation.Q
        placements[c.Name] = [*c.Placement.Base, *q]
        if getattr(c, "Suppressed", False):
            suppressed.append(c.Name)
    for j in host.joints(asm):
        if host.is_grounded_joint(j):
            continue
        kind = host.joint_type(j)
        values = {"Suppressed": bool(getattr(j, "Suppressed", False))}
        for prop in ("Distance", "Angle"):
            if prop == kind or (prop == "Distance" and kind in ("Screw", "Gears", "Belt", "RackPinion")):
                values[prop] = float(getattr(j, prop))
        joints[j.Name] = values
    return {"placements": placements, "joints": joints, "suppressed": suppressed}


def restore(asm, entry):
    """Put the assembly as an arrangement has it. Remarks: constraints that do not hold there."""
    doc = asm.Document
    for name, values in entry.get("joints", {}).items():
        j = doc.getObject(name)
        if j is None or not isinstance(values, dict):
            continue
        for prop, value in values.items():
            if prop in j.PropertiesList and direct_feature.Feature.value(j, prop) != value:
                setattr(j, prop, value)
    for c in host.components(asm):
        place = entry["placements"].get(c.Name)
        if place is not None and len(place) == 7:
            c.Placement = App.Placement(V(*place[:3]), App.Rotation(*place[3:]))
        off = c.Name in entry.get("suppressed", ())
        if off != bool(getattr(c, "Suppressed", False)):
            if "Suppressed" not in c.PropertiesList:
                c.addExtension("App::SuppressibleExtensionPython")
            c.Suppressed = off
            c.Visibility = not off and shown_set(c) != "Empty"
    host._solve(doc, asm)
    return [f"{r['label']}: {r['reason'] or r['status']}" for r in host.diagnose(doc, asm)["constraints"]
            if r["status"] in ("conflicting", "broken")]


def new_arrangement(asm, name):
    """A copy of the active one under a new name, which becomes the active one."""
    store = arrangements(asm)
    store.save(store.active, **state(asm))
    if name.strip() in store.arrangements:
        raise ValueError(f"there is an arrangement {name.strip()} already")
    store.save(name, **state(asm))
    keep_arrangements(asm, store)
    return store


def activate(asm, name):
    """Switch: what was moved since the last switch belongs to the arrangement that was active."""
    store = arrangements(asm)
    entry = store.get(name)
    if name != store.active:
        store.save(store.active, **state(asm))
    store.active = name
    keep_arrangements(asm, store)
    return restore(asm, entry)


# ------------------------------------------------------------------ Degrees of freedom
def motion(doc, asm, diagnosis=None):
    """assembly_motion.free_motion of the assembly as it is solved now, or None without numpy."""
    try:
        from .assembly_motion import free_motion
    except ImportError:
        return None
    rows = diagnosis or host.diagnose(doc, asm)
    comps = {c.Name: c for c in host.components(asm)}
    centres, size = {}, 1.0
    for name, c in comps.items():
        shape = getattr(c, "Shape", None)
        if shape is not None and not shape.isNull():
            box = shape.BoundBox
            centres[name] = tuple(box.Center)
            size = max(size, box.DiagonalLength)
        else:
            centres[name] = tuple(c.Placement.Base)
    linked = []
    for row in rows["constraints"]:
        if row["host_type"] == "Grounded" or row["status"] in ("suppressed", "broken", "conflicting"):
            continue
        a, b = row["components"]
        if a not in comps or b not in comps or a == b:
            continue
        j = doc.getObject(row["name"])
        first, second = (comps[a].Placement.multiply(j.Placement1), comps[b].Placement.multiply(j.Placement2))
        frame = [tuple(first.Rotation.multVec(e)) for e in (V(1, 0, 0), V(0, 1, 0), V(0, 0, 1))]
        kinds = [_kind(host.face_descriptor(comps[n], host.ref_sub(getattr(j, r))))
                 for n, r in ((a, "Reference1"), (b, "Reference2"))]
        linked.append({"name": j.Name, "a": a, "b": b, "type": row["host_type"], "point": tuple(first.Base),
                       "frame": frame, "other_point": tuple(second.Base),
                       "other_z": tuple(second.Rotation.multVec(V(0, 0, 1))), "kinds": kinds,
                       "distance": float(getattr(j, "Distance", 0) or 0), "ratio": float(getattr(j, "Distance", 0) or 0),
                       "ratio2": float(getattr(j, "Distance2", 0) or 0)})
    return free_motion(centres, linked, rows["grounded"], size)


def _kind(face):
    return {"plane": "plane", "cylinder": "line", "edge": "line", "vertex": "point", "sphere": "point"}.get(
        face["kind"], "?")


# ------------------------------------------------------------------ Exploded View
def explosion(asm, comps, distance, way=None):
    """[(component, move)]: along way, or away from the middle of the assembly (upwards for a part in the middle)."""
    whole = App.BoundBox()
    for c in host.components(asm):
        shape = getattr(c, "Shape", None)
        if shape is not None and not shape.isNull():
            whole.add(shape.BoundBox)
    out = []
    for c in comps:
        go = App.Vector(*way) if way else c.Shape.BoundBox.Center - whole.Center
        go = App.Vector(0, 0, 1) if go.Length < 1e-6 else go.normalize()
        out.append((c, tuple(go * distance)))
    return out
