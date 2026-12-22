# SPDX-License-Identifier: LGPL-2.1-or-later
"""A Mechanism as a URDF robot description (no FreeCAD).

Every link's frame lies at the joint that carries it, with its axes along the assembly's as it is drawn, so all
joints are at zero in the drawn pose, as in the Modelica model. SI units and radians."""

from xml.sax.saxutils import quoteattr

import numpy as np

from .motion_core import MotionError

KINDS = {"revolute": "revolute", "slider": "prismatic", "fixed": "fixed", "cylindrical": "cylindrical"}
ANY_SPEED, ANY_LOAD = 1e3, 1e6                               # URDF wants numbers; an assembly has none


def _n(values):
    return " ".join(f"{0.0 if abs(v) < 1e-15 else v:.12g}" for v in np.atleast_1d(values))


def names(items, taken=()):
    """Unique names without the characters that ROS tools stumble over."""
    out = list(taken)
    for text in items:
        base = "".join(c if c.isascii() and (c.isalnum() or c == "_") else "_" for c in text).strip("_") or "part"
        name, k = base, 2
        while name in out:
            name, k = f"{base}_{k}", k + 1
        out.append(name)
    return out[len(taken):]


def write(mechanism, name="", meshes=None, speeds=None):
    """(URDF text, [origin of each link's frame in the assembly, m]). ``meshes`` {link index: file name as the URDF
    shall give it}, in mm and relative to the link's frame. ``speeds`` {(joint index, row): largest speed}."""
    m, meshes, speeds = mechanism, meshes or {}, speeds or {}
    tree = m.tree()
    if tree.loops:
        raise MotionError(f"The mechanism has a closed loop (at {m.joints[tree.loops[0]].label}), which URDF cannot describe.")
    for j in m.joints:
        if j.kind not in KINDS:
            raise MotionError(f"{j.label} is a {j.kind} joint, which URDF tools do not agree on. Use Revolute, Slider, "
                              "Cylindrical and Fixed joints.")
    link = names(k.name for k in m.links)
    joint = names(j.label for j in m.joints)
    origins = [np.zeros(3) for _ in m.links]
    out = ['<?xml version="1.0"?>', f"<!-- {len(m.links) - 1} moving links. All joints are at zero as the assembly is drawn.",
           "     Speed and effort limits are placeholders where the assembly has none. -->",
           f"<robot name={quoteattr(names([name or m.name])[0])}>"]

    def body(i, title):
        k = m.links[i]
        lines = [f"  <link name={quoteattr(title)}>"]
        if i and k.mass > 0:
            c = k.inertia
            lines += ["    <inertial>", f'      <origin xyz="{_n(k.com - origins[i])}" rpy="0 0 0"/>',
                      f'      <mass value="{_n(k.mass)}"/>',
                      f'      <inertia ixx="{_n(c[0, 0])}" ixy="{_n(c[0, 1])}" ixz="{_n(c[0, 2])}" iyy="{_n(c[1, 1])}" '
                      f'iyz="{_n(c[1, 2])}" izz="{_n(c[2, 2])}"/>', "    </inertial>"]
        for what in ("visual", "collision") if i in meshes else ():
            lines += [f"    <{what}>", '      <origin xyz="0 0 0" rpy="0 0 0"/>', "      <geometry>",
                      f'        <mesh filename={quoteattr(meshes[i])} scale="0.001 0.001 0.001"/>', "      </geometry>",
                      f"    </{what}>"]
        return lines + ["  </link>"] if len(lines) > 1 else [f"  <link name={quoteattr(title)}/>"]

    def connect(title, kind, parent, child, at, axis=None, limits=(None, None), zero=0.0, speed=None):
        low, high = (None if v is None else v - zero for v in limits)
        if kind == "revolute" and low is None and high is None:
            kind = "continuous"
        lines = [f'  <joint name={quoteattr(title)} type="{kind}">', f"    <parent link={quoteattr(parent)}/>",
                 f"    <child link={quoteattr(child)}/>", f'    <origin xyz="{_n(at)}" rpy="0 0 0"/>']
        if axis is not None:
            lines.append(f'    <axis xyz="{_n(axis)}"/>')
            ends = "" if kind == "continuous" else (f'lower="{_n(-1e6 if low is None else low)}" '
                                                    f'upper="{_n(1e6 if high is None else high)}" ')
            lines.append(f'    <limit {ends}effort="{_n(ANY_LOAD)}" velocity="{_n(speed or ANY_SPEED)}"/>')
        return lines + ["  </joint>"]

    out += body(0, link[0])
    for i, parent, child in tree.steps:
        j = m.joints[i]
        forward = parent == j.a
        origins[child] = np.array(j.point_a if j.kind != "fixed" else origins[parent], float)
        at = origins[child] - origins[parent]
        # the coordinate is the motion of side 2 relative to side 1: about the other way when side 1 moves
        axis = j.axis * (1 if forward else -1)
        rows = j.free if forward else tuple(reversed(j.free))
        if j.kind == "fixed":
            out += connect(joint[i], "fixed", link[parent], link[child], at)
        elif len(rows) == 1:
            row = rows[0]
            out += connect(joint[i], KINDS[j.kind], link[parent], link[child], at, axis, j.limits.get(row, (None, None)),
                           j.zero[row], speeds.get((i, row)))
        else:                                                # a cylindrical joint: two, with an empty link between
            between = names([f"{joint[i]}_between"], link)[0]
            link.append(between)
            out.append(f"  <link name={quoteattr(between)}/>")
            for row, start, end, place in ((rows[0], link[parent], between, at), (rows[1], between, link[child], np.zeros(3))):
                title = names([f"{joint[i]}_{'slide' if row == 'tz' else 'turn'}"], joint)[0]
                joint.append(title)
                out += connect(title, "prismatic" if row == "tz" else "revolute", start, end, place, axis,
                               j.limits.get(row, (None, None)), j.zero[row], speeds.get((i, row)))
        out += body(child, link[child])
    return "\n".join([*out, "</robot>", ""]), origins


def read(text):
    """The robot description back as numbers, for checks: (links, joints, pose function)."""
    import xml.etree.ElementTree as ET
    from .motion_core import rotation
    root = ET.fromstring(text)
    joints = []
    for j in root.findall("joint"):
        numbers = lambda e, key, default: np.array([float(x) for x in (e.get(key) if e is not None else default).split()])
        joints.append((j.get("name"), j.get("type"), j.find("parent").get("link"), j.find("child").get("link"),
                       numbers(j.find("origin"), "xyz", "0 0 0"), numbers(j.find("axis"), "xyz", "0 0 1")))
    links = [k.get("name") for k in root.findall("link")]

    def pose(q):
        """{link: (R, p)} for {joint name: value}."""
        out = {links[0]: (np.eye(3), np.zeros(3))}
        for name, kind, parent, child, at, axis in joints:
            R, p = out[parent]
            p, value = p + R @ at, q.get(name, 0.0)
            out[child] = (R, p + R @ axis * value) if kind == "prismatic" else (
                R @ rotation(axis * value) if kind != "fixed" else R, p)
        return out
    return links, joints, pose
