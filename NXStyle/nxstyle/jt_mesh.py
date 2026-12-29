# SPDX-License-Identifier: LGPL-2.1-or-later
"""Triangles of a JT file: number packets, quantised points, mesh topology.

Written from Siemens' published "JT File Format Reference", version 8.1 (JT 8
shapes), 9.5 (JT 9) and 10 (JT 10).  See :mod:`jt_core` for the notice that
goes with them.

JT 8 stores strips of triangles.  JT 9 and 10 store the mesh as a graph: how
many polygons meet in each point, in the order a walk over the mesh visits
them, and the reader repeats the walk.  Both write their whole numbers in
"packets" squeezed with one of several coders.  JT 9 and 10 also store check
sums over the numbers; every one of them is compared here, so a coder that
went wrong gives an error and never a wrong shape.

Only positions are kept.  Normals, vertex colours and texture coordinates are
passed over.
"""

import struct
import zlib
from bisect import bisect_right

from .jt_core import JTError, POLYGON_LOD, TRI_STRIP_LOD, Reader

#: No packet may claim more numbers than this.
VALUE_LIMIT = 50_000_000
#: Packets nest: "no deeper than eight" in JT 10, three in JT 9.
DEPTH_LIMIT = 12


# -- bits --------------------------------------------------------------------

class _Bits:
    """Reads whole numbers of a few bits, highest bit first."""

    def __init__(self, data, order=">"):
        if order == "<":
            words = len(data) // 4
            data = struct.pack(">%dI" % words,
                               *struct.unpack("<%dI" % words, data))
        self.text = (bin(int.from_bytes(b"\1" + data, "big"))[3:])
        self.at = 0

    def take(self, count):
        if count == 0:
            return 0
        piece = self.text[self.at:self.at + count]
        if len(piece) < count:
            raise JTError("a packet of numbers ends too early")
        self.at += count
        return int(piece, 2)

    def signed(self, count):
        value = self.take(count)
        if count and value >> (count - 1):
            value -= 1 << count
        return value

    def nibbles(self):
        """A signed number in steps of four bits, each with a "more" bit."""
        value = size = 0
        while True:
            value |= self.take(4) << size
            size += 4
            if not self.take(1):
                break
            if size >= 32:
                raise JTError("a number in a packet is too long")
        if value >> (size - 1):
            value -= 1 << size
        return value


def _wrap(value):
    """The value as a signed 32-bit number."""
    value &= 0xFFFFFFFF
    return value - 0x100000000 if value & 0x80000000 else value


# -- coders ------------------------------------------------------------------

def _bit_length_8(bits, count, length):
    """JT 8: every number carries a change of its field width."""
    text = bits.text
    if length > len(text):
        raise JTError("a packet of numbers ends too early")
    values = []
    at = width = 0
    while at < length:
        if text[at] == "1":
            at += 1
            step = text[at:at + 1]
            if not step:
                raise JTError("a packet of numbers ends too early")
            change = 2 if step == "1" else -2
            while text[at:at + 1] == step and at < length:
                width += change
                at += 1
        at += 1
        if not 0 <= width <= 32 or at + width > length:
            raise JTError("a packet of numbers is damaged")
        if width:
            value = int(text[at:at + width], 2)
            if text[at] == "1":
                value -= 1 << width
            at += width
        else:
            value = 0
        values.append(value)
    if len(values) != count:
        raise JTError("a packet of numbers has the wrong length")
    return values


