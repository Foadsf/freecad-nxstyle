# SPDX-License-Identifier: LGPL-2.1-or-later
"""NX Part Navigator decisions: timeline rows, dependencies, details, reorder (no Qt).

Tranche 3 of the NX parity programme. NXStyle's own Part Navigator (navigator_ui)
shows a Body's history in timeline order with NX's columns and status marks, a
Dependencies panel (parents/children), a Details panel (the selected feature's
parameters), a rollback bar (Make Current) and drag-reorder. This module decides
what those show and how the host is asked to change, duck-typed so it is testable
without FreeCAD and exercisable on the real host (tests/fc_expressions.py covers the
navigator operations too).

Host semantics relied on, measured on FreeCAD 1.1.4 (tranche 3 probes):
- Body.Group is the timeline order (a feature's sketch sits before it); the solid
  chain itself is each feature's BaseFeature link, and Body.Tip is the current
  feature (None rolls back before the first feature, an empty body).
- OutList is what an object is built from (parents), InList what uses it (children).
- Reorder is rewiring the BaseFeature chain plus Group order in one transaction;
  Body.insertObject is for inserting a new feature and corrupts the chain when used
  to move an existing one (it duplicates the feature in Group and cycles the bases),
  so it is not used. A reorder the host cannot build is aborted and refused with
  the host's status, leaving the history as it was.
"""

from . import expressions_core

NOT_OFFERED = [
    ("Reference sets, arrangements, lightweight representations",
     "no equivalent in the host document model"),
    ("Timestamp-ordered history with out-of-date marks",
     "the host history is the linear BaseFeature chain; features after the "
     "rollback bar are shown rolled back, not out of date"),
]

# NX names for the host feature types NXStyle already calls by those names elsewhere.
TYPE_NAMES = {
    "PartDesign::Pad": "Extrude",
    "PartDesign::Pocket": "Extrude (Subtract)",
    "PartDesign::Revolution": "Revolve",
    "PartDesign::Groove": "Revolve (Subtract)",
    "PartDesign::Fillet": "Edge Blend",
    "PartDesign::Chamfer": "Chamfer",
    "PartDesign::Draft": "Draft",
    "PartDesign::Thickness": "Shell",
    "PartDesign::Hole": "Hole",
    "PartDesign::LinearPattern": "Pattern",
    "PartDesign::PolarPattern": "Circular Pattern",
    "PartDesign::Mirrored": "Mirror Feature",
    "PartDesign::MultiTransform": "Multi-Transform",
    "PartDesign::AdditiveBox": "Block",
    "PartDesign::AdditiveCylinder": "Cylinder",
    "PartDesign::AdditiveCone": "Cone",
    "PartDesign::AdditiveSphere": "Sphere",
    "Sketcher::SketchObject": "Sketch",
    "PartDesign::Plane": "Datum Plane",
    "PartDesign::Line": "Datum Axis",
    "PartDesign::Point": "Datum Point",
    "PartDesign::CoordinateSystem": "Datum CSYS",
    "PartDesign::Body": "Body",
    "Spreadsheet::Sheet": "Expressions",
}


def not_offered_note():
    return "Not offered: " + "; ".join(f"{name} ({why})" for name, why in NOT_OFFERED)


def type_name(obj):
    tid = getattr(obj, "TypeId", "") or ""
    if tid in TYPE_NAMES:
        return TYPE_NAMES[tid]
    return tid.split("::")[-1] or "Object"


def kind_of(obj):
    tid = getattr(obj, "TypeId", "") or ""
    if _derived(obj, "PartDesign::Body"):
        return "body"
    if tid == "Sketcher::SketchObject" or _derived(obj, "Sketcher::SketchObject"):
        return "sketch"
    if tid in ("PartDesign::Plane", "PartDesign::Line", "PartDesign::Point",
               "PartDesign::CoordinateSystem") or _derived(obj, "Part::Datum"):
        return "datum"
    if _derived(obj, "PartDesign::Feature"):
        return "feature"
    return "object"


def _derived(obj, kind):
    try:
        return bool(obj.isDerivedFrom(kind))
    except Exception:
        return getattr(obj, "TypeId", "") == kind


