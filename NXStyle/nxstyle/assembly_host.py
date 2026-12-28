# SPDX-License-Identifier: LGPL-2.1-or-later
"""NX Assembly on the real host: components, joints, patterns, WAVE, exploded.

Tranche 6. Decisions are assembly_core's; this module reads and writes the
FreeCAD Assembly objects. Host semantics measured on FreeCAD 1.1.4 (probes in
the tranche report; pinned by tests/fc_assembly.py):

- An Assembly::AssemblyObject's Group holds component links/parts, a
  Assembly::JointGroup (joints: App::FeaturePython with JointObject.Joint
  proxy, JointType/Reference1/Reference2/Placement1/Placement2/Distance/
  Angle/Suppressed) and an Assembly::ViewGroup. Fix is a grounded joint
  (ObjectToGround, no Suppressed property).
- Joint references are [component, [element, vertex]]; Placement1/2 are the
  joint coordinate systems local to the component, so the global JCS is
  component.Placement * Placement1. Distance's signed separation along the
  first face normal equals the Distance value for both Touch (opposite
  normals) and Align (same normal).
- The solver returns 0 even when it drops a Parallel constraint between
  exactly-perpendicular faces or leaves a contradicting Distance unsatisfied,
  so residuals are measured geometrically here.
- A component pattern is a link array: ElementCount + ShowElement, each
  ElementList entry with its own Placement (centres verified on the host).
  Pattern parameters are stored on the link so Edit round-trips.
- WAVE is PartDesign::SubShapeBinder: BindMode Synchronized/Frozen/Detached
  (Frozen keeps the old shape until resynchronised; Detached drops Support).
  A binder whose support element no longer exists keeps its old shape and
  reports Up-to-date, so broken links are checked by resolving the support
  here, not by trusting State.
- Suppressing a link (SuppressibleExtension) leaves its shape and visibility
  in place, so component suppression also hides it; unsuppress restores both.
- The host ExplodedView proxy lives in a GUI module that does not import in
  freecadcmd, so the saved exploded view here is our own FeaturePython in
  the ViewGroup with the same shape of data (steps of component + movement),
  a distance field, tracelines as a saved line compound, apply/restore, and
  a drawing view of the exploded shape. It is named as ours in the docs.
"""

import json
import math
import os
import sys

import FreeCAD as App

from . import assembly_core as core

PATTERN_PROPS = ("NXPatternLayout", "NXPatternCount", "NXPatternPitch",
                 "NXPatternDirection", "NXPatternAnglePitch", "NXPatternAxis",
                 "NXPatternCenter", "NXPatternBase")
OCCURRENCE_PROPS = ("NXOccurrenceNote", "NXOccurrenceMaterial")


def _joint_object_module():
    """The host's JointObject module, found via the Assembly workbench path."""
    try:
        import JointObject
        return JointObject
    except ImportError:
        pass
    for base in (App.getHomePath(), App.getResourceDir()):
        for cand in (os.path.join(base, "Mod", "Assembly"),
                     os.path.join(base, "..", "Mod", "Assembly")):
            if os.path.isfile(os.path.join(cand, "JointObject.py")):
                sys.path.insert(0, os.path.normpath(cand))
                import JointObject
                return JointObject
    raise RuntimeError("the host Assembly workbench (JointObject) was not found")


# ------------------------------------------------------------------ reading
def assemblies(doc):
    return [o for o in doc.Objects if o.TypeId == "Assembly::AssemblyObject"]


def active_assembly(doc):
    found = assemblies(doc)
    return found[0] if found else None


def _is_group(obj, type_id):
    return getattr(obj, "TypeId", "") == type_id


def components(asm):
    """Component objects of an assembly, in Group order."""
    out = []
    for obj in getattr(asm, "Group", []) or []:
        if obj.TypeId in ("Assembly::JointGroup", "Assembly::ViewGroup",
                          "App::Origin", "App::FeaturePython"):
            continue
        if obj.TypeId in ("PartDesign::SubShapeBinder", "PartDesign::ShapeBinder"):
            continue
        out.append(obj)
    return out


def joint_group(asm):
    for obj in getattr(asm, "Group", []) or []:
        if _is_group(obj, "Assembly::JointGroup"):
            return obj
    return None


def view_group(asm):
    for obj in getattr(asm, "Group", []) or []:
        if _is_group(obj, "Assembly::ViewGroup"):
            return obj
    return None


def joints(asm):
    group = joint_group(asm)
    return list(getattr(group, "Group", []) or []) if group is not None else []


def is_grounded_joint(joint):
    return "ObjectToGround" in (getattr(joint, "PropertiesList", []) or [])


def joint_type(joint):
    if is_grounded_joint(joint):
        return "Grounded"
    return getattr(joint, "JointType", "") or ""


def ref_component_name(ref, comp_names):
    if not ref or ref[0] is None:
        return None
    obj = ref[0]
    if obj.Name in comp_names:
        return obj.Name
    # a reference rooted deeper (sub-assembly path): the first path segment
    # that names a component of this assembly is the component
    subs = ref[1] if len(ref) > 1 else []
    for sub in subs or []:
        head = (sub or "").split(".")[0]
        if head in comp_names:
            return head
    return obj.Name


def ref_sub(ref):
    subs = ref[1] if ref and len(ref) > 1 else []
    return subs[0] if subs else ""


def element_of(obj, sub):
    """The shape element a sub name ('Face6', 'Body.Face6') names, or None."""
    shape = getattr(obj, "Shape", None)
    if shape is None or shape.isNull() or not sub:
        return None
    for cand in (sub, sub.split(".")[-1]):
        try:
            return shape.getElement(cand)
        except Exception:
            continue
    return None