def _bit_length_9(bits, count, major):
    """JT 9 and 10: one width for all, or blocks of equal width.

    The JT 10 reference prints this coder with nibbles for the limits and
    the mean.  JT 9 files give the widths of those in six bits each instead;
    that is seen in the files, and the check sums confirm it.
    """
    if not bits.take(1):
        if major >= 10:
            low, high = bits.nibbles(), bits.nibbles()
        else:
            widths = bits.take(6), bits.take(6)
            low, high = bits.signed(widths[0]), bits.signed(widths[1])
        width = ((high - low) & 0xFFFFFFFF).bit_length()
        return [_wrap(bits.take(width) + low) for _ in range(count)]
    if major >= 10:
        mean, step_bits, run_bits = bits.nibbles(), 4, 4
    else:
        mean, step_bits, run_bits = (bits.signed(32), bits.take(3),
                                     bits.take(3))
    if not step_bits or not run_bits:
        raise JTError("a packet of numbers is damaged")
    ends = -(1 << step_bits - 1), (1 << step_bits - 1) - 1
    values = []
    width = 0
    while len(values) < count:
        while True:
            change = bits.signed(step_bits)
            width += change
            if change not in ends:
                break
        if not 0 <= width <= 32:
            raise JTError("a packet of numbers is damaged")
        run = bits.take(run_bits)
        for _ in range(run):
            values.append(_wrap(bits.signed(width) + mean))
    if len(values) != count:
        raise JTError("a packet of numbers has the wrong length")
    return values


class _Table:
    """How often each value occurs; None stands for "written elsewhere"."""

    def __init__(self):
        self.values = []
        self.counts = []
        self.following = []

    def finish(self):
        self.starts = []
        total = 0
        for count in self.counts:
            self.starts.append(total)
            total += count
        self.total = total


def _arithmetic(bits, count, tables, others):
    text = bits.text + "0" * 32
    size = len(text)
    low, high = 0, 0xFFFF
    code = int(text[:16], 2)
    at = 16
    table = tables[0]
    first = tables[0]
    values = []
    for _ in range(count):
        if at >= size:
            raise JTError("a packet of numbers ends too early")
        total = table.total
        span = high - low + 1
        place = ((code - low + 1) * total - 1) // span
        if not 0 <= place < total:
            raise JTError("a packet of numbers is damaged")
        entry = bisect_right(table.starts, place) - 1
        start = table.starts[entry]
        high = low + span * (start + table.counts[entry]) // total - 1
        low = low + span * start // total
        while True:
            if not (low ^ high) & 0x8000:
                pass
            elif low & 0x4000 and not high & 0x4000:
                code ^= 0x4000
                low &= 0x3FFF
                high |= 0x4000
            else:
                break
            low = low << 1 & 0xFFFF
            high = high << 1 & 0xFFFF | 1
            if at >= size:
                raise JTError("a packet of numbers ends too early")
            code = code << 1 & 0xFFFF | (text[at] == "1")
            at += 1
        value = table.values[entry]
        if value is not None:
            values.append(value)
        elif table is first:
            values.append(next(others, None))
        if len(tables) > 1:
            table = tables[table.following[entry]]
    if values and None in values:
        raise JTError("a packet of numbers lacks some of its values")
    return values


def _huffman(bits, length, tables, others):
    """JT 8 only.  The order of the heap decides the code words."""
    trees = [_huffman_tree(table) for table in tables]
    text = bits.text
    if length > len(text):
        raise JTError("a packet of numbers ends too early")
    current = 0
    node = trees[0]
    values = []
    if node[1] is None:
        raise JTError("a packet of numbers has a table of one entry")
    for at in range(length):
        node = node[1] if text[at] == "1" else node[2]
        if node[1] is None:
            entry = node[3]
            table = tables[current]
            value = table.values[entry]
            if value is not None:
                values.append(value)
            elif current == 0:
                value = next(others, None)
                if value is None:
                    raise JTError("a packet of numbers lacks some values")
                values.append(value)
            current = table.following[entry]
            node = trees[current]
    return values


