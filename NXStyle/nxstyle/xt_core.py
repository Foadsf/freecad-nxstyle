# SPDX-License-Identifier: LGPL-2.1-or-later
"""Parasolid XT transmit files: text and neutral binary to plain records (no FreeCAD).

Written from the published "Parasolid XT Format Reference" and checked on files
from Parasolid 5 to 35.  ``decode(data)`` returns every record of the stream or
raises an ``XTError`` that says where reading stopped; it never returns part of
a stream.  Memory use is bounded by the input: every array length is checked
against the bytes that are left before anything is allocated.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import re
import struct

from . import xt_schema

NULL_INT = -32764
NULL_DOUBLE = -3.14158e13
_KEY = re.compile(r"SCH_(\d+)_(\d+)(?:_(\d+))?$")


class XTError(Exception):
    """A Parasolid XT stream could not be read."""


class XTDamagedError(XTError):
    """The stream is truncated or its records do not follow the format."""


class XTLayoutError(XTError):
    """The stream comes from a release whose record layout is not known here."""


@dataclass(frozen=True)
class Field:
    name: str
    kind: str        # one of "u c l n w d t f v i b h p"
    elements: int    # 0 scalar, 1 variable length, n array of n
    transmitted: bool = True


@dataclass
class Node:
    kind: int
    index: int
    values: dict

    def get(self, name, default=None):
        return self.values.get(name, default)

    def __getitem__(self, name):
        return self.values[name]


@dataclass
class XTStream:
    encoding: str                 # "text" or "binary"
    modeller: str                 # ": TRANSMIT FILE created by modeller version ..."
    schema: str                   # SCH_<version>_<schema>[_<base>]
    nodes: dict = field(default_factory=dict)       # index -> Node, in file order
    names: dict = field(default_factory=dict)       # node type -> record name
    header: dict = field(default_factory=dict)      # PART1/PART2 keywords of a text header
    foreign: set = field(default_factory=set)       # types described by the file itself
    layouts: dict = field(default_factory=dict)     # node type -> fields as this file lays them out

    @property
    def guise(self) -> str:
        found = re.search(r"TRANSMIT FILE \((\w+)\)", self.modeller)
        return found.group(1) if found else "transmit"

    @property
    def version(self) -> str:
        """Parasolid release, such as ``33.1``, from the modeller version digits."""
        key = _KEY.match(self.schema)
        return f"{int(key.group(1)) // 100000}.{int(key.group(1)) // 1000 % 100}" if key else ""

    def of_type(self, kind: int) -> list[Node]:
        return [n for n in self.nodes.values() if n.kind == kind]


def parse_header(text: str) -> dict:
    """Keywords of the readable header; ``^`` escapes and wrapped lines are undone."""
    body = text.split("**END_OF_HEADER", 1)[0].replace("\r", "").replace("\n", "")
    start = body.find("**PART1;")
    if start < 0:
        return {}
    out: dict = {}
    for item in re.findall(r"((?:\^.|[^;^])*);", body[start:]):
        item = re.sub(r"^\*\*PART\d$", "", item.strip())
        key, eq, value = item.partition("=")
        if eq and re.fullmatch(r"[A-Z0-9_]{1,80}", key.strip()):
            value = re.sub(r"\^(.)", lambda m: {"n": "\n", "_": " "}.get(m.group(1), m.group(1)), value)
            out.setdefault(key.strip(), value.strip())
    return out


# --------------------------------------------------------------------------- sources
class _Binary:
    """Neutral binary: big-endian, IEEE doubles."""

    encoding = "binary"
    _FMT = {"u": (">B", 1), "n": (">h", 2), "w": (">H", 2), "d": (">i", 4), "t": (">i", 4), "f": (">d", 8)}
    _S = {k: struct.Struct(v[0]) for k, v in _FMT.items()}
    _WIDTH = {"u": 1, "c": 1, "l": 1, "n": 2, "w": 2, "d": 4, "t": 4, "f": 8, "v": 24, "h": 24,
              "i": 16, "b": 48, "p": 2}

    def __init__(self, data: bytes, offset: int = 0) -> None:
        self.data, self.pos, self.end = data, offset, len(data)

    def _take(self, count: int) -> bytes:
        stop = self.pos + count
        if count < 0 or stop > self.end:
            raise XTDamagedError(f"the stream ends at byte {self.end} inside a record")
        out = self.data[self.pos:stop]
        self.pos = stop
        return out

    def short(self) -> int:
        return struct.unpack(">H", self._take(2))[0]

    node_type = short

    def integer(self) -> int:
        return struct.unpack(">i", self._take(4))[0]

    length = integer

    def byte(self) -> int:
        return self._take(1)[0]

    def opcode(self) -> str:
        return chr(self._take(1)[0])

    def string(self, size: int | None = None) -> str:
        return self._take(self.byte() if size is None else size).decode("latin-1")

    def pointer(self) -> int:
        rem = struct.unpack(">h", self._take(2))[0]
        quot = 0
        if rem < 0:
            quot, rem = struct.unpack(">h", self._take(2))[0], -rem
            if quot <= 0:
                raise XTDamagedError(f"bad record number at byte {self.pos - 4}")
        if rem == 0:
            raise XTDamagedError(f"bad record number at byte {self.pos - 2}")
        return quot * 32767 + rem - 1

    positive = pointer

    def logical(self) -> bool:
        value = self._take(1)[0]
        if value > 1:
            raise XTDamagedError(f"a yes/no value is {value} at byte {self.pos - 1}")
        return bool(value)

    def check_room(self, kind: str, count: int) -> None:
        if count < 0 or count * self._WIDTH[kind] > self.end - self.pos:
            raise XTDamagedError(f"a record at byte {self.pos} claims {count} values, more than the file holds")

    def _doubles(self, count: int) -> list:
        return [None if v == NULL_DOUBLE else v for v in struct.unpack(f">{count}d", self._take(8 * count))]

    def value(self, kind: str):
        if kind == "p":
            return self.pointer()
        if kind == "c":
            return chr(self._take(1)[0])
        if kind == "l":
            return self.logical()
        if kind == "f":
            return self._doubles(1)[0]
        if kind in "vh":
            got = self._doubles(3)
            return None if None in got else tuple(got)
        if kind == "i":
            return tuple(self._doubles(2))
        if kind == "b":
            return tuple(self._doubles(6))
        packer = self._S[kind]
        got = packer.unpack(self._take(packer.size))[0]
        return None if kind in "dn" and got == NULL_INT else got

    def array(self, kind: str, count: int):
        self.check_room(kind, count)
        if kind == "c":
            return self._take(count).decode("latin-1")
        if kind == "f":
            return self._doubles(count)
        return [self.value(kind) for _ in range(count)]

    def at_end(self) -> bool:
        return self.pos >= self.end


class _Text:
    """Text: numbers end in one space, characters and logicals do not, ``?`` is null."""

    encoding = "text"
    _NUMBER = re.compile(r"[-+0-9.eEdD]+")

    def __init__(self, text: str, escapes: bool) -> None:
        self.text, self.pos, self.end, self.escapes = text, 0, len(text), escapes

    def _char(self) -> str:
        if self.pos >= self.end:
            raise XTDamagedError("the text ends inside a record")
        self.pos += 1
        return self.text[self.pos - 1]

    def _number(self):
        if self.pos < self.end and self.text[self.pos] == "?":
            self.pos += 1
            return None
        found = self._NUMBER.match(self.text, self.pos)
        if not found:
            shown = self.text[self.pos:self.pos + 12]
            raise XTDamagedError(f"expected a number at character {self.pos}, found {shown!r}")
        self.pos = found.end()
        if self.pos < self.end:
            if self.text[self.pos] != " ":
                raise XTDamagedError(f"a number at character {found.start()} is not ended by a space")
            self.pos += 1
        return found.group()

    def _int(self, null_ok: bool = False):
        token = self._number()
        if token is None:
            if null_ok:
                return None
            raise XTDamagedError(f"a count or record number is unset at character {self.pos}")
        try:
            return int(token)
        except ValueError:
            raise XTDamagedError(f"expected a whole number at character {self.pos}, found {token!r}") from None

    def _float(self):
        token = self._number()
        try:
            return None if token is None else float(token)
        except ValueError:
            raise XTDamagedError(f"expected a number at character {self.pos}, found {token!r}") from None

    def short(self) -> int:
        return self._int()

    node_type = integer = length = byte = positive = pointer = short

    opcode = _char

    def string(self, size: int | None = None) -> str:
        return self.array("c", self._int() if size is None else size)

    def logical(self) -> bool:
        char = self._char()
        if char not in "TF":
            raise XTDamagedError(f"expected T or F at character {self.pos - 1}, found {char!r}")
        return char == "T"

    def check_room(self, kind: str, count: int) -> None:
        # nine spaces may be written as two characters, hence the factor
        if count < 0 or count > (self.end - self.pos) * 5 + 9:
            raise XTDamagedError(f"a record at character {self.pos} claims {count} values, more than the file holds")

    def value(self, kind: str):
        if kind == "p":
            return self._int()
        if kind == "c":
            return self.array("c", 1)
        if kind == "l":
            return self.logical()
        if kind == "f":
            return self._float()
        if kind in "vh":
            first = self._float()
            return None if first is None else (first, self._float(), self._float())
        if kind == "i":
            return (self._float(), self._float())
        if kind == "b":
            return tuple(self._float() for _ in range(6))
        return self._int(null_ok=True)

    def array(self, kind: str, count: int):
        self.check_room(kind, count)
        if kind != "c":
            return [self.value(kind) for _ in range(count)]
        if not self.escapes:
            if self.pos + count > self.end:
                raise XTDamagedError("the text ends inside a string")
            self.pos += count
            return self.text[self.pos - count:self.pos]
        out: list[str] = []
        have = 0
        while have < count:
            char = self._char()
            if char == "\\":
                code = self._char()
                char = {"0": "\0", "n": "\n", "r": "\r", "\\": "\\", "9": " " * 9}.get(code)
                if char is None:
                    raise XTDamagedError(f"unknown escape \\{code} at character {self.pos - 2}")
            out.append(char)
            have += len(char)
        if have != count:
            raise XTDamagedError("a run of spaces is longer than its string")
        return "".join(out)

    def at_end(self) -> bool:
        return not self.text[self.pos:self.pos + 4096].strip()


# --------------------------------------------------------------------------- layout
def _described_field(src) -> Field:
    name = src.string()
    pointer_class = src.short()
    elements = src.positive()
    if pointer_class:
        kind = "p"
    else:
        kind = src.string()
        if len(kind) != 1 or kind not in "ucldnwtfvibhp":
            raise XTDamagedError(f"field {name!r} has the unknown type {kind!r}")
    transmitted = src.logical() if elements == 1 else True
    return Field(name, kind, elements, transmitted)


def _edited_layout(src, base: tuple) -> tuple:
    """The layout of this file's records: ``base`` with the edits the file lists."""
    count = src.byte()
    if count == 255:
        return base
    out: list[Field] = []
    at = 0
    while True:
        code = src.opcode()
        if code == "Z":
            if len(out) != count:
                raise XTDamagedError(f"a record layout announces {count} fields and lists {len(out)}")
            return tuple(out)
        if code in "CD":
            if at >= len(base):
                raise XTDamagedError("a record layout refers to a field that its base does not have")
            if code == "C":
                out.append(base[at])
            at += 1
        elif code in "IA":
            out.append(_described_field(src))
        else:
            raise XTDamagedError(f"unknown layout instruction {code!r}")
        if len(out) > 255:
            raise XTDamagedError("a record layout lists too many fields")