def face_descriptor(obj, sub):
    """{kind, normal/axis, radius, center} of a referenced face, world frame."""
    el = element_of(obj, sub)
    if el is None:
        return {"kind": "missing", "center": (0.0, 0.0, 0.0)}
    center = tuple(el.CenterOfMass) if hasattr(el, "CenterOfMass") else (0.0, 0.0, 0.0)
    surface = getattr(el, "Surface", None)
    kind_name = surface.__class__.__name__ if surface is not None else ""
    if kind_name == "Plane":
        # surface.Axis is the plane's own direction, not the face's outward
        # normal (a box bottom face has Axis +z, outward -z; measured), so
        # Touch vs Align must use normalAt at the face centre
        try:
            u0, u1, v0, v1 = el.ParameterRange
            normal = tuple(el.normalAt((u0 + u1) / 2, (v0 + v1) / 2))
        except Exception:
            normal = tuple(surface.Axis)
        return {"kind": "plane", "normal": normal, "center": center}
    if kind_name == "Cylinder":
        return {"kind": "cylinder", "axis": tuple(surface.Axis),
                "radius": float(surface.Radius), "center": center}
    return {"kind": kind_name.lower() or el.ShapeType.lower(), "center": center}


def _jcs_global(comp, placement):
    return comp.Placement.multiply(placement)


def _axis_of(placement):
    return placement.Rotation.multVec(App.Vector(0, 0, 1))


def joint_residual(doc, asm, joint):
    """(residual, unit) measured from placements; residual None if not measurable.

    Distance: signed plane separation along the first normal minus the
    Distance value (mm). Parallel/Perpendicular/Angle: normal angle error
    (degrees). Fixed/Bond: JCS origin distance (mm) plus rotation error
    folded in as degrees only when origins coincide. Revolute/Ball: JCS
    origin distance. Cylindrical/Slider: axis-line distance + axis angle.
    """
    jtype = joint_type(joint)
    if jtype == "Grounded":
        return 0.0, "mm"
    comp_names = {c.Name for c in components(asm)}
    refs = [getattr(joint, "Reference1", None), getattr(joint, "Reference2", None)]
    comps = []
    for ref in refs:
        name = ref_component_name(ref, comp_names)
        comps.append(doc.getObject(name) if name else None)
    if any(c is None for c in comps):
        return None, ""
    if jtype in ("Distance", "Parallel", "Perpendicular", "Angle"):
        faces = [face_descriptor(comps[i], ref_sub(refs[i])) for i in range(2)]
        if any(f["kind"] == "missing" for f in faces):
            return None, ""
        if jtype == "Distance":
            if faces[0]["kind"] != "plane" or faces[1]["kind"] != "plane":
                return None, ""
            n = faces[0]["normal"]
            sep = sum((faces[1]["center"][k] - faces[0]["center"][k]) * n[k]
                      for k in range(3))
            return sep - float(joint.Distance), "mm"
        normals = []
        for f in faces:
            normals.append(f.get("normal") or f.get("axis"))
        if any(n is None for n in normals):
            return None, ""
        angle = core.angle_between(normals[0], normals[1])
        if jtype == "Parallel":
            return min(angle, 180.0 - angle), "deg"
        if jtype == "Perpendicular":
            return abs(angle - 90.0), "deg"
        # between the planes: which way a face looks is not part of the joint
        return min(abs(angle - float(joint.Angle)), abs(180.0 - angle - float(joint.Angle))), "deg"
    # JCS-based joints
    try:
        jcs = [_jcs_global(comps[0], joint.Placement1),
               _jcs_global(comps[1], joint.Placement2)]
    except Exception:
        return None, ""
    origin_dist = (jcs[0].Base - jcs[1].Base).Length
    axis_angle = core.angle_between(tuple(_axis_of(jcs[0])), tuple(_axis_of(jcs[1])))
    axis_angle = min(axis_angle, 180.0 - axis_angle)
    if jtype == "Ball":
        return origin_dist, "mm"
    if jtype == "Revolute":
        return max(origin_dist, axis_angle), "mm/deg"
    if jtype in ("Cylindrical", "Slider"):
        # distance from JCS2 origin to the JCS1 axis line
        axis = _axis_of(jcs[0])
        rel = jcs[1].Base - jcs[0].Base
        line_dist = (rel - axis.multiply(rel.dot(axis))).Length
        return max(line_dist, axis_angle), "mm/deg"
    if jtype == "Fixed":
        rot = jcs[0].Rotation.inverted().multiply(jcs[1].Rotation)
        return max(origin_dist, math.degrees(rot.Angle)), "mm/deg"
    return None, ""


def joint_broken_reason(doc, asm, joint):
    if is_grounded_joint(joint):
        return "" if joint.ObjectToGround is not None else "the fixed component is gone"
    comp_names = {c.Name for c in components(asm)}
    for attr in ("Reference1", "Reference2"):
        ref = getattr(joint, attr, None)
        if not ref or ref[0] is None:
            return f"{attr} is empty"
        name = ref_component_name(ref, comp_names)
        comp = doc.getObject(name) if name else None
        if comp is None:
            return f"{attr} component {name} is gone"
        sub = ref_sub(ref)
        if sub and element_of(comp, sub) is None \
                and face_descriptor(comp, sub)["kind"] == "missing":
            return f"{attr} element {sub} no longer exists on {comp.Label}"
    return ""