def is_suppressed(obj):
    return "Suppressed" in (getattr(obj, "PropertiesList", []) or []) \
        and bool(getattr(obj, "Suppressed", False))


def suppression_binding(obj):
    for prop, expr in getattr(obj, "ExpressionEngine", []) or []:
        if prop == "Suppressed":
            return expr
    return None


def has_error(obj):
    try:
        return "Invalid" in obj.State or "Error" in obj.State
    except Exception:
        return False


def error_text(obj):
    try:
        return obj.getStatusString() or ""
    except Exception:
        return ""


def solid_features(body):
    """The Body's solid features in timeline (Group) order."""
    return [o for o in getattr(body, "Group", []) or [] if kind_of(o) == "feature"]


def timeline_rows(body):
    """One row per Group object: the NX Part Navigator's tree under a Body.

    status is 'current' for the tip feature, 'suppressed', 'failed', 'rolled-back'
    for features after the tip, else ''. A feature can be several at once (the tip
    can be suppressed); flags carry each mark separately for the UI's icons.
    """
    tip = getattr(body, "Tip", None)
    rows, past_tip = [], tip is None
    for obj in getattr(body, "Group", []) or []:
        kind = kind_of(obj)
        current = tip is not None and obj is tip
        row = {"name": obj.Name, "label": obj.Label, "type": type_name(obj),
               "kind": kind, "current": current,
               "suppressed": is_suppressed(obj), "failed": has_error(obj),
               "error": error_text(obj) if has_error(obj) else "",
               "rolled_back": bool(past_tip and kind == "feature" and not current),
               "suppression_binding": suppression_binding(obj)}
        if current:
            past_tip = True
        row["status"] = ("current" if current else
                         "failed" if row["failed"] else
                         "suppressed" if row["suppressed"] else
                         "rolled-back" if row["rolled_back"] else "")
        rows.append(row)
    return rows


def bodies(doc):
    return [o for o in doc.Objects if kind_of(o) == "body"]


def other_objects(doc):
    """Top-level objects outside any Body (the expression sheet, datums, links...)."""
    inside = set()
    for body in bodies(doc):
        inside.update(o.Name for o in getattr(body, "Group", []) or [])
        origin = getattr(body, "Origin", None)
        if origin is not None:
            inside.add(origin.Name)
            inside.update(o.Name for o in getattr(origin, "OriginFeatures", []) or [])
    return [o for o in doc.Objects
            if o.Name not in inside and kind_of(o) != "body"
            and getattr(o, "TypeId", "") != "App::Origin"]


def dependencies(obj):
    """(parents, children): what obj is built from, what uses obj (host OutList/InList).

    The containing Body is neither (it is the history, not a dependency), duplicates
    and the object itself are dropped, order is the host's.
    """
    def clean(objs):
        out, seen = [], set()
        for o in objs or []:
            if o is obj or o.Name in seen or kind_of(o) == "body":
                continue
            seen.add(o.Name)
            out.append({"name": o.Name, "label": o.Label, "type": type_name(o),
                        "kind": kind_of(o)})
        return out
    return clean(getattr(obj, "OutList", [])), clean(getattr(obj, "InList", []))


_SKIP_DETAILS = {"Shape", "AddSubShape", "PreviewShape", "SuppressedShape",
                 "ShapeMaterial", "ExpressionEngine", "Label2", "Visibility",
                 "_Body", "_ElementMapVersion", "Placement"}


def detail_rows(obj):
    """[(parameter, value text, expression)] for the Details panel.

    Hidden properties and shape carriers are left out; a property driven by an
    expression shows the expression beside its current value, as NX's Details does.
    """
    bindings = {prop.lstrip("."): expr
                for prop, expr in getattr(obj, "ExpressionEngine", []) or []}
    rows = []
    for prop in getattr(obj, "PropertiesList", []) or []:
        if prop in _SKIP_DETAILS or prop.startswith("_"):
            continue
        try:
            if "Hidden" in (obj.getEditorMode(prop) or []):
                continue
        except Exception:
            pass
        try:
            value = getattr(obj, prop)
        except Exception:
            continue
        rows.append((prop, _value_text(value), bindings.get(prop, "")))
    return rows