def _prefix(src):
    if src.encoding == "text":
        if src.opcode() != "T":
            raise XTDamagedError("the text header is not followed by the format flag T")
        modeller = src.string()
        schema = src.string()
    else:
        if src._take(4) != b"PS\0\0":
            raise XTDamagedError("not a neutral binary Parasolid stream")
        size = src.short()
        modeller = src.string(size)
        size = src.integer()
        if not 0 < size < 256:
            raise XTDamagedError("the schema name has an impossible length")
        schema = src.string(size)
    if not _KEY.match(schema):
        raise XTDamagedError(f"{schema!r} is not a Parasolid schema name")
    return modeller, schema


# what the pointers of the topology must lead to; used to refuse a wrong layout
_TARGETS = {
    13: {"face": (14,), "next": (13,), "front_face": (14,)}, 14: {"loop": (15,), "next": (14,)},
    15: {"halfedge": (17,), "face": (14,), "next": (15,)}, 16: {"halfedge": (17,), "next": (16,)},
    17: {"loop": (15,), "forward": (17,), "vertex": (18,), "other": (17,), "edge": (16,)},
    18: {"point": (29,)}, 12: {"shell": (13,), "region": (19,)}, 19: {"shell": (13,), "body": (12,)},
}


def _check_references(stream: XTStream) -> None:
    for node in stream.nodes.values():
        for name, kinds in _TARGETS.get(node.kind, {}).items():
            target = stream.nodes.get(node.get(name) or 0)
            if target is not None and target.kind not in kinds:
                raise XTDamagedError(
                    f"record {node.index} ({stream.names[node.kind]}) names record {target.index} as its {name}, "
                    f"which is a {stream.names[target.kind]}")