def diagnose(doc, asm):
    """Component rows + constraint rows + computed DOF/status for an assembly."""
    comps = components(asm)
    comp_names = [c.Name for c in comps]
    name_set = set(comp_names)
    joint_rows, graph_joints, grounded = [], [], []
    for joint in joints(asm):
        jtype = joint_type(joint)
        if jtype == "Grounded":
            target = joint.ObjectToGround
            names = [target.Name] if target is not None and target.Name in name_set else []
            grounded.extend(names)
            residual, unit = 0.0, "mm"
            signature = ("Grounded", tuple(names))
        else:
            names = [ref_component_name(getattr(joint, a, None), name_set)
                     for a in ("Reference1", "Reference2")]
            residual, unit = joint_residual(doc, asm, joint)
            signature = (jtype, tuple(sorted(n or "" for n in names)),
                         tuple(sorted(ref_sub(getattr(joint, a, None))
                                      for a in ("Reference1", "Reference2"))),
                         round(float(getattr(joint, "Distance", 0) or 0), 6),
                         round(float(getattr(joint, "Angle", 0) or 0), 6))
        broken = joint_broken_reason(doc, asm, joint)
        graph_joints.append({
            "name": joint.Name, "host_type": jtype, "components": names,
            "suppressed": bool(getattr(joint, "Suppressed", False)),
            "residual": residual, "residual_tol": 1e-3, "signature": signature,
            "broken": broken})
        joint_rows.append({
            "name": joint.Name, "label": joint.Label, "host_type": jtype,
            "nx_name": core.nx_name(jtype, float(getattr(joint, "Distance", 0) or 0)
                                    if jtype == "Distance" else None),
            "components": names,
            "component_labels": [(doc.getObject(n).Label if n and doc.getObject(n)
                                  else n or "?") for n in names],
            "suppressed": bool(getattr(joint, "Suppressed", False)),
            "distance": float(joint.Distance) if jtype == "Distance" else None,
            "angle": float(joint.Angle) if jtype == "Angle" else None,
            "residual": residual, "residual_unit": unit})
    analysis = core.analyse(comp_names, graph_joints, grounded)
    for row in joint_rows:
        row["status"], row["reason"] = analysis["status"].get(row["name"], ("unknown", ""))
    _measure_freedom(doc, asm, {"constraints": joint_rows, "grounded": grounded}, analysis)
    for row in joint_rows:
        row["status"], row["reason"] = analysis["status"].get(
            row["name"], ("unknown", ""))
    rows = []
    for comp in comps:
        rows.append(component_row(doc, asm, comp, analysis["dof"].get(comp.Name)))
    qty = core.quantities(rows)
    for row in rows:
        row["quantity"] = qty.get(row["source"] or row["name"], 1)
    return {"components": rows, "constraints": joint_rows,
            "dof": analysis["dof"], "grounded": grounded}


_motions = {}                    # assembly -> (what it was computed for, the free motions)


def _measure_freedom(doc, asm, rows, analysis):
    """The degrees of freedom from the joints' geometry instead of a count, which loops of joints get wrong. Kept
    until something moves or changes: the navigator asks several times a second."""
    from . import assembly_tools
    key = repr((rows, [(c.Name, c.Placement.toMatrix().A) for c in components(asm)]))
    kept = _motions.get((doc.Name, asm.Name))
    if kept is None or kept[0] != key:
        kept = _motions[(doc.Name, asm.Name)] = key, assembly_tools.motion(doc, asm, rows)
    found = kept[1]
    if found is None:
        return
    unsure = {n for r in rows["constraints"] if r["name"] in found["unknown"] for n in r["components"]}
    for name, free in found["parts"].items():
        analysis["dof"][name] = None if name in unsure and free["dof"] else free["dof"]
    for row in rows["constraints"]:
        status, _reason = analysis["status"].get(row["name"], ("", ""))
        if row["host_type"] == "Grounded" or status not in ("satisfied", "redundant") or row["name"] in found["unknown"]:
            continue
        if row["name"] in found["redundant"]:
            if status != "redundant":
                analysis["status"][row["name"]] = "redundant", "what it holds is held already; it removes no further freedom"
        elif status == "redundant":
            analysis["status"][row["name"]] = "satisfied", ""


def component_row(doc, asm, comp, dof=None):
    linked = getattr(comp, "LinkedObject", None)
    instances = int(getattr(comp, "ElementCount", 0) or 0) \
        if getattr(comp, "ShowElement", False) else 1
    return {
        "name": comp.Name, "label": comp.Label, "type_id": comp.TypeId,
        "source": (linked.Document.Name + "/" + linked.Name) if linked is not None
                  else comp.Name,
        "source_label": linked.Label if linked is not None else comp.Label,
        "instances": max(instances, 1),
        "patterned": "NXPatternLayout" in (comp.PropertiesList or []),
        "suppressed": bool(getattr(comp, "Suppressed", False)),
        "visible": bool(getattr(comp, "Visibility", True)),
        "dof": dof,
        "reference_set": getattr(comp, "NXReferenceSet", ""),
        "occurrence": {p: getattr(comp, p, "") for p in OCCURRENCE_PROPS
                       if p in (comp.PropertiesList or [])},
    }


# ------------------------------------------------------------------ writing
class within:
    """While a dialog's own undo step is open, what is called here joins it instead of making one of its own. A step
    that fails is taken back by hand: what it made goes, and the parts go back to where they stood."""
    active = False

    def __enter__(self):
        within.active = True

    def __exit__(self, *_):
        within.active = False


def _join(doc, work):
    before = {o.Name for o in doc.Objects}
    stood = [(o, App.Placement(o.Placement)) for asm in assemblies(doc) for o in components(asm) if hasattr(o, "Placement")]
    try:
        return True, work() or []
    except Exception as e:
        for obj in reversed([o for o in doc.Objects if o.Name not in before]):
            doc.removeObject(obj.Name)
        for obj, placement in stood:
            obj.Placement = placement
        doc.recompute()
        return False, [str(e)]


def _transact(doc, name, work):
    if within.active:
        return _join(doc, work)
    doc.openTransaction(name)
    try:
        result = work()
    except Exception as e:
        doc.abortTransaction()
        doc.recompute()
        return False, [str(e)]
    doc.commitTransaction()
    doc.recompute()
    return True, result or []


def _solve(doc, asm):
    doc.recompute()
    try:
        asm.solve()
    except Exception:
        pass
    doc.recompute()


