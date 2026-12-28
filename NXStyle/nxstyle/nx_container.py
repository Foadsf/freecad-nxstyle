# SPDX-License-Identifier: LGPL-2.1-or-later
"""The named streams inside an NX or Unigraphics .prt file (no FreeCAD).

Two containers are in use.  Files from about NX 12 on start with ``SPLMSSTR`` and
hold two directories of ``name, offset, size``; older ones are OLE compound files,
the format published by Microsoft as [MS-CFB].  Both hold the same streams: the
model is ``UG_PART/UG_PART``, with Parasolid data as zlib blocks inside it.

The layout of the first was worked out from openly published NIST models, not
from any Siemens code.  Offsets, sizes and chains are checked against the file
before they are used.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import re
import struct
import zlib

from . import xt_core

SPLMSSTR = b"SPLMSSTR"
OLE = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
MAX_ENTRIES = 100_000
MAX_UNPACKED = 1024 * 1024 * 1024
_FREE = 0xFFFFFFFA        # sector numbers from here on are marks, not sectors
_PLAIN = re.compile(rb"PS\0\0\0.: TRANSMIT FILE ", re.S)
_ZLIB = re.compile(rb"\x78[\x01\x5e\x9c\xda]")


class ContainerError(Exception):
    """The file is not an NX container, or its directory is damaged."""


@dataclass
class Container:
    kind: str                                      # "SPLMSSTR" or "OLE"
    data: bytes
    streams: dict = field(default_factory=dict)    # name without the leading /Root/ -> list of (offset, size)

    def read(self, name: str) -> bytes:
        return b"".join(self.data[a:a + n] for a, n in self.streams.get(name, ()))

    def names(self, prefix: str = "") -> list[str]:
        return [n for n in self.streams if n.startswith(prefix)]


def is_container(head: bytes) -> bool:
    return head.startswith((SPLMSSTR, OLE))


def open_container(data: bytes) -> Container:
    if data.startswith(SPLMSSTR):
        return _splmsstr(data)
    if data.startswith(OLE):
        return _ole(data)
    raise ContainerError("the file does not start like an NX part: neither SPLMSSTR nor an OLE compound file")


# --------------------------------------------------------------------------- SPLMSSTR
def _directory(data: bytes, at: int, count: int, streams: dict) -> None:
    if count > MAX_ENTRIES:
        raise ContainerError(f"the directory claims {count} entries")
    for _ in range(count):
        if at + 4 > len(data):
            raise ContainerError("the file ends inside its directory")
        size, = struct.unpack_from("<I", data, at)
        if size > 4096 or at + 20 + size > len(data):
            raise ContainerError(f"the directory is damaged at byte {at}")
        name = data[at + 4:at + 4 + size].decode("utf-8", "replace")
        offset, length = struct.unpack_from("<QQ", data, at + 4 + size)
        at += 20 + size
        if name.endswith("/"):
            continue                                # a folder: the 16 bytes are its identifier
        if offset + length > len(data):
            raise ContainerError(f"stream {name} lies past the end of the file: the file is cut off")
        streams[name.lstrip("/").removeprefix("Root/")] = [(offset, length)]


def _splmsstr(data: bytes) -> Container:
    if len(data) < 0x23:
        raise ContainerError("the file ends inside its header")
    if data[0x19:0x1F] != b"HEADER":
        raise ContainerError(f"SPLMSSTR container version {data[8]} is laid out in a way that is not known here")
    out = Container("SPLMSSTR", data)
    _directory(data, 0x23, struct.unpack_from("<I", data, 0x1F)[0], out.streams)
    second, = struct.unpack_from("<Q", data, 0x11)
    if second:
        if data[second:second + 6] != b"FOOTER" or second + 10 > len(data):
            raise ContainerError("the second directory is missing: the file is cut off")
        _directory(data, second + 10, struct.unpack_from("<I", data, second + 6)[0], out.streams)
    return out


# --------------------------------------------------------------------------- OLE compound file
def _ole(data: bytes) -> Container:
    if len(data) < 512:
        raise ContainerError("the file ends inside its header")
    shift, small_shift = struct.unpack_from("<HH", data, 30)
    if shift not in (9, 12) or small_shift != 6:
        raise ContainerError("the OLE header has impossible sector sizes")
    size, small = 1 << shift, 1 << small_shift
    fat_count, first_dir = struct.unpack_from("<II", data, 44)
    cutoff, small_fat, small_count, extra, extra_count = struct.unpack_from("<5I", data, 56)
    total = len(data) // size + 1

    def sector(i):
        at = (i + 1) * size
        if at + size > len(data) + size - 1:
            raise ContainerError(f"sector {i} lies past the end of the file: the file is cut off")
        return at

    def table(i):
        return struct.unpack(f"<{size // 4}I", data[sector(i):sector(i) + size].ljust(size, b"\xff"))

    lists = [i for i in struct.unpack_from("<109I", data, 76) if i < _FREE]
    seen: set[int] = set()
    while extra < _FREE:
        if extra in seen:
            raise ContainerError("the sector table runs in a circle")
        seen.add(extra)
        got = table(extra)
        lists += [i for i in got[:-1] if i < _FREE]
        extra = got[-1]
    if len(lists) > total or fat_count > total:
        raise ContainerError("the sector table is larger than the file")
    fat: list[int] = []
    for i in lists:
        fat += table(i)

    def chain(at, links, what):
        out, used = [], set()
        while at < _FREE:
            if at in used or at >= len(links):
                raise ContainerError(f"the chain of sectors of {what} is broken")
            used.add(at)
            out.append(at)
            at = links[at]
        return out

    folder = b"".join(data[sector(i):sector(i) + size] for i in chain(first_dir, fat, "the directory"))
    entries = []
    for at in range(0, len(folder) - 127, 128):
        length = struct.unpack_from("<H", folder, at + 64)[0]
        name = folder[at:at + max(0, min(length, 64) - 2)].decode("utf-16-le", "replace")
        left, right, child = struct.unpack_from("<3I", folder, at + 68)
        start, = struct.unpack_from("<I", folder, at + 116)
        long, = struct.unpack_from("<Q", folder, at + 120)
        entries.append((name, folder[at + 66], left, right, child, start, long if shift == 12 else long & 0xFFFFFFFF))
    if not entries or entries[0][1] != 5:
        raise ContainerError("the OLE directory has no root")
    short = [j for i in chain(small_fat, fat, "the short sector table") for j in table(i)]
    host = chain(entries[0][5], fat, "the short streams")

    out = Container("OLE", data)
    todo, visited = [(entries[0][4], "")], set()
    while todo:
        i, path = todo.pop()
        if i >= _FREE or i in visited:
            continue
        if i >= len(entries):
            raise ContainerError("the OLE directory refers to an entry that does not exist")
        visited.add(i)
        name, kind, left, right, child, start, length = entries[i]
        todo += [(left, path), (right, path)]
        if kind == 1:
            todo.append((child, f"{path}{name}/"))
        elif kind == 2:
            if length > len(data):
                raise ContainerError(f"stream {path}{name} is larger than the file: the file is cut off")
            pieces, unit = [], size
            if length < cutoff:
                unit = small
                for j in chain(start, short, path + name) if length else ():
                    if j * small // size >= len(host):
                        raise ContainerError(f"stream {path}{name} lies outside the short streams")
                    pieces.append(sector(host[j * small // size]) + j * small % size)
            else:
                pieces = [sector(j) for j in chain(start, fat, path + name)]
            if len(pieces) * unit < length:
                raise ContainerError(f"stream {path}{name} is shorter than its directory says")
            spans, rest = [], length
            for at in pieces:
                if rest <= 0:
                    break
                spans.append((at, min(unit, rest)))
                rest -= unit
            out.streams[path + name] = spans
    return out


# --------------------------------------------------------------------------- Parasolid data in a stream
def unpack(data: bytes, at: int, limit: int = MAX_UNPACKED) -> tuple[bytes, int]:
    """One zlib block and the byte after it."""
    worker = zlib.decompressobj()
    try:
        out = worker.decompress(memoryview(data)[at:], limit)
    except zlib.error as err:
        raise ContainerError(f"the compressed block at byte {at} is damaged ({err})") from err
    if not worker.eof:
        raise ContainerError(f"the compressed block at byte {at} is larger than {limit >> 20} MB"
                             if len(out) >= limit else f"the compressed block at byte {at} is cut off")
    return out, len(data) - len(worker.unused_data)


def parasolid_blocks(data: bytes, limit: int = MAX_UNPACKED) -> list[tuple[str, bytes]]:
    """``(guise, stream)`` of every Parasolid stream: guise is partition, deltas or transmit.

    OLE parts hold the streams as they are, the later ones as zlib blocks.  A stream
    that is not packed runs to the start of the next one: read it with ``whole=False``.
    """
    limit = min(limit, max(1 << 26, 100 * len(data)))      # real streams shrink to a third or so
    out: list[tuple[str, bytes]] = []
    plain = [m.start() for m in _PLAIN.finditer(data)]
    for at, stop in zip(plain, [*plain[1:], len(data)]):
        out.append((_guise(data[at:at + 200]), data[at:stop]))
    at = 0
    while True:
        found = _ZLIB.search(data, at)
        if found is None:
            return out
        at = found.start()
        try:
            head = zlib.decompressobj().decompress(memoryview(data)[at:at + 512], 256)
        except zlib.error:
            head = b""
        if not xt_core.is_binary(head):
            at += 1
            continue
        block, at = unpack(data, at, limit)
        limit -= len(block)
        out.append((_guise(block[:200]), block))


def _guise(head: bytes) -> str:
    guise = re.search(rb"TRANSMIT FILE \((\w+)\)", head)
    return guise.group(1).decode() if guise else "transmit"