def _value_text(value):
    if value is None:
        return ""
    if isinstance(value, bool):
        return "True" if value else "False"
    if isinstance(value, (int, float)):
        return expressions_core.describe_value(value)[0]
    if getattr(value, "Unit", None) is not None:
        return expressions_core.describe_value(value)[0]
    if isinstance(value, str):
        return value
    if isinstance(value, (list, tuple)):
        if len(value) == 2 and hasattr(value[0], "Label"):
            subs = value[1] if isinstance(value[1], (list, tuple)) else [value[1]]
            return value[0].Label + (":" + ",".join(str(s) for s in subs if s) if any(subs) else "")
        return ", ".join(_value_text(v) for v in value)
    label = getattr(value, "Label", None)
    return label if label else str(value)


# ------------------------------------------------------------------ operations
def _transact(doc, name, work):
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


def make_current(doc, body, feature):
    """Move the rollback bar: feature becomes the tip (None = before the first)."""
    label = feature.Label if feature is not None else "start of history"
    return _transact(doc, f"Make Current: {label}",
                     lambda: setattr(body, "Tip", feature))


def toggle_suppress(doc, feature):
    """Suppress/unsuppress one feature; an expression-driven state refuses, with why."""
    binding = suppression_binding(feature)
    if binding:
        return False, [f"{feature.Label} is suppressed by expression ({binding}); "
                       "change the expression or unbind it in Expressions (Ctrl+E)"]
    if "Suppressed" not in (getattr(feature, "PropertiesList", []) or []):
        return False, [f"{feature.Label} cannot be suppressed"]
    return _transact(doc, "Suppress" if not feature.Suppressed else "Unsuppress",
                     lambda: setattr(feature, "Suppressed", not feature.Suppressed))


def rename(doc, obj, label):
    label = (label or "").strip()
    if not label:
        return False, ["a name cannot be empty"]
    return _transact(doc, f"Rename {obj.Label}", lambda: setattr(obj, "Label", label))


def delete_dependents(body, feature):
    """Objects that use the feature, beyond the next feature in the chain.

    The next feature's BaseFeature link is repaired by the delete itself, so it is
    not a dependent the user must be warned about; a pattern listing the feature as
    an original, a sketch attached to its face, and the like are.
    """
    _parents, children = dependencies(feature)
    return [c for c in children
            if not (c["kind"] == "feature" and _base_of(body, c["name"]) is feature)]


def _base_of(body, name):
    for f in solid_features(body):
        if f.Name == name:
            return getattr(f, "BaseFeature", None)
    return None


def delete_feature(doc, body, feature):
    """Delete one feature, repairing the chain and the tip. One undo step.

    The profile sketch is kept (NX keeps the section available to reuse); objects
    that depended on the feature beyond the chain are the caller's warning to show
    before calling this.
    """
    def work():
        base = getattr(feature, "BaseFeature", None)
        for f in solid_features(body):
            if getattr(f, "BaseFeature", None) is feature:
                f.BaseFeature = base
        if getattr(body, "Tip", None) is feature:
            body.Tip = base
        doc.removeObject(feature.Name)
    ok, problems = _transact(doc, f"Delete {feature.Label}", work)
    if ok:
        broken = [f.Label for f in solid_features(body) if has_error(f)]
        if broken:
            problems = [f"deleted, but these features now fail: {', '.join(broken)}"]
    return ok, problems


def plan_move(rows, moved_name, target_name, after):
    """The feature order after dragging one feature before/after another, or a refusal.

    rows is timeline_rows(body); only solid features reorder. Returns
    (new_feature_names, problem).
    """
    features = [r["name"] for r in rows if r["kind"] == "feature"]
    if moved_name not in features:
        return None, "only solid features can be reordered in the history"
    if target_name not in features:
        return None, "drop the feature on another feature in the same Body"
    if moved_name == target_name:
        return None, ""
    order = [n for n in features if n != moved_name]
    i = order.index(target_name) + (1 if after else 0)
    order.insert(i, moved_name)
    if order == features:
        return None, ""
    return order, ""