def _dress(joint, provider):
    """FreeCAD's own look of a joint: its icon, its marks in the view, and its dialog on a double-click."""
    if App.GuiUp and getattr(joint, "ViewObject", None) is not None:
        getattr(_joint_object_module(), provider)(joint.ViewObject)


def create_joint(doc, asm, host_type, ref1, ref2, label=None, distance=None,
                 angle=None, settled=None):
    """Create a host joint between two references ([comp, [sub, sub]]).
    settled(joint) looks at the solved assembly: when it raises, neither the joint nor any move is kept."""
    JointObject = _joint_object_module()
    group = joint_group(asm)
    if group is None:
        group = asm.newObject("Assembly::JointGroup", "Joints")

    def work():
        joint = group.newObject("App::FeaturePython", "Joint")
        JointObject.Joint(joint, JointObject.JointTypes.index(host_type))
        _dress(joint, "ViewProviderJoint")
        if label:
            joint.Label = label
        joint.Proxy.setJointConnectors(joint, [ref1, ref2])
        if distance is not None and host_type == "Distance":
            joint.Distance = distance
        if angle is not None and host_type == "Angle":
            joint.Angle = angle
        _solve(doc, asm)
        if settled is not None:
            settled(joint)
        return [joint.Name]

    ok, result = _transact(doc, label or core.nx_name(host_type), work)
    if not ok:
        return None, result
    return doc.getObject(result[0]), []


def fix_component(doc, asm, comp):
    JointObject = _joint_object_module()
    group = joint_group(asm) or asm.newObject("Assembly::JointGroup", "Joints")

    def work():
        joint = group.newObject("App::FeaturePython", "GroundedJoint")
        JointObject.GroundedJoint(joint, comp)
        _dress(joint, "ViewProviderGroundedJoint")
        joint.Label = f"Fix {comp.Label}"
        return [joint.Name]

    ok, result = _transact(doc, f"Fix {comp.Label}", work)
    return (doc.getObject(result[0]) if ok else None), ([] if ok else result)


def set_joint_suppressed(doc, joint, suppressed):
    if "Suppressed" not in (joint.PropertiesList or []):
        return False, ["a Fix (grounded) joint cannot be suppressed on this host; "
                       "delete it to free the component"]
    def work():
        joint.Suppressed = bool(suppressed)
        asm = _assembly_of(joint)
        if asm is not None:
            try:
                asm.solve()
            except Exception:
                pass
    return _transact(doc, "Suppress constraint" if suppressed else "Unsuppress constraint",
                     work)


def delete_joint(doc, joint):
    def work():
        doc.removeObject(joint.Name)
        return []
    return _transact(doc, f"Delete {joint.Label}", work)


def edit_joint(doc, joint, distance=None, angle=None):
    jtype = joint_type(joint)
    if distance is not None and jtype != "Distance":
        return False, [f"{core.nx_name(jtype)} has no distance to edit"]
    if angle is not None and jtype != "Angle":
        return False, [f"{core.nx_name(jtype)} has no angle to edit"]

    def work():
        if distance is not None:
            joint.Distance = distance
        if angle is not None:
            joint.Angle = angle
        asm = _assembly_of(joint)
        if asm is not None:
            try:
                asm.solve()
            except Exception:
                pass
    return _transact(doc, f"Edit {joint.Label}", work)


def _assembly_of(obj):
    for parent in getattr(obj, "InList", []) or []:
        if parent.TypeId == "Assembly::AssemblyObject":
            return parent
        found = _assembly_of(parent)
        if found is not None:
            return found
    return None


def set_component_suppressed(doc, comp, suppressed):
    def work():
        if "Suppressed" not in (comp.PropertiesList or []):
            comp.addExtension("App::SuppressibleExtensionPython")
        comp.Suppressed = bool(suppressed)
        # measured: the host leaves a suppressed link's shape visible
        comp.Visibility = not suppressed
    return _transact(doc, "Suppress component" if suppressed else "Unsuppress component",
                     work)


def replace_component(doc, comp, new_source):
    if "LinkedObject" not in (comp.PropertiesList or []):
        return False, [f"{comp.Label} is not a linked component; only a link's "
                       "part can be replaced"]
    def work():
        comp.LinkedObject = new_source
    return _transact(doc, f"Replace {comp.Label}", work)


def set_occurrence_attribute(doc, comp, prop, value):
    if prop not in OCCURRENCE_PROPS:
        return False, [f"unknown occurrence attribute {prop}"]
    def work():
        if prop not in (comp.PropertiesList or []):
            comp.addProperty("App::PropertyString", prop, "Occurrence",
                             "NX occurrence attribute (this component instance only)")
        setattr(comp, prop, value)
    return _transact(doc, "Occurrence attribute", work)


# ------------------------------------------------------------------ inference
def _ref(comp, sub):
    return [comp, [sub, sub]]


def is_fixed(asm, comp):
    return any(is_grounded_joint(j) and j.ObjectToGround == comp for j in joints(asm))


def turn_onto(asm, comp1, sub1, comp2, sub2, way):
    """Turn the part that is free to, so that the faces look at each other ("touch") or the same way ("align"): the
    solver keeps whichever of the two is nearer."""
    n1, n2 = (App.Vector(*face_descriptor(c, s)["normal"]) for c, s in ((comp1, sub1), (comp2, sub2)))
    mover, own, other = (comp2, n2, n1) if is_fixed(asm, comp1) else (comp1, n1, n2)
    if is_fixed(asm, mover):
        return
    want = other * (-1 if way == "touch" else 1)
    if own.getAngle(want) < 1e-6:
        return
    centre = mover.Shape.BoundBox.Center
    if own.getAngle(want) > math.pi - 1e-6:                # half a turn: about an axis of the face, not any axis
        across = own.cross(App.Vector(0, 0, 1) if abs(own.z) < 0.9 else App.Vector(1, 0, 0))
        turn = App.Rotation(across, 180)
    else:
        turn = App.Rotation(own, want)
    mover.Placement = App.Placement(App.Vector(), turn, centre).multiply(mover.Placement)


