# SPDX-License-Identifier: LGPL-2.1-or-later
"""Opens an NX, Parasolid, JT or PLM XML file by what it holds, not by its extension (no FreeCAD).

``.prt`` alone is used by NX, Creo and Pro/ENGINEER, older SolidWorks and others, so the
first bytes decide.
"""

from __future__ import annotations

import os

from . import jt_core, jt_read, nx_container, nx_part, plmxml_read, xt_core, xt_read
from .exchange_model import ExchangeError, Result

NX, PARASOLID, JT, PLMXML = "Siemens NX part", "Parasolid XT", "JT", "PLM XML"
SUPPORTED = (NX, PARASOLID, JT, PLMXML)

EXTENSIONS = (".prt", ".x_t", ".x_b", ".xmt_txt", ".xmt_bin", ".xmt", ".p_t", ".p_b", ".xmp_txt", ".xmp_bin", ".jt",
              ".plmxml", ".prtxml")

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
    result.files.append(path)
    if not result.bodies:
        raise ExchangeError("Nothing in this Parasolid file could be read"
                            + (": " + "; ".join(result.missing[:12]) if result.missing else "") + ".")
    return result
