# SPDX-License-Identifier: LGPL-2.1-or-later
"""The component tree that NX keeps in an assembly part, in the stream FastLoad/Structure (no FreeCAD).

The stream is a list of tagged arrays.  Worked out from an openly published NIST
assembly and its JT export: names of the parts, the part of each component, and one
placement per component that is not at the origin, as x axis, y axis and origin.  A
hash table ties the two lists together.  Nothing about the stream is published, so
every relation that can be checked is checked, and any doubt raises ``StructureError``.
"""

from __future__ import annotations

from dataclasses import dataclass
import struct


class StructureError(Exception):
    """The component tree does not have the shape that is known."""


@dataclass
class Occurrence:
    part: str                 # name of the part, without its extension
    x_axis: tuple = (1.0, 0.0, 0.0)
    y_axis: tuple = (0.0, 1.0, 0.0)
    origin: tuple = (0.0, 0.0, 0.0)


class _Reader:
    def __init__(self, data: bytes, at: int = 0) -> None:
        self.data, self.at = data, at

    def take(self, count: int) -> bytes:
        got = self.data[self.at:self.at + count]
        if len(got) != count:
            raise StructureError("the stream ends inside a list")
        self.at += count
        return got

    def number(self) -> int:
        """One, two, four or five bytes, told apart by the first."""
        first = self.take(1)[0]
        if first < 0x80:
            return first
        if first < 0xC0:
            return (first & 0x3F) << 8 | self.take(1)[0]
        if first < 0xE0:
            return (first & 0x1F) << 24 | int.from_bytes(self.take(3), "big")
        if first in (0xE0, 0xFF):
            return int.from_bytes(self.take(4), "big")
        raise StructureError(f"unknown number form {first:#x}")

    def real(self) -> float:
        """A double with its exponent range cut down: 1, 4 or 8 bytes."""
        first = self.data[self.at] if self.at < len(self.data) else 0
        if first < 2:
            self.at += 1
            return float(first)
        size = {1: 8, 2: 4}.get(first >> 5 & 3)
        if size is None:
            raise StructureError(f"unknown real form {first:#x}")
        raw = self.take(size)
        head = (struct.unpack(">H", raw[:2])[0] & 0x1FFF) + 0x2FE0
        value, = struct.unpack(">d", struct.pack(">H", head) + raw[2:].ljust(6, b"\0"))
        return -value if first & 0x80 else value

    def strings(self, kind: int) -> list[str]:
        """``01 count (kind length text 0)*``; both numbers are one more than they count."""
        if self.take(1) != b"\1":
            raise StructureError("no list")
        count = self.number() - 1
        out = []
        if count < 1:
            raise StructureError("no strings")
        for _ in range(count):
            if self.take(1)[0] != kind:
                raise StructureError("no string")
            size = self.number() - 2
            if size < 0:
                raise StructureError("no text")
            out.append(self.take(size).decode("utf-8", "replace"))
            if self.take(1) != b"\0":
                raise StructureError("a string is not ended")
        return out

    def numbers(self) -> list[int]:
        if self.take(1) != b"\1":
            raise StructureError("no list")
        count = self.number() - 1
        if count < 0 or count > len(self.data) - self.at:
            raise StructureError("a list is longer than the stream")
        return [self.number() for _ in range(count)]


def occurrences(data: bytes) -> list[Occurrence]:
    """Components of the assembly, in the order NX lists them; an empty list for a part without any."""
    if len(data) < 64:
        return []
    names, parts, start = _parts(data)
    if not names:
        return []
    count = len(parts)
    frames = _frames(data[:start], count)
    order = _order(data, start, count, len(frames))
    out = []
    for part, at in zip(parts, order):
        item = Occurrence(names[part - 1])
        if at is not None:
            f = frames[at]
            item.x_axis, item.y_axis, item.origin = tuple(f[:3]), tuple(f[3:6]), tuple(f[6:])
        out.append(item)
    return out


def _parts(data: bytes):
    """Part names, the part number of each component, and where the names start."""
    at = data.find(b"\1")
    while at >= 0:
        r = _Reader(data, at)
        try:
            names = r.strings(4)
            parts = r.numbers()
            idents = r.strings(3)
            if parts and len(idents) == len(names) and set(parts) == set(range(1, len(names) + 1)):
                return names, parts, at
        except StructureError:
            pass
        at = data.find(b"\1", at + 1)
    return [], [], 0


def _frames(data: bytes, most: int) -> list[list[float]]:
    """The longest list of nine reals each whose axes are unit vectors at right angles."""
    at = data.find(b"\1")
    while at >= 0:
        r = _Reader(data, at + 1)
        try:
            count = r.number()
            if count >= 9 and count % 9 == 0 and count // 9 <= most:
                frames = [[r.real() for _ in range(9)] for _ in range(count // 9)]
                if all(_square(f) for f in frames):
                    return frames
        except StructureError:
            pass
        at = data.find(b"\1", at + 1)
    return []


def _square(f) -> bool:
    x, y = f[:3], f[3:6]
    dots = (sum(a * a for a in x) - 1, sum(a * a for a in y) - 1, sum(a * b for a, b in zip(x, y)))
    return all(abs(d) < 1e-4 for d in dots) and all(abs(v) < 1e9 for v in f[6:])


def _order(data: bytes, start: int, count: int, frames: int) -> list:
    """For each component the number of its placement, or None: two tables over the same slots.

    Each placement belongs to exactly one component; a pair of tables that says otherwise is
    about something else.
    """
    at = data.find(b"\1", start)
    while at >= 0:
        r = _Reader(data, at)
        try:
            first = r.numbers()
            size = len(first)
            if size >= count and size & (size - 1) == 0 and size >= 2:
                used = _used(r.numbers(), size)
                if len(used) == count and sorted(first[i] for i in used) == list(range(1, count + 1)):
                    second = r.numbers()
                    out: list = [None] * count
                    for i in used if len(second) == size else ():
                        out[first[i] - 1] = second[i] - 1 if second[i] else None
                    if sorted(i for i in out if i is not None) == list(range(frames)):
                        return out
        except StructureError:
            pass
        at = data.find(b"\1", at + 1)
    raise StructureError("the table that ties components to placements was not found")


def _used(words, size) -> list[int]:
    """Slots in use: two bits per slot, 2 for a slot that is taken."""
    if len(words) != (size + 15) // 16:
        raise StructureError("no slot marks")
    return [i for i in range(size) if words[i // 16] >> 2 * (i % 16) & 3 == 2]