def apply_touch_align(doc, asm, comp1, sub1, comp2, sub2, way=None, distance=0.0):
    """Bring two flat faces into one plane, or a distance apart. way: "touch" (facing each other) or "align" (facing
    the same way); None: whichever is nearer now."""
    plan = core.infer_touch_align(face_descriptor(comp1, sub1),
                                  face_descriptor(comp2, sub2))
    if not plan["ok"]:
        return None, [plan["reason"]]
    if way is not None:
        turn_onto(asm, comp1, sub1, comp2, sub2, way)
    mode = {"touch": "Touch", "align": "Align", None: plan["mode"]}[way]
    joint, problems = create_joint(
        doc, asm, "Distance", _ref(comp1, sub1), _ref(comp2, sub2),
        label=f"{f'Distance {distance:g} mm' if distance else mode} {comp1.Label} - {comp2.Label}", distance=distance)
    return joint, problems or ([] if distance else [f"{mode}: the faces are in one plane; sliding along it and turning in it are left"])


def apply_relation(doc, asm, kind, comp1, sub1, comp2, sub2, angle=None):
    """Parallel, Perpendicular, Angle, or Concentric (the edge of a hole and the edge of a shaft) between two picks."""
    host_type = {"Parallel": "Parallel", "Perpendicular": "Perpendicular", "Angle": "Angle", "Concentric": "Revolute"}[kind]
    stood = [(c, App.Placement(c.Placement)) for c in components(asm) if is_fixed(asm, c)]

    def settled(joint):
        if not all(c.Placement.isSame(at, 1e-6) for c, at in stood):
            raise ValueError(f"{kind} would move a fixed component; no constraint was made")
        off = joint_residual(doc, asm, joint)[0]
        if off is not None and off > 1e-3:
            raise ValueError(f"{comp1.Label} and {comp2.Label} did not come to {kind.lower()}; the other constraints prevent it")
    refs = _ref(comp1, sub1), _ref(comp2, sub2)
    problems = []
    # with the free part named first, FreeCAD's solver may move the fixed one to it (measured, 1.1.4)
    for pair in (refs, refs[::-1]):
        joint, problems = create_joint(doc, asm, host_type, *pair, label=f"{kind} {comp1.Label} - {comp2.Label}",
                                       angle=angle, settled=settled)
        if joint is not None:
            return joint, []
    return None, problems


def bond(doc, asm, comp1, comp2):
    """Weld two components together where they stand."""
    JointObject = _joint_object_module()
    group = joint_group(asm) or asm.newObject("Assembly::JointGroup", "Joints")
    stood = App.Placement(comp1.Placement), App.Placement(comp2.Placement)

    def work():
        joint = group.newObject("App::FeaturePython", "Joint")
        JointObject.Joint(joint, JointObject.JointTypes.index("Fixed"))
        _dress(joint, "ViewProviderJoint")
        joint.Label = f"Bond {comp1.Label} - {comp2.Label}"
        joint.Offset2 = stood[1].inverse().multiply(stood[0])
        joint.Proxy.setJointConnectors(joint, [_ref(comp1, ""), _ref(comp2, "")])
        if not all(c.Placement.isSame(p, 1e-6) for c, p in zip((comp1, comp2), stood)):
            raise ValueError(f"{comp1.Label} or {comp2.Label} would move; no constraint was made")
        _solve(doc, asm)
        return [joint.Name]

    ok, result = _transact(doc, "Bond", work)
    return (doc.getObject(result[0]) if ok else None), ([] if ok else result)


def apply_fit(doc, asm, comp1, sub1, comp2, sub2, seat1=None, seat2=None):
    """Fit: Align Axes on the cylindrical pair, plus Touch on the seats when
    seat subs are given. Returns ([joints], notes/problems)."""
    plan = core.infer_fit(face_descriptor(comp1, sub1),
                          face_descriptor(comp2, sub2), seat=bool(seat1 and seat2))
    if not plan["ok"]:
        return [], [plan["reason"]]
    made = []
    fixed = [(j.ObjectToGround, App.Placement(j.ObjectToGround.Placement)) for j in joints(asm)
             if is_grounded_joint(j) and j.ObjectToGround is not None]

    def fits(joint):
        off = joint_residual(doc, asm, joint)[0]
        if (off is not None and off > 1e-4) or not all(c.Placement.isSame(at, 1e-6) for c, at in fixed):
            raise ValueError(f"{comp1.Label} and {comp2.Label} did not come onto one axis; no constraint was made")
    # with the free part named first, FreeCAD's solver may move the fixed part to it (measured, 1.1.4)
    label = f"Fit (axes) {comp1.Label} - {comp2.Label}"
    joint, problems = create_joint(
        doc, asm, "Cylindrical", _ref(comp1, sub1), _ref(comp2, sub2), label=label, settled=fits)
    if joint is None:
        joint, problems = create_joint(
            doc, asm, "Cylindrical", _ref(comp2, sub2), _ref(comp1, sub1), label=label, settled=fits)
    if joint is None:
        return [], problems
    made.append(joint)
    if seat1 and seat2:
        joint, problems = create_joint(
            doc, asm, "Distance", _ref(comp1, seat1), _ref(comp2, seat2),
            label=f"Fit (seat) {comp1.Label} - {comp2.Label}", distance=0.0)
        if joint is None:
            return made, problems
        made.append(joint)
    notes = [plan["note"]] if plan["note"] else []
    notes.append(f"Fit leaves {plan['dof_left']} DOF "
                 + ("(spin)" if plan["dof_left"] == 1 else "(axial slide and spin)"))
    return made, notes