def apply_reorder(doc, body, new_order):
    """Rewire the BaseFeature chain to new_order (feature names). One undo step.

    Group order follows (a feature's profile sketch travels with it). If the host
    cannot build the new order -- a feature that was fine now fails -- the whole
    move is aborted and refused with the host's status for that feature.
    """
    by_name = {f.Name: f for f in solid_features(body)}
    if set(new_order) != set(by_name):
        return False, ["the new order does not match the Body's features"]
    for f in by_name.values():
        if "BaseFeature" not in (getattr(f, "PropertiesList", []) or []):
            return False, [f"{f.Label} has no BaseFeature link to rewire; "
                           "this history cannot be reordered here"]
    was_failed = {f.Name for f in by_name.values() if has_error(f)}
    group = list(getattr(body, "Group", []) or [])
    profiles = {}
    for f in by_name.values():
        profile = getattr(f, "Profile", None)
        if isinstance(profile, (list, tuple)):
            profile = profile[0] if profile else None
        if profile is not None and profile in group:
            profiles[f.Name] = profile
    # Group order follows the chain, with each profile sketch travelling with its
    # feature; everything else (datums, other sketches) keeps its place: the new
    # feature order fills the slots the features and their profiles occupied.
    slots = [o for o in group if o.Name in by_name or o in profiles.values()]
    refill = []
    for name in new_order:
        if name in profiles:
            refill.append(profiles[name])
        refill.append(by_name[name])
    refill += [o for o in slots if o not in refill]
    new_group, it = [], iter(refill)
    for o in group:
        new_group.append(next(it) if o in slots else o)
    new_group += [o for o in refill if o not in new_group]

    # A Tip at the end of the history follows the end; one set back with Make Current stays on its feature
    tip = getattr(body, "Tip", None)
    old_last = list(by_name)[-1] if by_name else None
    at_end = tip is not None and getattr(tip, "Name", None) == old_last

    doc.openTransaction("Reorder features")
    try:
        previous = None
        for name in new_order:
            by_name[name].BaseFeature = previous
            previous = by_name[name]
        body.Group = new_group
        if at_end:
            body.Tip = by_name[new_order[-1]]
        doc.recompute()
        newly_failed = [by_name[n] for n in new_order
                        if has_error(by_name[n]) and n not in was_failed]
        if newly_failed:
            f = newly_failed[0]
            raise RuntimeError(
                f"{f.Label} cannot build in that position"
                + (f": {error_text(f)}" if error_text(f) else "")
                + "; the history is unchanged")
    except Exception as e:
        doc.abortTransaction()
        doc.recompute()
        return False, [str(e)]
    doc.commitTransaction()
    doc.recompute()
    return True, []


# ------------------------------------------------------------ Edit with Rollback
_ROLLBACK_STACK: dict[str, tuple[str, str]] = {}


def begin_edit_with_rollback(doc, body, feature):
    """Roll ``body.Tip`` back to ``feature``, remembering the prior Tip so downstream features replay later."""
    if doc is None or body is None or feature is None:
        return False, ["need a Body and feature to roll back"]
    if kind_of(feature) != "feature":
        return False, [f"{feature.Label} is not a Body feature"]
    key = f"{doc.Name}:{body.Name}"
    cur_tip = getattr(body, "Tip", None)
    if key not in _ROLLBACK_STACK and cur_tip is not None:
        _ROLLBACK_STACK[key] = (cur_tip.Name, feature.Name)
    ok, problems = make_current(doc, body, feature)
    if not ok:
        _ROLLBACK_STACK.pop(key, None)
    return ok, problems


def rollback_pending(doc, body) -> str | None:
    """Return the saved Tip feature name if ``body`` has an active Edit-with-Rollback session."""
    if doc is None or body is None:
        return None
    entry = _ROLLBACK_STACK.get(f"{doc.Name}:{body.Name}")
    return entry[0] if entry else None


def finish_edit_with_rollback(doc, body):
    """Restore ``body.Tip`` to the feature saved by ``begin_edit_with_rollback`` and replay history."""
    if doc is None or body is None:
        return False, ["no Body active"]
    key = f"{doc.Name}:{body.Name}"
    entry = _ROLLBACK_STACK.pop(key, None)
    if entry is None:
        return False, ["no rollback session active on this Body"]
    saved_name = entry[0]
    target = doc.getObject(saved_name)
    if target is None:
        feats = solid_features(body)
        target = feats[-1] if feats else None
    if target is None:
        return False, [f"saved Tip {saved_name} no longer exists"]
    return make_current(doc, body, target)