def _decode(make_source, header: dict, schema_nodes=None, whole=True) -> XTStream:
    """Read with the layout the file describes, or with the known layouts of its release in turn."""
    src = make_source()
    modeller, schema = _prefix(src)
    key = _KEY.match(schema)
    if schema_nodes is not None:
        options = [schema_nodes]
    elif key.group(3) is not None:
        options = [xt_schema.base_layouts()]
    else:
        options = xt_schema.candidates(int(key.group(2)))
        if not options:
            raise XTLayoutError(f"{schema} is from before Parasolid 5 (1993); its record layout is not known here")
    first = None
    for known in options:
        try:
            stream = _read_stream(make_source(), header, known, whole)
            _check_references(stream)
            return stream
        except XTError as err:
            first = first or err
    if len(options) > 1:
        raise XTLayoutError(f"{schema}: the records follow none of the layouts known for this release ({first})")
    raise first


def _read_stream(src, header: dict, known: dict, whole: bool) -> XTStream:
    modeller, schema = _prefix(src)
    stream = XTStream(src.encoding, modeller, schema, header=header)
    key = _KEY.match(schema)
    embedded = key.group(3) is not None
    if embedded:
        if int(key.group(3)) != xt_schema.BASE_SCHEMA:
            raise XTLayoutError(f"{schema} is based on schema {key.group(3)}, only 13006 is known here")
        src.short()  # highest node type, not needed
    user_words = src.integer()
    if not 0 <= user_words <= 16:
        raise XTDamagedError(f"the user field size is {user_words}, allowed is 0 to 16")
    layouts: dict[int, tuple] = {}
    plans: dict[int, tuple] = {}
    nodes = stream.nodes
    while True:
        try:
            kind = src.node_type()
            if kind == 1:
                if src.pointer() != 0:
                    raise XTDamagedError("the end mark is damaged")
                break
            if kind not in layouts:
                if kind in known:
                    name, fields = known[kind]
                    if embedded:
                        fields = _edited_layout(src, fields)
                elif embedded:
                    count = src.byte()
                    name = src.string()
                    src.string()  # description
                    if not name.isidentifier():
                        raise XTDamagedError(f"record type {kind} has the impossible name {name[:24]!r}")
                    fields = tuple(_described_field(src) for _ in range(count))
                    stream.foreign.add(kind)
                else:
                    raise XTLayoutError(
                        f"record type {kind} is not described for schema {schema}, and files of this age do not describe it")
                variable = any(f.elements == 1 for f in fields)
                layouts[kind] = stream.layouts[kind] = fields
                plans[kind] = (variable, tuple(f for f in fields if f.transmitted or f.elements == 1))
                stream.names[kind] = name
            variable, fields = plans[kind]
            length = src.length() if variable else 0
            index = src.pointer()
            if index <= 0 or index in nodes:
                raise XTDamagedError(f"record number {index} is not valid or used twice")
            values = {}
            for item in fields:
                if item.elements == 0:
                    values[item.name] = src.value(item.kind)
                else:
                    values[item.name] = src.array(item.kind, length if item.elements == 1 else item.elements)
            if user_words:  # files carry it on every record, not only on the ones the reference names
                src.array("d", user_words)
            nodes[index] = Node(kind, index, values)
        except XTDamagedError as err:
            if stream.names:
                raise XTDamagedError(f"{err} (after {len(nodes)} good records)") from None
            raise
    if whole and not src.at_end():
        raise XTDamagedError("there is data after the end mark")
    if not nodes:
        raise XTDamagedError("the stream holds no records")
    return stream