def apply_center(doc, asm, comp, comp_sub, bound1, bound1_sub, bound2, bound2_sub):
    """Center comp between two boundary planes (comp_sub: its near face)."""
    face = face_descriptor(comp, comp_sub)
    b1 = face_descriptor(bound1, bound1_sub)
    b2 = face_descriptor(bound2, bound2_sub)
    thickness = None
    if face["kind"] == "plane":
        low, high = _extent(comp, face["normal"])
        thickness = high - low
    plan = core.infer_center(face, b1, b2, thickness)
    if not plan["ok"]:
        return None, [plan["reason"]]
    axis = App.Vector(*b1["normal"])
    middle = (App.Vector(*b1["center"]).dot(axis) + App.Vector(*b2["center"]).dot(axis)) / 2

    def centred():
        low, high = _extent(comp, b1["normal"])
        return abs((low + high) / 2 - middle) <= 1e-4

    def settled(joint):
        # the sign of the distance follows the plane's own direction, which may point away from the other boundary
        if not centred():
            joint.Distance = -plan["distance"]
            _solve(doc, asm)
        if not centred():
            raise ValueError(f"{comp.Label} did not settle midway between the faces; no constraint was made")
    joint, problems = create_joint(
        doc, asm, "Distance", _ref(bound1, bound1_sub), _ref(comp, comp_sub),
        label=f"Center {comp.Label}", distance=plan["distance"], settled=settled)
    return joint, problems or [plan["note"]]


def _extent(comp, normal):
    """(lowest, highest) position of comp's bounding box along normal."""
    axis = App.Vector(*normal)
    axis.normalize()
    bb = comp.Shape.BoundBox
    at = [App.Vector(x, y, z).dot(axis) for x in (bb.XMin, bb.XMax)
          for y in (bb.YMin, bb.YMax) for z in (bb.ZMin, bb.ZMax)]
    return min(at), max(at)


def seat_faces(comp1, sub1, comp2, sub2, picked=()):
    """The two faces Fit seats against each other, as (seat1, seat2, problem). picked: [(component, sub)]
    faces the user added after the two cylinders. Without them, each part must have just one flat face across
    its axis: with two or more (a plate, a pin) either end could be meant, so none is guessed."""
    found = []
    for comp, cylinder in ((comp1, sub1), (comp2, sub2)):
        axis = face_descriptor(comp, cylinder).get("axis")
        if axis is None:
            return None, None, "Fit needs two cylindrical faces (a pin and its hole)"

        def across(sub, comp=comp, axis=axis):
            face = face_descriptor(comp, sub)
            angle = core.angle_between(face["normal"], axis) if face["kind"] == "plane" else 90.0
            return min(angle, 180 - angle) < 1.0

        if picked:
            mine = [sub for owner, sub in picked if owner is comp and sub.startswith("Face") and across(sub)]
        else:
            mine = [f"Face{i + 1}" for i in range(len(comp.Shape.Faces)) if across(f"Face{i + 1}")]
        if len(mine) != 1:
            return None, None, (f"Fit cannot tell which face of {comp.Label} to seat on: select the two "
                                "cylinders first, then one flat seat face on each part, across its axis "
                                "(or clear Seat faces)")
        found.append(mine[0])
    return found[0], found[1], ""


# ------------------------------------------------------------------ pattern
def pattern_params(comp):
    if "NXPatternLayout" not in (comp.PropertiesList or []):
        return None
    return {"layout": comp.NXPatternLayout, "count": int(comp.NXPatternCount),
            "pitch": float(comp.NXPatternPitch),
            "direction": tuple(comp.NXPatternDirection),
            "angle_pitch": float(comp.NXPatternAnglePitch),
            "axis": tuple(comp.NXPatternAxis), "center": tuple(comp.NXPatternCenter)}


def apply_component_pattern(doc, asm, comp, params):
    """Pattern a component instance over its link array. Associative: the
    parameters are stored on the link and re-applying edits the placements."""
    problems = core.validate_pattern(params)
    if problems:
        return False, problems
    if "ElementCount" not in (comp.PropertiesList or []):
        return False, [f"{comp.Label} is not a link; Pattern Component patterns "
                       "a linked component instance"]
    p = dict(core.PATTERN_DEFAULTS, **params)

    def work():
        base = comp.Placement
        if "NXPatternBase" in (comp.PropertiesList or []) and comp.NXPatternBase:
            base = _placement_from_text(comp.NXPatternBase)
        for prop, kind, value in (
                ("NXPatternLayout", "App::PropertyString", p["layout"]),
                ("NXPatternCount", "App::PropertyInteger", int(p["count"])),
                ("NXPatternPitch", "App::PropertyLength", float(p["pitch"])),
                ("NXPatternDirection", "App::PropertyVector", App.Vector(*p["direction"])),
                ("NXPatternAnglePitch", "App::PropertyAngle", float(p["angle_pitch"])),
                ("NXPatternAxis", "App::PropertyVector", App.Vector(*p["axis"])),
                ("NXPatternCenter", "App::PropertyVector", App.Vector(*p["center"])),
                ("NXPatternBase", "App::PropertyString", _placement_to_text(base))):
            if prop not in (comp.PropertiesList or []):
                comp.addProperty(kind, prop, "Component Pattern",
                                 "NX Pattern Component parameter (associative)")
            setattr(comp, prop, value)
        comp.ElementCount = int(p["count"])
        comp.ShowElement = True
        doc.recompute()
        offsets = core.pattern_offsets(p)
        for element, (translation, (axis, degrees)) in zip(comp.ElementList, offsets):
            move = App.Placement(App.Vector(*translation),
                                 App.Rotation(App.Vector(*axis), degrees))
            element.Placement = move.multiply(base)
        doc.recompute()
        return []

    return _transact(doc, f"Pattern Component {comp.Label}", work)


def _placement_to_text(plc):
    q = plc.Rotation.Q
    return ",".join(repr(float(v)) for v in
                    (plc.Base.x, plc.Base.y, plc.Base.z, q[0], q[1], q[2], q[3]))


