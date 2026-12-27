# SPDX-License-Identifier: LGPL-2.1-or-later
"""Shared parameter-mapping helpers for the NX modelling interiors (tranche 2).

Each command family (dressup, pattern/mirror, rib) has a *_core module holding its parameter
set, validation and the mapping onto the PartDesign feature that does the work, exactly as
hole_core does for Hole. This module is the part they share: reading numbers off a feature,
merging defaults/remembered/params, and writing properties with every refusal reported
instead of silently dropped.

Honesty rules, from the parity programme: an NX option with no PartDesign equivalent is not
offered (each core's NOT_OFFERED, shown in its dialog), never a dead control. A property the
running FreeCAD does not have, or an enum value it does not accept, is reported by the
apply step. Exact NX field order/naming beyond the gap analysis sources is low-confidence
and follows the conventions of the existing NXStyle dialogs.
"""

import math


def num(value):
    """A float from a number or a FreeCAD Quantity-like (with .Value), else None."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    v = getattr(value, "Value", None)
    return float(v) if isinstance(v, (int, float)) else None


def merged(defaults, params=None, remembered=None):
    """defaults <- remembered <- params, known keys only."""
    out = dict(defaults)
    for source in (remembered, params):
        if source:
            out.update({k: v for k, v in source.items() if k in defaults})
    return out


def enumerations(feature, prop):
    getter = getattr(feature, "getEnumerationsOfProperty", None)
    if getter is None:
        return None
    try:
        values = getter(prop)
    except Exception:
        return None
    return list(values) if values else None


def apply_props(feature, pairs):
    """Write [(property, value)] onto feature; return [(property, reason)] unhonoured.

    A missing property or an enum value this FreeCAD does not accept is reported, never
    silently dropped (the dialog then names it in its status line).
    """
    skipped = []
    props = set(getattr(feature, "PropertiesList", []) or [])
    for name, value in pairs:
        if props and name not in props:
            skipped.append((name, f"this FreeCAD's {getattr(feature, 'TypeId', 'feature')} "
                                  f"has no {name} property"))
            continue
        allowed = enumerations(feature, name)
        if allowed is not None and isinstance(value, str) and value not in allowed:
            skipped.append((name, f"{value!r} is not one of {allowed} on this FreeCAD"))
            continue
        try:
            setattr(feature, name, value)
        except Exception as e:
            skipped.append((name, str(e)))
    return skipped


def read_nums(feature, mapping, out):
    """out[key] = numeric feature property, for each (key, property) that reads as a number."""
    for key, prop in mapping:
        v = num(getattr(feature, prop, None))
        if v is not None:
            out[key] = v
    return out


def positive(problems, params, key, label, allow_zero=False):
    """Append a problem unless params[key] is a finite positive (or non-negative) length."""
    v = num(params.get(key))
    if v is None or not math.isfinite(v) or v < 0 or (v == 0 and not allow_zero):
        problems.append(f"{label} must be a {'non-negative' if allow_zero else 'positive'} length")
        return None
    return v


def angle_between(problems, params, key, label, lo, hi, inclusive_hi=False):
    v = num(params.get(key))
    ok = v is not None and math.isfinite(v) and lo < v and (v <= hi if inclusive_hi else v < hi)
    if not ok:
        problems.append(f"{label} must be between {lo:g} and {hi:g} degrees")
        return None
    return v


def base_link(picks):
    """The (object, [sub-names]) link a dressup feature's Base takes from element picks.

    Picks of one body's tip feature: the leaf object is that feature and the elements are
    its EdgeN/FaceN names. Returns None when there are no picks or they span objects.
    """
    if not picks:
        return None
    leaf = picks[0].leaf
    if leaf is None or any(p.leaf is not leaf for p in picks):
        return None
    return leaf, [p.element for p in picks if p.element]


def ref_link(pick):
    """The (object, [sub-name]) link a reference property takes from one pick, or None."""
    if pick is None or pick.leaf is None:
        return None
    return pick.leaf, [pick.element] if pick.element else [""]


def link_picks(link):
    """[(object, sub-name)] an existing link property stands for (Edit Parameters)."""
    if not link:
        return []
    try:
        obj, subs = link[0], link[1]
    except (TypeError, IndexError):
        return []
    if obj is None:
        return []
    if isinstance(subs, str):
        subs = [subs]
    return [(obj, sub or "") for sub in (subs or [""])]


def not_offered_note(not_offered):
    if not not_offered:
        return ""
    return "Not offered: " + "; ".join(f"{name} ({why})" for name, why in not_offered)