def is_text(data: bytes) -> bool:
    head = data[:8192].lstrip()
    return b"**END_OF_HEADER" in data[:65536] and head.startswith(b"**") or bool(re.match(rb"T\d+ : TRANSMIT", head))


def is_binary(data: bytes) -> bool:
    return data[:4] == b"PS\0\0" or (b"**END_OF_HEADER" in data[:65536] and _binary_start(data) > 0)


def _binary_start(data: bytes) -> int:
    """Offset of the binary part of a file whose readable header comes first, or -1."""
    end = data.find(b"**END_OF_HEADER", 0, 65536)
    if end < 0:
        return -1
    at = data.find(b"PS\0\0", end, end + 512)
    return at


def decode(data: bytes, schema_nodes=None, whole: bool = True) -> XTStream:
    """All records of an XT part or partition, text or neutral binary.

    ``whole=False`` is for a stream inside another file, with other data after its end mark.
    """
    header: dict = {}
    if b"**END_OF_HEADER" in data[:65536]:
        header = parse_header(data[:65536].decode("latin-1"))
    if data[:4] == b"PS\0\0" or _binary_start(data) > 0:
        offset = 0 if data[:4] == b"PS\0\0" else _binary_start(data)
        return _decode(lambda: _Binary(data, offset), header, schema_nodes, whole)
    if not is_text(data):
        if data[:1] == b"B" and b"TRANSMIT FILE" in data[:200]:
            raise XTLayoutError("this is a bare binary Parasolid file, a machine-dependent form that is not read")
        raise XTDamagedError("this is not a Parasolid transmit file")
    text = data.decode("latin-1")
    end = text.find("**END_OF_HEADER")
    if end >= 0:
        end = text.find("\n", end) + 1
        if end == 0:
            raise XTDamagedError("the file ends after its header")
    lines = text[max(end, 0):].replace("\r\n", "\n").replace("\r", "\n").split("\n")
    joined = "".join(line.rstrip(" ") for line in lines)
    # \0 \n \r \\ are written from V12.1 on; before that a backslash is a backslash
    escapes = _release(joined) >= 1201000
    try:
        return _decode(lambda: _Text(joined, escapes), header, schema_nodes)
    except XTError as first:
        # some writers keep the separating space at the end of a line
        kept = "".join(lines)
        if kept == joined:
            raise
        try:
            return _decode(lambda: _Text(kept, escapes), header, schema_nodes)
        except XTError:
            raise first from None


def _release(text: str) -> int:
    found = re.search(r"SCH_(\d+)_", text[:400])
    return int(found.group(1)) if found else 0