def _placement_from_text(text):
    vals = [float(v) for v in text.split(",")]
    return App.Placement(App.Vector(*vals[:3]),
                         App.Rotation(vals[3], vals[4], vals[5], vals[6]))


# ------------------------------------------------------------------ WAVE
def wave_create(doc, source, sub, wanted_type, update="synchronized", label=None,
                container=None):
    problem = core.wave_problem(wanted_type, source.TypeId, sub)
    if problem:
        return None, [problem]
    if update not in core.BIND_MODES:
        return None, [f"unknown update mode {update!r}"]

    def work():
        binder = doc.addObject("PartDesign::SubShapeBinder", "WaveLink")
        binder.Label = label or f"WAVE {source.Label}" + (f" {sub}" if sub else "")
        binder.Support = [(source, (sub,) if sub else ("",))]
        binder.BindMode = core.BIND_MODES[update]
        for prop, kind, value in (
                ("NXWaveType", "App::PropertyString", wanted_type),
                ("NXWaveUpdate", "App::PropertyString", update)):
            binder.addProperty(kind, prop, "WAVE Geometry Linker",
                               "NX WAVE geometry type / update behaviour")
            setattr(binder, prop, value)
        if container is not None and hasattr(container, "addObject"):
            container.addObject(binder)
        doc.recompute()
        return [binder.Name]

    ok, result = _transact(doc, "WAVE Geometry Linker", work)
    return (doc.getObject(result[0]) if ok else None), ([] if ok else result)


def wave_broken(binder):
    """Broken-link reason for a binder, or ''. The host keeps the old shape
    and reports Up-to-date when the support element vanishes, so the support
    is resolved here."""
    support = getattr(binder, "Support", None) or []
    if not support:
        if getattr(binder, "BindMode", "") == "Detached":
            return ""           # detached on purpose: no link to break
        return "the link has no support"
    for source, subs in support:
        if source is None:
            return "the source part is gone"
        for sub in subs or [""]:
            if sub and element_of(source, sub) is None:
                return f"{sub} no longer exists on {source.Label}"
    return ""


def wave_update(doc, binder):
    """Update on demand: resynchronise a Frozen binder, then freeze again."""
    def work():
        mode = binder.BindMode
        binder.BindMode = "Synchronized"
        doc.recompute()
        binder.BindMode = mode if mode != "Detached" else "Frozen"
        doc.recompute()
        return []
    return _transact(doc, "Update WAVE link", work)


def wave_links(doc):
    out = []
    for obj in doc.Objects:
        if obj.TypeId != "PartDesign::SubShapeBinder":
            continue
        support = getattr(obj, "Support", None) or []
        source = support[0][0] if support else None
        sub = support[0][1][0] if support and support[0][1] else ""
        out.append({"name": obj.Name, "label": obj.Label,
                    "type": getattr(obj, "NXWaveType", None)
                            or core.wave_type(source.TypeId if source else "", sub),
                    "update": getattr(obj, "NXWaveUpdate", None)
                              or {"Synchronized": "synchronized", "Frozen": "frozen",
                                  "Detached": "detached"}.get(
                                      getattr(obj, "BindMode", ""), ""),
                    "source_label": source.Label if source else "(detached)",
                    "sub": sub, "broken": wave_broken(obj)})
    return out


# ------------------------------------------------------------------ exploded
class ExplodedView:
    """Saved exploded view (ours): steps, distance field, tracelines."""

    def __init__(self, obj):
        obj.Proxy = self
        self.setup(obj)

    def setup(self, obj):
        for prop, kind, doc_text, value in (
                ("NXExplodedSteps", "App::PropertyStringList",
                 "One JSON line per step: component name and movement vector", None),
                ("NXExplodedDistance", "App::PropertyLength",
                 "Explode distance: the longest step is scaled to this (0: as set)", 0.0),
                ("NXExplodedApplied", "App::PropertyBool",
                 "The exploded placements are currently applied", False),
                ("NXTracelines", "App::PropertyBool", "Show tracelines", True),
                ("NXExplodedSuppressedJoints", "App::PropertyStringList",
                 "Constraints suppressed while exploded (restored after)", None)):
            if prop not in (obj.PropertiesList or []):
                obj.addProperty(kind, prop, "Exploded View", doc_text)
                if value is not None:
                    setattr(obj, prop, value)

    def onDocumentRestored(self, obj):
        self.setup(obj)

    def execute(self, obj):
        pass

    def dumps(self):
        return None

    def loads(self, state):
        return None


def exploded_create(doc, asm, steps, distance=0.0, label="Exploded View"):
    """steps: [(component, (x,y,z))]. Saved in the assembly's ViewGroup."""
    group = view_group(asm)
    if group is None:
        group = asm.newObject("Assembly::ViewGroup", "Views")

    def work():
        obj = group.newObject("App::FeaturePython", "ExplodedView")
        ExplodedView(obj)
        obj.Label = label
        obj.NXExplodedSteps = [json.dumps({"component": c.Name, "vector": list(v)})
                               for c, v in steps]
        obj.NXExplodedDistance = float(distance or 0.0)
        return [obj.Name]

    ok, result = _transact(doc, "Exploded View", work)
    return (doc.getObject(result[0]) if ok else None), ([] if ok else result)


def exploded_views(asm):
    """Our saved exploded views (FreeCAD's drag explosions are not these)."""
    group = view_group(asm)
    return [o for o in (getattr(group, "Group", []) or [])
            if "NXExplodedSteps" in (o.PropertiesList or [])]


