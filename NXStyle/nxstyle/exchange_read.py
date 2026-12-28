# SPDX-License-Identifier: LGPL-2.1-or-later
"""Opens an NX, Parasolid, JT or PLM XML file by what it holds, not by its extension (no FreeCAD).

``.prt`` alone is used by NX, Creo and Pro/ENGINEER, older SolidWorks and others, so the
first bytes decide.
"""

from __future__ import annotations

import os
import struct

from . import jt_core, nx_container, plmxml_read, xt_core
from .exchange_model import ExchangeError, Result

NX, PARASOLID, JT, PLMXML = "Siemens NX part", "Parasolid XT", "JT", "PLM XML"
SUPPORTED = (NX, PARASOLID, JT, PLMXML)

#: What the file dialogs offer; ``NXStyle/Init.py`` tells FreeCAD the same.
FILTERS = (
    ("Siemens NX", (".prt",)),
    ("Parasolid", (".x_t", ".x_b", ".xmt_txt", ".xmt_bin", ".xmt", ".p_t", ".p_b", ".xmp_txt", ".xmp_bin")),
    ("JT", (".jt",)),
    ("PLM XML", (".plmxml", ".prtxml")),
)
EXTENSIONS = tuple(e for _name, group in FILTERS for e in group)

_OTHERS = (
    (b"#UGC:", "a Creo or Pro/ENGINEER file (they use .prt and .asm as well). Export it as STEP from there"),
    (b"ISO-10303-21", "a STEP file. Give it the extension .step and open it again"),
    (b"PK\x03\x04", "a ZIP archive. Unpack it first and open the file inside"),
    (b"%PDF", "a PDF document"),
    (b"\x1f\x8b", "a gzip archive. Unpack it first"),
    (b"HM_ARCHIVE_ID", "an I-DEAS archive, which is not supported"),
)


def recognise(head: bytes) -> tuple[str, str]:
    """(one of ``SUPPORTED`` or "", what else it is) for the first 64 KB of a file."""
    if nx_container.is_container(head):
        return NX, ""
    if jt_core.is_jt(head):
        return JT, ""
    root = plmxml_read.root_name(head[:65536])
    if root == "PLMXML":
        return PLMXML, ""
    if root:
        return "", f"an XML file of another kind (<{root}>); of XML files only PLM XML is read"
    for mark, name in _OTHERS:
        if head.lstrip(b"\xef\xbb\xbf \r\n\t").startswith(mark):
            return "", name
    if (head[:4] == b"PS\0\0" or b"**END_OF_HEADER" in head or b"TRANSMIT FILE" in head[:4096]
            or b"**ABCDEFGHIJKLMNOPQRSTUVWXYZ" in head[:4096] or xt_core.is_text(head)):
        return PARASOLID, ""
    return "", "no NX, Parasolid, JT or PLM XML file"


def recognise_file(path: str) -> tuple[str, str]:
    try:
        with open(path, "rb") as file:
            head = file.read(65536)
    except OSError as err:
        raise ExchangeError(f"{os.path.basename(path)} cannot be opened: {err.strerror}.") from err
    if not head:
        return "", "an empty file"
    return recognise(head)


def read(path: str) -> Result:
    """The components of a file; ``ExchangeError`` says in plain words why there are none."""
    return _read(path, 0).finish()


def _read(path: str, _depth: int) -> Result:
    path = os.path.abspath(path)
    name = os.path.splitext(os.path.basename(path))[0]
    kind, other = recognise_file(path)
    if not kind:
        raise ExchangeError(f"{os.path.basename(path)} is {other}.")
    if _depth > 4:
        raise ExchangeError(f"{os.path.basename(path)}: the files refer to each other too many times.")
    from . import jt_read, nx_part, xt_read     # these need numpy, which comes with FreeCAD; the dialogs do not

    try:
        if kind == NX:
            return nx_part.read(path)
        if kind == JT:
            return jt_read.read(path)
        if kind == PLMXML:
            return plmxml_read.read(path, lambda other_path: _read(other_path, _depth + 1))
        with open(path, "rb") as file:
            result = xt_read.read(file.read(), name)
    except OSError as err:
        raise ExchangeError(f"{os.path.basename(path)} cannot be opened: {err.strerror}.") from err
    except (RecursionError, MemoryError) as err:
        raise ExchangeError(f"{os.path.basename(path)} is damaged or too large to be read ({type(err).__name__}).") from err
    except (ArithmeticError, AttributeError, LookupError, TypeError, ValueError, struct.error) as err:
        # the readers check what they use; whatever slips through a check is still a damaged file, not a crash
        raise ExchangeError(f"{os.path.basename(path)} is damaged, or holds something that is not known here "
                            f"({type(err).__name__}: {err}).") from err
    result.files.append(path)
    if not result.bodies:
        raise ExchangeError("Nothing in this Parasolid file could be read"
                            + (": " + "; ".join(result.missing[:12]) if result.missing else "") + ".")
    return result


def describe(path: str) -> str:
    """What a file holds, in words, without building anything from it."""
    result = read(path)
    parts = list(result.root.walk())
    counts = {kind: sum(b.kind == kind for b in result.bodies) for kind in ("solid", "sheet", "facets")}
    lines = [os.path.basename(path), f"Kind: {result.format}" + (f", {result.version}" if result.version else ""),
             "Different bodies: " + (", ".join(f"{n} {kind}" for kind, n in counts.items() if n) or "none"),
             f"Different parts and assemblies: {len(parts)}, from {max(1, len(result.files))} file(s)"]
    layers = sorted({b.layer for b in result.bodies if b.layer is not None})
    if layers:
        lines.append("Layers: " + ", ".join(str(n) for n in layers))
    lines.append("")
    left = 200

    def show(component, name, depth):
        nonlocal left
        left -= 1
        if left < 0:
            return
        more = f" [{component.name}]" if name and component.name and name != component.name else ""
        lines.append("  " * depth + (name or component.name or "(no name)") + more)
        for body in component.bodies:
            size = f"{len(body.triangles)} triangles" if body.kind == "facets" else f"{body.faces} faces, exact"
            lines.append("  " * (depth + 1) + f"- {body.kind} {body.name}: {size}")
        if depth < 1:
            lines.extend("  " * (depth + 1) + f"{k} = {v}" for k, v in list(component.attributes.items())[:40])
        for child, _place, label in component.children:
            show(child, label, depth + 1)

    show(result.root, "", 0)
    if left < 0:
        lines.append(f"and {-left} more")
    for title, texts in (("Not read:", result.missing), ("Good to know:", result.notes)):
        if texts:
            lines += ["", title] + [f"  - {t}" for t in texts]
    return "\n".join(lines)
