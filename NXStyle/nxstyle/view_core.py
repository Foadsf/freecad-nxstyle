# SPDX-License-Identifier: LGPL-2.1-or-later
"""NX view styles and clip sections: the pure mapping and plane maths.

No Qt and no FreeCAD here. NX's view style set is wider than Coin's draw styles; each NX
style maps to the closest host draw style and carries its honest difference, so the ribbon
never offers a style the renderer cannot draw (``commands.py`` runs the mapping, the
View tab shows it, docs/differences names the ceiling). A clip section is a plane
(point + normal); the dialog defines it by datum plane, selected planar face or offset
from one of those, and the host clips with ``View3DInventor.toggleClippingPlane``.
"""

import math

# id, NX label, host draw-style sub-action, what differs ("" = the host draws it as NX does)
VIEW_STYLES = [
    ("shaded_with_edges", "Shaded with Edges", "Std_DrawStyleFlatLines", ""),
    ("shaded", "Shaded", "Std_DrawStyleShaded", ""),
    ("wireframe_hidden", "Wireframe with Hidden Edges", "Std_DrawStyleHiddenLine",
     "the host also draws the triangles of its display mesh"),
    ("static_wireframe", "Static Wireframe", "Std_DrawStyleWireframe",
     "the host draws no silhouettes of curved faces"),
    ("no_shading", "No Shading", "Std_DrawStyleNoShading",
     "flat colour per face; NX has no exact equivalent, kept for host parity"),
    ("points", "Points", "Std_DrawStylePoints",
     "vertices only; NX offers this inside its wireframe options, not as a style"),
]
# NX styles with no host equivalent: named, never offered as dead controls.
VIEW_STYLES_NOT_OFFERED = [
    ("Studio", "Coin has no studio lighting / environment shading"),
    ("Shaded with Deselected Edges", "the host cannot dim edges by selection state"),
    ("Face Analysis / curvature shading", "no per-face curvature shader in the host view"),
    ("Partially Shaded", "the host shades a whole object or not at all"),
]


def view_style(style_id):
    for row in VIEW_STYLES:
        if row[0] == style_id:
            return {"id": row[0], "label": row[1], "host": row[2], "difference": row[3]}
    return None


# ------------------------------------------------------------------ clip planes
DATUM_PLANES = {                       # name -> (point, normal)
    "XY": ((0.0, 0.0, 0.0), (0.0, 0.0, 1.0)),
    "XZ": ((0.0, 0.0, 0.0), (0.0, 1.0, 0.0)),
    "YZ": ((0.0, 0.0, 0.0), (1.0, 0.0, 0.0)),
}


def _unit(v):
    n = math.sqrt(sum(x * x for x in v))
    if n == 0:
        raise ValueError("zero-length plane normal")
    return tuple(x / n for x in v)


def clip_plane(point, normal, offset=0.0, flip=False):
    """(point, unit normal) moved `offset` mm along the normal; flip reverses which side
    is kept. The kept side is the one the normal points away from in the host's clip
    placement (verified on the real host probe); flip is how the user chooses."""
    n = _unit(normal)
    at = tuple(p + offset * x for p, x in zip(point, n))
    if flip:                                  # the other side of the same plane
        n = tuple(0.0 - x for x in n)
    return at, n


def plane_from_face(centre, normal, offset=0.0, flip=False):
    return clip_plane(centre, normal, offset, flip)


def plane_basis(normal):
    """(x_axis, y_axis) spanning the plane, for building the host placement: x is any
    direction across the plane, y = normal × x, so (x, y, normal) is right-handed."""
    n = _unit(normal)
    seed = (0.0, 0.0, 1.0) if abs(n[2]) < 0.9 else (1.0, 0.0, 0.0)
    x = _unit(tuple(seed[i] - sum(seed[j] * n[j] for j in range(3)) * n[i] for i in range(3)))
    y = (n[1] * x[2] - n[2] * x[1], n[2] * x[0] - n[0] * x[2], n[0] * x[1] - n[1] * x[0])
    return x, y


SECTION_TYPES = [
    ("one_plane", "One Plane"),
    ("two_planes", "Two Parallel Planes"),
    ("box", "Box"),
]


def two_plane_section(point, normal, offset=0.0, thickness=20.0, flip=False):
    """Two opposing parallel clip planes bounding a slice of ``thickness`` mm.

    Returns ``[(p1, n1), (p2, n2)]`` where each normal points outward from the
    kept slab (matching ``clip_plane``'s convention).
    """
    if thickness <= 0:
        raise ValueError("Slice thickness must be positive.")
    n = _unit(normal)
    half = 0.5 * float(thickness)
    p_pos, n_pos = clip_plane(point, n, offset + half, flip=flip)
    p_neg, n_neg = clip_plane(point, n, offset - half, flip=not flip)
    return [(p_pos, n_pos), (p_neg, n_neg)]


def box_section_planes(centre=(0.0, 0.0, 0.0), sizes=(100.0, 100.0, 100.0)):
    """Six outward-facing clip planes bounding an axis-aligned box section."""
    cx, cy, cz = (float(c) for c in centre)
    dx, dy, dz = (float(s) for s in sizes)
    if dx <= 0 or dy <= 0 or dz <= 0:
        raise ValueError("Box section extents must all be positive.")
    hx, hy, hz = 0.5 * dx, 0.5 * dy, 0.5 * dz
    return [
        ((cx + hx, cy, cz), (1.0, 0.0, 0.0)),
        ((cx - hx, cy, cz), (-1.0, 0.0, 0.0)),
        ((cx, cy + hy, cz), (0.0, 1.0, 0.0)),
        ((cx, cy - hy, cz), (0.0, -1.0, 0.0)),
        ((cx, cy, cz + hz), (0.0, 0.0, 1.0)),
        ((cx, cy, cz - hz), (0.0, 0.0, -1.0)),
    ]