def exploded_extend(doc, obj, steps):
    """Further moves in a saved view: [(component, (x,y,z))], each from where the moves before it left the component.
    The moves so far keep their length."""
    def work():
        before = [(name, vector) for name, vector, _length in exploded_steps_of(obj)]
        obj.NXExplodedSteps = [json.dumps({"component": name, "vector": list(v)})
                               for name, v in before + [(c.Name, v) for c, v in steps]]
        obj.NXExplodedDistance = 0.0
        return []

    return _transact(doc, "Edit Exploded View", work)


def exploded_steps_of(obj):
    steps = []
    for line in getattr(obj, "NXExplodedSteps", []) or []:
        try:
            data = json.loads(line)
            steps.append((data["component"], tuple(data["vector"])))
        except Exception:
            continue
    distance = float(getattr(obj, "NXExplodedDistance", 0) or 0)
    return core.exploded_steps(steps, distance or None)


def _traceline_holder(doc, obj):
    name = obj.Name + "Tracelines"
    holder = doc.getObject(name)
    if holder is None:
        holder = doc.addObject("Part::Feature", name)
        holder.Label = obj.Label + " tracelines"
    return holder


def exploded_apply(doc, obj, applied=True):
    """Apply (or restore) the exploded placements; tracelines follow."""
    import Part
    asm = _assembly_of(obj)
    steps = exploded_steps_of(obj)
    if applied and asm is not None:
        # one explosion at a time: stacked ones would add their moves
        for other in exploded_views(asm):
            if other.Name != obj.Name and other.NXExplodedApplied:
                ok, problems = exploded_apply(doc, other, False)
                if not ok:
                    return ok, problems

    def work():
        # An explosion overrides the constraints: while it is applied the
        # joints that would pull components back are suppressed (measured:
        # otherwise the next recompute solves the explosion away), and they
        # are restored exactly as they were when the view is restored.
        if applied and not obj.NXExplodedApplied and asm is not None:
            suppressed = []
            for joint in joints(asm):
                if "Suppressed" in (joint.PropertiesList or []) and not joint.Suppressed:
                    joint.Suppressed = True
                    suppressed.append(joint.Name)
            obj.NXExplodedSuppressedJoints = suppressed
        lines = []
        for name, vector, _length in steps:
            comp = doc.getObject(name)
            if comp is None:
                continue
            sign = 1.0 if applied else -1.0
            if bool(obj.NXExplodedApplied) == applied:
                sign = 0.0
            comp.Placement.Base = comp.Placement.Base + App.Vector(
                *[sign * v for v in vector])
            if applied and obj.NXTracelines and comp.Shape is not None \
                    and not comp.Shape.isNull():
                center = comp.Shape.BoundBox.Center
                start = center - App.Vector(*vector)
                if (center - start).Length > 1e-7:
                    lines.append(Part.makeLine(start, center))
        obj.NXExplodedApplied = applied
        if not applied:
            for joint_name in list(obj.NXExplodedSuppressedJoints or []):
                joint = doc.getObject(joint_name)
                if joint is not None and "Suppressed" in (joint.PropertiesList or []):
                    joint.Suppressed = False
            obj.NXExplodedSuppressedJoints = []
        holder = _traceline_holder(doc, obj)
        holder.Shape = Part.Compound(lines) if lines else Part.Compound([])
        holder.Visibility = bool(applied and obj.NXTracelines)
        doc.recompute()
        return []

    ok, problems = _transact(doc, "Exploded View" if applied else "Restore assembly",
                             work)
    return ok, problems


def exploded_shape(doc, asm, obj):
    """Compound of the exploded component shapes + tracelines, without
    moving anything (for the drawing view)."""
    import Part
    moves = {}
    for name, vector, _l in exploded_steps_of(obj):
        moves.setdefault(name, []).append(App.Vector(*vector))
    shapes = []
    for comp in components(asm):
        if not getattr(comp, "Visibility", True) or getattr(comp, "Suppressed", False):
            continue
        shape = getattr(comp, "Shape", None)
        if shape is None or shape.isNull():
            continue
        copy = shape.copy()
        path = moves.get(comp.Name)
        if path:
            whole = sum(path, App.Vector())
            at = shape.BoundBox.Center
            if obj.NXExplodedApplied:      # the component already stands there
                at = at - whole
            else:
                copy.translate(whole)
            for move in path if obj.NXTracelines else ():
                if move.Length > 1e-7:
                    shapes.append(Part.makeLine(at, at + move))
                at = at + move
        shapes.append(copy)
    return Part.Compound(shapes) if shapes else None


def exploded_to_drawing(doc, asm, obj):
    """Place the exploded shape on a drawing page as a view of a saved shape.
    Named honestly: it is not a live NX explosion on the drawing."""
    shape = exploded_shape(doc, asm, obj)
    if shape is None:
        return None, ["nothing to draw: the assembly has no visible component shapes"]

    def work():
        holder = doc.addObject("Part::Feature", "ExplodedShape")
        holder.Label = obj.Label + " (exploded shape)"
        holder.Shape = shape
        page = doc.addObject("TechDraw::DrawPage", "ExplodedDrawing")
        page.Label = obj.Label + " drawing"
        # a page without a template cannot be opened ("Template not set")
        template = doc.addObject("TechDraw::DrawSVGTemplate", "ExplodedTemplate")
        template.Template = os.path.join(App.getResourceDir(), "Mod", "TechDraw", "Templates", "ISO",
                                         "A3_Landscape_ISO5457_advanced.svg")
        page.Template = template
        view = doc.addObject("TechDraw::DrawViewPart", "ExplodedViewDrawing")
        view.Label = obj.Label
        page.addView(view)
        view.Source = [holder]
        view.Direction = App.Vector(1, -1, 1)
        view.XDirection = App.Vector(1, 1, 0)
        view.ScaleType = "Automatic"
        view.X, view.Y = float(template.Width) / 2, float(template.Height) / 2
        doc.recompute()
        return [page.Name]

    ok, result = _transact(doc, "Exploded view on drawing", work)
    return (doc.getObject(result[0]) if ok else None), ([] if ok else result)