def _huffman_tree(table):
    """Nodes are (count, branch for 1, branch for 0, entry)."""
    heap = []

    def add(node):
        heap.append(node)
        i = len(heap)
        while i > 1 and heap[i // 2 - 1][0] > node[0]:
            heap[i - 1] = heap[i // 2 - 1]
            i //= 2
        heap[i - 1] = node

    def least():
        top = heap[0]
        last = heap.pop()
        size = len(heap)
        if size:
            i, child = 1, 2
            while child <= size:
                if child < size and heap[child - 1][0] > heap[child][0]:
                    child += 1
                if last[0] < heap[child - 1][0]:
                    break
                heap[i - 1] = heap[child - 1]
                i, child = child, child * 2
            heap[i - 1] = last
        return top

    for entry, count in enumerate(table.counts):
        add((count, None, None, entry))
    while len(heap) > 1:
        one = least()
        two = least()
        add((one[0] + two[0], one, two, -1))
    return heap[0]


# -- packets -----------------------------------------------------------------


def _words(reader):
    count = reader.i32()
    if count < 0 or count * 4 > reader.left():
        raise JTError("a packet of numbers is longer than the file")
    return reader.raw(count * 4)


def _check_count(count):
    if not 0 <= count <= VALUE_LIMIT:
        raise JTError("a packet claims %d numbers" % count)
    return count


def packet_8(reader, depth=0):
    """An "Int32 Compressed Data Packet" of JT 8."""
    if depth > DEPTH_LIMIT:
        raise JTError("packets of numbers are nested too deep")
    coder = reader.u8()
    if coder == 0:
        raw = _words(reader)
        return list(struct.unpack("%s%di" % (reader.order, len(raw) // 4),
                                  raw))
    tables, others = [], []
    if coder in (2, 3):
        tables = _tables_8(reader)
        if reader.i32() > 0:
            others = packet_8(reader, depth + 1)
    elif coder != 1:
        raise JTError("numbers are packed in an unknown way (%d)" % coder)
    length = reader.i32()
    count = _check_count(reader.i32())
    symbols = reader.i32() if len(tables) > 1 else count
    raw = _words(reader)
    if not tables:
        return _bit_length_8(_Bits(raw, reader.order), count, length)
    if length == 0 and len(others) == count:
        return others
    _check_count(symbols)
    source = iter(others)
    if coder == 2:
        if len(tables) == 1 and len(tables[0].values) == 1:
            value = tables[0].values[0]
            values = others if value is None else [value] * count
        else:
            values = _huffman(_Bits(raw, reader.order), length, tables,
                              source)
    else:
        values = _arithmetic(_Bits(raw, reader.order), symbols, tables,
                             source)
    if len(values) != count or next(source, None) is not None:
        if not (coder == 2 and values is others and len(others) == count):
            raise JTError("a packet of numbers has the wrong length")
    return values


def _tables_8(reader):
    count = reader.u8()
    if count not in (1, 2):
        raise JTError("a packet has %d tables" % count)
    bits = _Bits(reader.data[reader.at:reader.at + (1 << 22)])
    tables = []
    value_bits = least = 0
    values = {}
    for number in range(count):
        entries = bits.take(32)
        symbol_bits, count_bits = bits.take(6), bits.take(6)
        if number == 0:
            value_bits = bits.take(6)
        next_bits = bits.take(6)
        if number == 0:
            least = _wrap(bits.take(32))
        table = _Table()
        if not 0 < entries <= 1 << 16:
            raise JTError("a table of %d entries in a packet" % entries)
        for _ in range(entries):
            symbol = bits.take(symbol_bits) - 2
            table.counts.append(bits.take(count_bits))
            value = _wrap(bits.take(value_bits if number == 0 else 0) + least)
            if number == 0:
                values[symbol] = value
            elif symbol != -2:
                value = values.get(symbol)
                if value is None:
                    raise JTError("a table of a packet is damaged")
            table.values.append(None if symbol == -2 else value)
            following = bits.take(next_bits)
            if following >= count:
                raise JTError("a table of a packet is damaged")
            table.following.append(following)
        table.finish()
        if table.total <= 0:
            raise JTError("a table of a packet is empty")
        tables.append(table)
    reader.raw((bits.at + 7) // 8)
    return tables


def packet_9(reader, depth=0, major=9):
    """The packet of JT 9 ("Mk. 2") and, with major 10, that of JT 10."""
    if depth > DEPTH_LIMIT:
        raise JTError("packets of numbers are nested too deep")
    count = _check_count(reader.i32())
    if count == 0:
        return []
    coder = reader.u8()
    if coder == 4:
        chop = reader.u8()
        if chop == 0:
            values = packet_9(reader, depth + 1, major)
        else:
            bias, span = reader.i32(), reader.u8()
            shift = span - chop
            if not 0 <= shift <= 32:
                raise JTError("a packet of numbers is damaged")
            top = packet_9(reader, depth + 1, major)
            low = packet_9(reader, depth + 1, major)
            if len(top) != len(low):
                raise JTError("a packet of numbers has the wrong length")
            values = [_wrap((b | a << shift) + bias)
                      for a, b in zip(top, low)]
    elif coder == 5 and major >= 10:
        news = iter(packet_9(reader, depth + 1, major))
        places = packet_9(reader, depth + 1, major)
        window, values = [], []
        for place in places:
            if place == -1:
                value = next(news, None)
                if value is None:
                    raise JTError("a packet lacks some of its values")
            elif 0 <= place < len(window):
                value = window.pop(place)
            else:
                raise JTError("a packet of numbers is damaged")
            window.insert(0, value)
            del window[16:]
            values.append(value)
    elif coder in (0, 1, 3):
        length = reader.i32()
        if length < 0:
            raise JTError("a packet of numbers is damaged")
        raw = reader.raw((length + 31) // 32 * 4)
        if coder == 0:
            values = list(struct.unpack(
                "%s%di" % (reader.order, len(raw) // 4), raw))
        elif coder == 1:
            values = _bit_length_9(_Bits(raw, reader.order), count, major)
        else:
            table = _table_9(reader, major)
            # JT 10 leaves the packet of the other values out when the table
            # has no entry that stands for them.
            others = (packet_9(reader, depth + 1, major)
                      if major < 10 or None in table.values else [])
            if length == 0 and len(others) == count:
                return others
            source = iter(others)
            values = _arithmetic(_Bits(raw, reader.order), count, [table],
                                 source)
            if next(source, None) is not None:
                raise JTError("a packet of numbers has the wrong length")
    else:
        raise JTError("numbers are packed in an unknown way (%d)" % coder)
    if len(values) != count:
        raise JTError("a packet of numbers has the wrong length")
    return values


def _table_9(reader, major):
    bits = _Bits(reader.data[reader.at:reader.at + (1 << 20)])
    entries = bits.take(16)
    symbol_bits = 0 if major >= 10 else bits.take(6)
    count_bits = bits.take(6)
    value_bits = bits.take(7 if major >= 10 else 6)
    least = _wrap(bits.take(32))
    table = _Table()
    for _ in range(entries):
        if major >= 10:
            escape = bits.take(1) == 1
        else:
            escape = bits.take(symbol_bits) == 0
        table.counts.append(bits.take(count_bits))
        value = _wrap(bits.take(value_bits) + least)
        table.values.append(None if escape else value)
        table.following.append(0)
    table.finish()
    if table.total <= 0:
        raise JTError("a table of a packet is empty")
    reader.raw((bits.at + 7) // 8)
    return table


# -- predictors --------------------------------------------------------------

def _lag(values):
    """Each number after the fourth is a difference to the one before."""
    values = list(values)
    for i in range(4, len(values)):
        values[i] = _wrap(values[i] + values[i - 1])
    return values


def _stride(values):
    values = list(values)
    for i in range(4, len(values)):
        values[i] = _wrap(values[i] + 2 * values[i - 1] - values[i - 2])
    return values


def _strip(values):
    values = list(values)
    for i in range(4, len(values)):
        step = values[i - 2] - values[i - 4]
        if not -8 < step < 8:
            step = 2
        values[i] = _wrap(values[i] + values[i - 2] + step)
    return values


# -- check sums --------------------------------------------------------------

def _mix(a, b, c):
    m = 0xFFFFFFFF
    a = (a - b - c & m) ^ c >> 13
    b = (b - c - a & m) ^ (a << 8 & m)
    c = (c - a - b & m) ^ b >> 13
    a = (a - b - c & m) ^ c >> 12
    b = (b - c - a & m) ^ (a << 16 & m)
    c = (c - a - b & m) ^ b >> 5
    a = (a - b - c & m) ^ c >> 3
    b = (b - c - a & m) ^ (a << 10 & m)
    c = (c - a - b & m) ^ b >> 15
    return a, b, c


def hash32(words, seed=0):
    """Bob Jenkins' public-domain hash of 1996 over 32-bit words."""
    m = 0xFFFFFFFF
    size = len(words)
    a = b = 0x9E3779B9
    c = seed
    whole = size - size % 3
    for i in range(0, whole, 3):
        a, b, c = _mix(a + words[i] & m, b + words[i + 1] & m,
                       c + words[i + 2] & m)
    c += size
    if size - whole == 2:
        b += words[whole + 1]
    if size - whole >= 1:
        a += words[whole]
    return _mix(a & m, b & m, c & m)[2]


def hash16(shorts, seed=0):
    """The same over 16-bit numbers; the length counts those."""
    m = 0xFFFFFFFF
    size = len(shorts)
    a = b = 0x9E3779B9
    c = seed
    whole = size - size % 6
    for i in range(0, whole, 6):
        s = shorts[i:i + 6]
        a, b, c = _mix(a + s[0] + (s[1] << 16) & m,
                       b + s[2] + (s[3] << 16) & m,
                       c + s[4] + (s[5] << 16) & m)
    s = list(shorts[whole:]) + [0] * 6
    c += size + (s[4] << 16)
    a += s[0] + (s[1] << 16)
    b += s[2] + (s[3] << 16)
    return _mix(a & m, b & m, c & m)[2]


def _unsigned(values):
    return [value & 0xFFFFFFFF for value in values]


# -- the walk over the mesh --------------------------------------------------

class _Walk:
    """Repeats the walk of the writer and collects the polygons.

    ``corners[p]`` lists the points of polygon p and ``rings[q]`` the
    polygons around point q, both in order; -1 marks what is not known yet.
    """

    def __init__(self, degrees, valences, split_points, split_places):
        self.degrees = [iter(symbols) for symbols in degrees]
        self.valences = valences
        self.split_points = iter(split_points)
        self.split_places = iter(split_places)
        self.corners = []
        self.rings = []
        self.free = []
        self.done = []
        self.active = []

    def run(self):
        while self._new_polygon():
            polygon = len(self.corners) - 1
            for slot in range(len(self.corners[polygon])):
                self._activate(polygon, slot)
            while True:
                point = self._next()
                if point < 0:
                    break
                self._complete_point(point)
                self.done[point] = True
        for symbols in self.degrees + [self.split_points, self.split_places]:
            if next(symbols, None) is not None:
                raise JTError("the mesh of a shape is damaged")
        return self.corners

    def _new_polygon(self):
        number = len(self.corners)
        if number >= len(self.valences):
            return False
        size = self.valences[number]
        if not 0 < size <= 1 << 20:
            raise JTError("the mesh of a shape is damaged")
        self.corners.append([-1] * size)
        return True

    def _context(self, corners):
        known = total = 0
        for point in corners:
            if point >= 0:
                known += 1
                total += len(self.rings[point])
        size = len(corners)
        if size == 3:
            middle = known * 6
            return 0 if total < middle else 1 if total == middle else 2
        if size == 4:
            middle = known * 4
            return 3 if total < middle else 4 if total == middle else 5
        return 6 if size == 5 else 7

    def _activate(self, polygon, slot):
        """The next point of a polygon: a new one, or one met before."""
        corners = self.corners[polygon]
        degree = next(self.degrees[self._context(corners)], None)
        if degree is None or degree < 0:
            raise JTError("the mesh of a shape is damaged")
        if degree:
            if degree > 1 << 20:
                raise JTError("the mesh of a shape is damaged")
            point = len(self.rings)
            ring = [-1] * degree
            ring[0] = polygon
            self.rings.append(ring)
            self.free.append(degree - 1)
            self.done.append(False)
            corners[slot] = point
            self.active.append(point)
            return
        back = next(self.split_points, None)
        place = next(self.split_places, None)
        if (back is None or place is None
                or not 0 < back <= len(self.active)):
            raise JTError("the mesh of a shape is damaged")
        point = self.active[-back]
        if not 0 <= place < len(self.rings[point]):
            raise JTError("the mesh of a shape is damaged")
        corners[slot] = point
        self._link(polygon, slot, point, place)

    def _next(self):
        """Of the last 16 open points the one with the least left to do."""
        active, done = self.active, self.done
        while active and done[active[-1]]:
            active.pop()
        best, least = -1, 9999999
        i = len(active) - 1
        while i >= max(0, len(active) - 16):
            point = active[i]
            if done[point]:
                del active[i]
            elif self.free[point] < least:
                least = self.free[point]
                best = point
            i -= 1
        return best

    def _complete_point(self, point):
        ring = self.rings[point]
        while -1 in ring:
            place = ring.index(-1)
            if not self._new_polygon():
                raise JTError("the mesh of a shape is damaged")
            polygon = len(self.corners) - 1
            self.corners[polygon][0] = point
            self._link(polygon, 0, point, place)
            self._complete_polygon(polygon, place)

    def _complete_polygon(self, polygon, place):
        """Join the polygon to every neighbour that is already there."""
        corners, rings = self.corners[polygon], self.rings
        size = len(corners)
        i = 1
        here, at = corners[0], place
        while i < size and corners[i] != -1:
            at = (at - 1) % len(rings[here])
            other = rings[here][at]
            if other == -1:
                break
            here = corners[i]
            at = (self._find(rings[here], other) - 1) % len(rings[here])
            self._link(polygon, i, here, at)
            i += 1
        if i >= size:
            return
        first = i
        i = size - 1
        here, at = corners[0], place
        while corners[i] != -1:
            at = (at + 1) % len(rings[here])
            other = rings[here][at]
            if other == -1:
                break
            here = corners[i]
            at = (self._find(rings[here], other) + 1) % len(rings[here])
            self._link(polygon, i, here, at)
            i -= 1
            if i < first:
                return
        for slot in range(first, i + 1):
            self._activate(polygon, slot)

    @staticmethod
    def _find(items, wanted):
        try:
            return items.index(wanted)
        except ValueError:
            raise JTError("the mesh of a shape is damaged") from None

    def _link(self, polygon, slot, point, place):
        """Put the polygon into the ring of a point; learn from neighbours."""
        ring = self.rings[point]
        corners = self.corners[polygon]
        if ring[place] != polygon:
            self.free[point] -= 1
        ring[place] = polygon
        size = len(corners)
        before = ring[(place - 1) % len(ring)]
        if before != -1:
            other = self.corners[before]
            at = self._find(other, point)
            after = (slot + 1) % size
            if corners[after] == -1:
                corners[after] = other[(at - 1) % len(other)]
        behind = ring[(place + 1) % len(ring)]
        if behind != -1:
            other = self.corners[behind]
            at = self._find(other, point)
            earlier = (slot - 1) % size
            if corners[earlier] == -1:
                corners[earlier] = other[(at + 1) % len(other)]


# -- shapes ------------------------------------------------------------------

def _quantizers(reader):
    return [(reader.f32(), reader.f32(), reader.u8()) for _ in range(3)]


def _spread(codes, quantizer):
    """Whole-number codes back to positions between the two limits."""
    low, high, bits = quantizer
    top = (1 << bits) - 1
    step = (high - low) / top
    return [low + (code & 0xFFFFFFFF) * step for code in codes]


def _coordinates_9(reader, major, packet):
    """The "Compressed Vertex Coordinate Array" of JT 9 and 10."""
    count = _check_count(reader.i32())
    parts = reader.u8()
    quantizers = _quantizers(reader)
    if parts != 3:
        raise JTError("points with %d coordinates" % parts)
    # The references print a sum word by word for plain positions; the files
    # hold one over each whole list.  Either proves the numbers right.
    seed = single = 0
    axes = []
    for part in range(3):
        if quantizers[part][2] == 0:
            if major >= 10:
                raw = _unsigned(_lag(packet(reader)))
            else:
                heads = _unsigned(_lag(packet(reader)))
                tails = _unsigned(_lag(packet(reader)))
                if len(heads) != len(tails):
                    raise JTError("the points of a shape are damaged")
                raw = [(a << 23 | b) & 0xFFFFFFFF
                       for a, b in zip(heads, tails)]
            seed = hash32(raw, seed)
            for word in raw:
                single = hash32((word,), single)
            values = struct.unpack("<%df" % len(raw),
                                   struct.pack("<%dI" % len(raw), *raw))
        else:
            codes = _unsigned(_lag(packet(reader)))
            seed = single = hash32(codes, seed)
            values = _spread(codes, quantizers[part])
        if len(values) != count:
            raise JTError("the points of a shape are damaged")
        axes.append(values)
    if reader.u32() not in (seed, single):
        raise JTError("the check sum of a shape's points is wrong")
    return list(zip(*axes))


def _mesh_9(reader, major):
    """The "Topologically Compressed Rep Data": points and polygons."""
    def packet(source):
        return packet_9(source, 0, major)

    degrees = [packet(reader) for _ in range(8)]
    valences = packet(reader)
    groups = packet(reader)
    flags = _lag(packet(reader))
    masks = [packet(reader) for _ in range(8)]
    # The bits of the eighth group come in pieces: 30 + 30 + 4 in JT 9 and
    # 32 + 32 in JT 10.
    more = [packet(reader) for _ in range(1 if major >= 10 else 2)]
    raw = _words(reader)
    big = struct.unpack("%s%dI" % (reader.order, len(raw) // 4), raw)
    split_points = _lag(packet(reader))
    split_places = packet(reader)
    seed = 0
    for part in degrees + [valences, groups]:
        seed = hash32(_unsigned(part), seed)
    seed = hash16([flag & 0xFFFF for flag in flags], seed)
    for part in masks + more + [big, split_points, split_places]:
        seed = hash32(_unsigned(part), seed)
    if seed != reader.u32():
        raise JTError("the check sum of a shape's mesh is wrong")
    if len(flags) != len(valences):
        raise JTError("the mesh of a shape is damaged")
    corners = _Walk(degrees, valences, split_points, split_places).run()

    bindings = reader.u64()
    reader.raw(4)
    points = []
    if reader.i32() > 0:
        reader.i32()
        if bindings & 7:
            points = _coordinates_9(reader, major, packet)
    polygons = [corner for corner, flag in zip(corners, flags) if not flag]
    return points, polygons


def _mesh_8(reader):
    """The "Vertex Based Shape Compressed Rep Data": strips of triangles."""
    reader.i16()
    bindings = reader.u8(), reader.u8(), reader.u8()
    bits = reader.raw(4)[0]
    starts = _stride(packet_8(reader))
    if bits == 0:
        points = _plain_points(reader, bindings)
        order = range(len(points))
    else:
        quantizers = _quantizers(reader)
        count = _check_count(reader.i32())
        axes = [_spread(_lag(packet_8(reader)), quantizer)
                for quantizer in quantizers]
        if any(len(axis) != count for axis in axes):
            raise JTError("the points of a shape are damaged")
        points = list(zip(*axes))
        _skip_attributes(reader, bindings)
        order = _strip(packet_8(reader))
    if not starts:
        return points, []
    if starts[0] != 0 or starts[-1] != len(order) or sorted(starts) != starts:
        raise JTError("the strips of a shape are damaged")
    if order and not (0 <= min(order) and max(order) < len(points)):
        raise JTError("a triangle refers to a point that is not there")
    polygons = []
    for start, end in zip(starts, starts[1:]):
        for i in range(start, end - 2):
            a, b, c = order[i], order[i + 1], order[i + 2]
            polygons.append((a, b, c) if (i - start) % 2 == 0 else (b, a, c))
    return points, polygons


def _plain_points(reader, bindings):
    size, packed = reader.i32(), reader.i32()
    if size < 0 or size > 1 << 30:
        raise JTError("the points of a shape are damaged")
    if packed < 0:
        data = reader.raw(-packed)
    else:
        try:
            data = zlib.decompressobj().decompress(reader.raw(packed),
                                                   size + 1)
        except zlib.error as error:
            raise JTError("the points of a shape are damaged (%s)"
                          % error) from None
    normals, textures, colors = bindings
    stride = 3 + 2 * bool(textures) + 3 * bool(colors) + 3 * bool(normals)
    if len(data) != size or size % (4 * stride):
        raise JTError("the points of a shape are damaged")
    values = struct.unpack("%s%df" % (reader.order, size // 4), data)
    return [values[i + stride - 3:i + stride]
            for i in range(0, len(values), stride)]


def _skip_attributes(reader, bindings):
    normals, textures, colors = bindings
    if normals:
        reader.u8()
        reader.i32()
        for _ in range(4):
            packet_8(reader)
    if textures:
        reader.raw(18 + 1)
        packet_8(reader)
        packet_8(reader)
    if colors:
        reader.raw(4 if reader.u8() == 1 else 36)
        reader.raw(2)
        for _ in range(4 if reader.u8() == 1 else 1):
            packet_8(reader)


def shape(file, name):
    """(points, triangles) of a shape segment, or None if it has no faces."""
    body = file.segment(name)
    for kind, _base, _number, reader, end in file.elements(body):
        if kind not in (TRI_STRIP_LOD, POLYGON_LOD):
            continue
        inner = Reader(body[:end], file.order, reader.at)
        if file.major == 8:
            # Shape records of JT 8 carry no number of their own.
            inner.at -= 4
            inner.raw(2 + 4 + 4)
            inner.raw(2)
            points, polygons = _mesh_8(inner)
        else:
            _headers_9(inner, file.major)
            points, polygons = _mesh_9(inner, file.major)
        return points, _triangles(points, polygons)
    return None


def _headers_9(reader, major):
    """Versions and bindings in front of the mesh of JT 9 and 10."""
    small = 1 if major >= 10 else 2
    reader.raw(small)
    reader.raw(small)
    reader.u64()
    if major >= 10:
        # The mesh is a record of its own inside the shape's record.
        reader.raw(4 + 16 + 1 + 4)
    reader.raw(small)
    reader.raw(4)
    reader.raw(small)


def _triangles(points, polygons):
    count = len(points)
    triangles = []
    for polygon in polygons:
        if min(polygon) < 0 or max(polygon) >= count:
            raise JTError("a triangle refers to a point that is not there")
        first = polygon[0]
        for i in range(1, len(polygon) - 1):
            b, c = polygon[i], polygon[i + 1]
            if first != b and b != c and c != first:
                triangles.append((first, b, c))
    return triangles
