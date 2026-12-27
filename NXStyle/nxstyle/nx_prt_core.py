# SPDX-License-Identifier: LGPL-2.1-or-later
"""Clean-room Siemens NX (.prt) and Parasolid (X_B / X_T) core decoder (no FreeCAD).

Probes Siemens PLM Structured Storage (SPLMSSTR v6) containers, extracts bounded
zlib-compressed Parasolid streams, decodes neutral-binary X_B and ASCII X_T transmit
streams against a user-supplied Parasolid text schema (.sch_txt), and validates the
resulting B-rep entity graph before handing it to ``nx_prt_occt.py``.

Design invariants:
- No proprietary Siemens/Parasolid schema files are bundled in this repository.
  Schema resolution checks explicit path, $NXPRT_SCHEMA, nxstyle.json's
  ``nx_prt_schema_dir``, beside the input file, and ``<profile>/schemas/``.
- Decompression is strictly bounded (default 100 MiB per stream) to reject bombs.
- Topology comes strictly from decoded pointer chains; unsupported entity types
  raise ``UnsupportedEntityError`` instead of silently fabricating geometry.
- Lengths remain in Parasolid's native metres; scaling to FreeCAD millimetres
  happens once in ``nx_prt_occt.py``.
"""

from __future__ import annotations

from dataclasses import dataclass, field as dataclass_field
import hashlib
import io
import json
import os
from pathlib import Path
import re
import struct
import tempfile
from typing import BinaryIO, Iterator, TextIO
import zlib

# ---------------------------------------------------------------------------
# SPLMSSTR v6 container probe & bounded payload extraction
# ---------------------------------------------------------------------------
SPLMSSTR_MAGIC = b"SPLMSSTR"
SPLMSSTR_ROOT_GUID = b"\x1e\xc9\xb3\xfa\x60\xd1\x11\x8a\xd9\x08\x00\x36\x2f\xb3\x02"
DEFAULT_MAX_DECOMPRESSED_BYTES = 100 * 1024 * 1024


class NxPrtError(Exception):
    """Base error for Siemens NX .prt / Parasolid inspection and decoding."""


class InvalidContainerError(NxPrtError):
    """The input file is not a supported SPLMSSTR container or Parasolid stream."""


class DecompressionLimitError(NxPrtError):
    """A compressed stream exceeded the configured safety ceiling."""


class SchemaNotFoundError(NxPrtError):
    """No Parasolid text schema matching the stream was found."""

    def __init__(self, schema_text: str, embedded_base: int, searched: list[str]) -> None:
        self.schema_text = schema_text
        self.embedded_base = embedded_base
        self.searched = searched
        lines = [
            f"Parasolid schema {schema_text!r} (base {embedded_base}) not found.",
            "Searched:",
            *(f"  - {p}" for p in searched),
            "Set $NXPRT_SCHEMA or configure 'nx_prt_schema_dir' in NX-Style settings.",
        ]
        super().__init__("\n".join(lines))


@dataclass
class PayloadSummary:
    index: int
    offset: int
    payload_class: str  # "parasolid_header", "partition", "deltas", "transmit", "xt_text"
    compressed_length: int
    decompressed_length: int
    sha256: str
    header_signature: str
    schema_text: str = ""
    modeller_text: str = ""

    def as_dict(self) -> dict:
        return {
            "index": self.index,
            "offset": self.offset,
            "payload_class": self.payload_class,
            "compressed_length": self.compressed_length,
            "decompressed_length": self.decompressed_length,
            "sha256": self.sha256,
            "header_signature": self.header_signature,
            "schema_text": self.schema_text,
            "modeller_text": self.modeller_text,
        }


@dataclass
class ProbeResult:
    file_path: str
    file_size: int
    sha256: str
    magic_hex: str
    magic_ascii: str
    evidence_level: str  # not_nx | splmsstr_candidate | nx_container_probable | geometry_payload_verified
    is_nx_part: bool
    container_format: str  # SPLMSSTR | PARASOLID_XB | PARASOLID_XT | UNKNOWN
    payload_count: int
    convertible_payload_count: int
    payload_summary: list[PayloadSummary] = dataclass_field(default_factory=list)
    header_metadata: dict[str, str] = dataclass_field(default_factory=dict)
    recommendation: str = ""

    def as_dict(self) -> dict:
        return {
            "file_path": self.file_path,
            "file_size": self.file_size,
            "sha256": self.sha256,
            "magic_hex": self.magic_hex,
            "magic_ascii": self.magic_ascii,
            "evidence_level": self.evidence_level,
            "is_nx_part": self.is_nx_part,
            "container_format": self.container_format,
            "payload_count": self.payload_count,
            "convertible_payload_count": self.convertible_payload_count,
            "payload_summary": [p.as_dict() for p in self.payload_summary],
            "header_metadata": dict(self.header_metadata),
            "recommendation": self.recommendation,
        }


def parse_parasolid_header(raw: bytes | str) -> dict[str, str]:
    """Parse key=value pairs from a **PARASOLID ... **END_OF_HEADER block."""
    text = raw.decode("ascii", errors="replace") if isinstance(raw, (bytes, bytearray)) else raw
    end = text.find("**END_OF_HEADER")
    body = text[:end] if end != -1 else text
    meta: dict[str, str] = {}
    for match in re.finditer(r"([A-Z][A-Z0-9_]*)=([^;\r\n]+)", body):
        key = match.group(1).strip()
        val = match.group(2).strip().rstrip(";")
        if key not in meta:
            meta[key] = val
    return meta


def _decompress_bounded(data: bytes, start: int, max_bytes: int) -> tuple[bytes, int]:
    """Decompress one zlib stream starting at ``start`` with an upper size bound.

    Returns ``(decompressed_bytes, compressed_length)``.
    """
    decomp = zlib.decompressobj()
    out = bytearray()
    pos = start
    total = len(data)
    feed = 65536
    while pos < total and not decomp.eof:
        chunk = data[pos : pos + feed]
        if not chunk:
            break
        remaining = max_bytes - len(out) + 1
        piece = decomp.decompress(chunk, remaining)
        out.extend(piece)
        if len(out) > max_bytes:
            raise DecompressionLimitError(
                f"zlib stream at offset {start} exceeded {max_bytes} byte limit"
            )
        pos += len(chunk)
    if not decomp.eof:
        tail = decomp.flush(max_bytes - len(out) + 1)
        out.extend(tail)
        if len(out) > max_bytes:
            raise DecompressionLimitError(
                f"zlib stream at offset {start} exceeded {max_bytes} byte limit"
            )
    consumed = (pos - start) - len(decomp.unused_data)
    return bytes(out), max(consumed, 2)


def _classify_stream_prefix(head: bytes) -> tuple[str | None, str]:
    if head.startswith(b"PS\x00\x00"):
        sig = head[:120].decode("ascii", errors="ignore")
        if "TRANSMIT FILE (partition)" in sig:
            return "partition", "PS... TRANSMIT FILE (partition)"
        if "TRANSMIT FILE (deltas)" in sig:
            return "deltas", "PS... TRANSMIT FILE (deltas)"
        if "TRANSMIT FILE" in sig:
            return "transmit", "PS... TRANSMIT FILE"
        return "transmit", "PS\\x00\\x00 binary transmit"
    if head.startswith(b"**PARASOLID"):
        if b"**PART" in head[:2048] and b"**END_OF_HEADER" in head[:2048]:
            return "xt_text", "**PARASOLID X_T"
        return "parasolid_header", "**PARASOLID"
    return None, ""


def scan_payloads(
    data: bytes, max_decompressed_bytes: int = DEFAULT_MAX_DECOMPRESSED_BYTES
) -> list[dict]:
    """Scan container bytes for uncompressed Parasolid headers and zlib-compressed streams."""
    payloads: list[dict] = []

    # Uncompressed **PARASOLID header blocks
    for match in re.finditer(re.escape(b"**PARASOLID"), data):
        offset = match.start()
        header_end = data.find(b"**END_OF_HEADER", offset)
        if header_end != -1 and (header_end - offset) < 4096:
            line_end = data.find(b"\n", header_end)
            length = (line_end + 1 - offset) if line_end != -1 else (header_end + 16 - offset)
            raw = data[offset : offset + length]
            payloads.append({
                "offset": offset,
                "class": "parasolid_header",
                "compressed_length": len(raw),
                "bytes": raw,
                "header_signature": "**PARASOLID",
            })

    # Compressed zlib streams (0x78 0x01 / 0x78 0x9C / 0x78 0xDA)
    i = 0
    n = len(data)
    while i < n - 2:
        if data[i] == 0x78 and data[i + 1] in (0x01, 0x9C, 0xDA):
            try:
                probe = zlib.decompressobj()
                sample = probe.decompress(data[i : min(n, i + 65536)], 4096)
            except zlib.error:
                i += 1
                continue
            p_class, sig = _classify_stream_prefix(sample)
            if p_class:
                try:
                    raw, comp_len = _decompress_bounded(data, i, max_decompressed_bytes)
                except zlib.error:
                    i += 1
                    continue
                payloads.append({
                    "offset": i,
                    "class": p_class,
                    "compressed_length": comp_len,
                    "bytes": raw,
                    "header_signature": sig,
                })
                i += max(comp_len, 2)
                continue
        i += 1

    payloads.sort(key=lambda item: item["offset"])
    return payloads


def _peek_xb_info(raw: bytes) -> tuple[str, str]:
    try:
        prefix = decode_xb_prefix(io.BytesIO(raw))
        return prefix.schema_text, prefix.modeller_text
    except Exception:
        return "", ""


def probe_file(
    file_path: Path | str,
    max_decompressed_bytes: int = DEFAULT_MAX_DECOMPRESSED_BYTES,
) -> ProbeResult:
    """Probe a Siemens NX .prt container or standalone Parasolid .x_b / .x_t file."""
    path = Path(file_path).resolve()
    data = path.read_bytes()
    file_size = len(data)
    sha = hashlib.sha256(data).hexdigest()
    magic = data[:8]
    magic_hex = magic.hex()
    magic_ascii = "".join(chr(b) if 32 <= b <= 126 else "." for b in magic)

    # Standalone neutral-binary Parasolid X_B
    if data.startswith(b"PS\x00\x00"):
        schema_text, modeller_text = _peek_xb_info(data)
        summary = PayloadSummary(
            index=1, offset=0, payload_class="transmit",
            compressed_length=file_size, decompressed_length=file_size,
            sha256=sha, header_signature="PS\\x00\\x00 X_B",
            schema_text=schema_text, modeller_text=modeller_text,
        )
        return ProbeResult(
            file_path=str(path), file_size=file_size, sha256=sha,
            magic_hex=magic_hex, magic_ascii=magic_ascii,
            evidence_level="geometry_payload_verified", is_nx_part=False,
            container_format="PARASOLID_XB", payload_count=1,
            convertible_payload_count=1, payload_summary=[summary],
            header_metadata={"SCH": schema_text, "MOD": modeller_text} if schema_text else {},
            recommendation="Standalone Parasolid X_B stream ready for schema-driven B-rep import.",
        )

    # Standalone ASCII Parasolid X_T
    if data.lstrip().startswith(b"**PARASOLID") and b"**END_OF_HEADER" in data[:8192]:
        meta = parse_parasolid_header(data[:8192])
        summary = PayloadSummary(
            index=1, offset=0, payload_class="xt_text",
            compressed_length=file_size, decompressed_length=file_size,
            sha256=sha, header_signature="**PARASOLID X_T",
            schema_text=meta.get("SCH", ""), modeller_text=meta.get("APPL", ""),
        )
        return ProbeResult(
            file_path=str(path), file_size=file_size, sha256=sha,
            magic_hex=magic_hex, magic_ascii=magic_ascii,
            evidence_level="geometry_payload_verified", is_nx_part=False,
            container_format="PARASOLID_XT", payload_count=1,
            convertible_payload_count=1, payload_summary=[summary],
            header_metadata=meta,
            recommendation="Standalone Parasolid X_T stream ready for B-rep import.",
        )

    if file_size < 64 or magic != SPLMSSTR_MAGIC:
        return ProbeResult(
            file_path=str(path), file_size=file_size, sha256=sha,
            magic_hex=magic_hex, magic_ascii=magic_ascii,
            evidence_level="not_nx", is_nx_part=False,
            container_format="UNKNOWN", payload_count=0,
            convertible_payload_count=0,
            recommendation="Not a Siemens NX SPLMSSTR container or Parasolid transmit file.",
        )

    v_byte = data[8]
    has_header = data[25:31] == b"HEADER"
    has_root_a = data[39:46] == b"/Root/a"
    has_guid = SPLMSSTR_ROOT_GUID in data[46:64]
    distinct_roots = set(re.findall(b"/Root/[A-Za-z0-9_]+/", data[:4096]))

    if not (v_byte == 6 and has_header and has_root_a and has_guid and len(distinct_roots) >= 2):
        return ProbeResult(
            file_path=str(path), file_size=file_size, sha256=sha,
            magic_hex=magic_hex, magic_ascii=magic_ascii,
            evidence_level="splmsstr_candidate", is_nx_part=False,
            container_format="SPLMSSTR", payload_count=0,
            convertible_payload_count=0,
            recommendation="Starts with SPLMSSTR magic but fails SPLMSSTR v6 structural invariants.",
        )

    raw_payloads = scan_payloads(data, max_decompressed_bytes)
    summaries: list[PayloadSummary] = []
    meta: dict[str, str] = {}
    for idx, item in enumerate(raw_payloads, start=1):
        raw = item["bytes"]
        p_class = item["class"]
        schema_text, modeller_text = "", ""
        if p_class in ("partition", "transmit", "deltas"):
            schema_text, modeller_text = _peek_xb_info(raw)
        elif p_class in ("parasolid_header", "xt_text"):
            parsed = parse_parasolid_header(raw)
            for k, v in parsed.items():
                meta.setdefault(k, v)
            schema_text = parsed.get("SCH", "")
            modeller_text = parsed.get("APPL", "")
        summaries.append(PayloadSummary(
            index=idx, offset=item["offset"], payload_class=p_class,
            compressed_length=item["compressed_length"],
            decompressed_length=len(raw),
            sha256=hashlib.sha256(raw).hexdigest(),
            header_signature=item["header_signature"],
            schema_text=schema_text, modeller_text=modeller_text,
        ))
        if schema_text:
            meta.setdefault("SCH", schema_text)
        if modeller_text:
            meta.setdefault("MOD", modeller_text)

    convertible = [s for s in summaries if s.payload_class in ("partition", "transmit", "xt_text")]
    if convertible:
        level = "geometry_payload_verified"
        rec = (
            f"Verified Siemens NX SPLMSSTR v6 container with {len(summaries)} payload(s) "
            f"({len(convertible)} convertible Parasolid model stream(s))."
        )
    else:
        level = "nx_container_probable"
        rec = (
            "Verified Siemens NX container structure, but no complete Parasolid solid "
            "partition/transmit stream was found."
        )
    return ProbeResult(
        file_path=str(path), file_size=file_size, sha256=sha,
        magic_hex=magic_hex, magic_ascii=magic_ascii,
        evidence_level=level, is_nx_part=True, container_format="SPLMSSTR",
        payload_count=len(summaries), convertible_payload_count=len(convertible),
        payload_summary=summaries, header_metadata=meta, recommendation=rec,
    )


def extract_payloads(
    input_path: Path | str,
    extract_dir: Path | str,
    max_decompressed_bytes: int = DEFAULT_MAX_DECOMPRESSED_BYTES,
) -> dict:
    """Extract verified Parasolid payloads from an NX .prt into ``extract_dir``."""
    resolved = Path(input_path).resolve()
    target = Path(extract_dir).resolve()
    target.mkdir(parents=True, exist_ok=True)
    data = resolved.read_bytes()
    source_sha = hashlib.sha256(data).hexdigest()
    raw_payloads = scan_payloads(data, max_decompressed_bytes)

    entries: list[dict] = []
    for idx, item in enumerate(raw_payloads, start=1):
        p_class = item["class"]
        ext = ".header" if p_class == "parasolid_header" else (".x_t" if p_class == "xt_text" else ".x_b")
        filename = f"payload_{idx:02d}_{item['offset']}_{p_class}{ext}"
        dest = target / filename
        tmp = dest.with_suffix(".tmp")
        tmp.write_bytes(item["bytes"])
        tmp.replace(dest)
        entries.append({
            "index": idx,
            "offset": item["offset"],
            "payload_class": p_class,
            "compressed_length": item["compressed_length"],
            "decompressed_length": len(item["bytes"]),
            "sha256": hashlib.sha256(item["bytes"]).hexdigest(),
            "header_signature": item["header_signature"],
            "filename": filename,
        })

    manifest = {
        "source_file": resolved.name,
        "source_sha256": source_sha,
        "extract_dir": ".",
        "payload_count": len(entries),
        "payloads": entries,
    }
    manifest_file = target / "manifest.json"
    with tempfile.NamedTemporaryFile("w", dir=str(target), delete=False, encoding="utf-8") as tf:
        tf.write(json.dumps(manifest, indent=2))
        tmp_manifest = Path(tf.name)
    tmp_manifest.replace(manifest_file)
    return manifest


# ---------------------------------------------------------------------------
# Neutral-binary X_B prefix & physical value decoder
# ---------------------------------------------------------------------------
class XBPrefixError(NxPrtError):
    def __init__(self, message: str, offset: int) -> None:
        self.offset = offset
        super().__init__(f"[offset {offset}] {message}")


class MagicError(XBPrefixError):
    pass


class SchemaFormatError(XBPrefixError):
    pass


class TruncatedValueError(XBPrefixError):
    pass


class InvalidLogicalError(XBPrefixError):
    pass


class InvalidPointerError(XBPrefixError):
    pass


class UnsupportedFieldTypeError(XBPrefixError):
    pass


@dataclass(frozen=True)
class XBPrefix:
    magic: bytes
    modeller_text: str
    schema_text: str
    embedded_schema_base: int
    max_node_types: int
    user_field_size: int
    node_stream_offset: int
    first_node_type: int


def _read_exact_bytes(stream: BinaryIO, count: int, offset: int, label: str = "bytes") -> bytes:
    data = stream.read(count)
    if len(data) != count:
        raise TruncatedValueError(
            f"Truncated {label}: expected {count} bytes, got {len(data)}",
            offset + len(data),
        )
    return data


def _read_be_u16(stream: BinaryIO, offset: int) -> int:
    return int.from_bytes(_read_exact_bytes(stream, 2, offset, "u16"), "big", signed=False)


def _read_be_u32(stream: BinaryIO, offset: int) -> int:
    return int.from_bytes(_read_exact_bytes(stream, 4, offset, "u32"), "big", signed=False)


def decode_xb_prefix(stream: BinaryIO) -> XBPrefix:
    """Decode the neutral-binary Parasolid X_B stream header."""
    offset = 0
    magic = _read_exact_bytes(stream, 4, offset, "magic")
    if magic != b"PS\x00\x00":
        raise MagicError(f"Expected b'PS\\x00\\x00', got {magic!r}", offset)
    offset += 4

    modeller_len = _read_be_u16(stream, offset)
    if modeller_len == 0 or modeller_len > 1024:
        raise XBPrefixError(f"Invalid modeller text length {modeller_len}", offset)
    offset += 2

    modeller_bytes = _read_exact_bytes(stream, modeller_len, offset, "modeller text")
    try:
        modeller_text = modeller_bytes.decode("ascii")
    except UnicodeDecodeError as exc:
        raise XBPrefixError(f"Non-ASCII modeller text: {exc}", offset) from exc
    offset += modeller_len

    schema_len = _read_be_u32(stream, offset)
    if schema_len == 0 or schema_len > 1024:
        raise XBPrefixError(f"Invalid schema length {schema_len}", offset)
    offset += 4

    schema_offset = offset
    schema_bytes = _read_exact_bytes(stream, schema_len, offset, "schema text")
    try:
        schema_text = schema_bytes.decode("ascii")
    except UnicodeDecodeError as exc:
        raise XBPrefixError(f"Non-ASCII schema text: {exc}", offset) from exc
    offset += schema_len

    max_node_types = _read_be_u16(stream, offset)
    if max_node_types == 0:
        raise XBPrefixError("max_node_types cannot be zero", offset)
    offset += 2

    user_field_size = _read_be_u32(stream, offset)
    if user_field_size > 16:
        raise XBPrefixError(f"user_field_size {user_field_size} out of range 0..16", offset)
    offset += 4

    node_stream_offset = offset
    first_node_type = _read_be_u16(stream, offset)
    if first_node_type == 0:
        raise XBPrefixError("first_node_type cannot be zero", offset)

    parts = schema_text.split("_")
    if len(parts) != 4 or parts[0] != "SCH":
        raise SchemaFormatError(
            f"Invalid schema format {schema_text!r}, expected SCH_XXX_YYY_ZZZ",
            schema_offset,
        )
    try:
        embedded_base = int(parts[3])
    except ValueError as exc:
        raise SchemaFormatError(
            f"Embedded schema base {parts[3]!r} is not an integer", schema_offset
        ) from exc

    return XBPrefix(
        magic=magic, modeller_text=modeller_text, schema_text=schema_text,
        embedded_schema_base=embedded_base, max_node_types=max_node_types,
        user_field_size=user_field_size, node_stream_offset=node_stream_offset,
        first_node_type=first_node_type,
    )


_FIXED_VALUE_FORMATS = {
    "u": ">B",
    "n": ">h",
    "w": ">H",
    "d": ">i",
    "f": ">d",
    "i": ">2d",
    "v": ">3d",
    "b": ">6d",
    "h": ">3d",
}
_FIXED_VALUE_STRUCTS = {k: (struct.Struct(fmt), struct.calcsize(fmt)) for k, fmt in _FIXED_VALUE_FORMATS.items()}
_ALL_KNOWN_FIELD_TYPES = frozenset({*_FIXED_VALUE_FORMATS, "c", "l", "p"})


def decode_physical_value(
    stream: BinaryIO, field_type: str, offset: int
) -> tuple[object, int]:
    """Decode one Parasolid neutral-binary physical value."""
    if field_type not in _ALL_KNOWN_FIELD_TYPES:
        raise UnsupportedFieldTypeError(f"Unsupported field type {field_type!r}", offset)
    if field_type == "c":
        return _read_exact_bytes(stream, 1, offset, "char"), 1
    if field_type == "l":
        val = _read_exact_bytes(stream, 1, offset, "logical")[0]
        if val not in (0, 1):
            raise InvalidLogicalError(f"Logical byte must be 0 or 1, got {val}", offset)
        return bool(val), 1
    if field_type == "p":
        rem = int.from_bytes(_read_exact_bytes(stream, 2, offset, "pointer"), "big", signed=True)
        if rem in (0, -32768):
            raise InvalidPointerError(f"Invalid pointer remainder {rem}", offset)
        if rem > 0:
            return rem - 1, 2
        quot = int.from_bytes(
            _read_exact_bytes(stream, 2, offset + 2, "pointer quotient"), "big", signed=True
        )
        if quot <= 0:
            raise InvalidPointerError(f"Pointer quotient must be positive, got {quot}", offset + 2)
        return quot * 32767 - rem - 1, 4

    packer, width = _FIXED_VALUE_STRUCTS[field_type]
    vals = packer.unpack(_read_exact_bytes(stream, width, offset, field_type))
    return (vals[0] if len(vals) == 1 else vals), width


# ---------------------------------------------------------------------------
# Text schema parser (.sch_txt) & embedded-schema edit stream decoder
# ---------------------------------------------------------------------------
VALID_FIELD_TYPES = frozenset("bcdfhilnpqtuvw")


class SchemaParseError(NxPrtError):
    def __init__(self, message: str, line_number: int) -> None:
        self.line_number = line_number
        super().__init__(f"[line {line_number}] {message}")


class EditStreamError(XBPrefixError):
    pass


@dataclass(frozen=True)
class FieldDescriptor:
    name: str
    ptr_class: int
    n_elts: int
    field_type: str | None
    xmt_code: int
    source_line: int | None = dataclass_field(default=None, compare=False)

    @property
    def wire_type(self) -> str:
        if self.ptr_class:
            return "p"
        if self.field_type is None:
            raise ValueError(f"Field {self.name!r} has no physical type")
        return self.field_type


@dataclass(frozen=True)
class NodeDefinition:
    node_type: int
    name: str
    description: str
    xmt_code: int
    declared_field_count: int
    is_variable: bool
    fields: tuple[FieldDescriptor, ...]
    source_line: int

    @property
    def field_count(self) -> int:
        return len(self.fields)

    @property
    def effective_fields(self) -> tuple[FieldDescriptor, ...]:
        return tuple(f for f in self.fields if f.xmt_code == 1 or f.n_elts == 1)


@dataclass(frozen=True)
class TextSchema:
    max_node_types: int
    declared_node_count: int
    declared_field_count: int
    storage_size: int
    nodes: tuple[NodeDefinition, ...]
    line_count: int
    summary_line: int
    _by_type: dict[int, NodeDefinition] = dataclass_field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "_by_type", {item.node_type: item for item in self.nodes})

    def node(self, node_type: int) -> NodeDefinition:
        try:
            return self._by_type[node_type]
        except KeyError:
            raise KeyError(node_type) from None


@dataclass(frozen=True)
class EditStreamResult:
    is_unchanged: bool
    base_field_count: int
    current_field_count: int
    effective_fields: tuple[FieldDescriptor, ...]
    descriptors: tuple[FieldDescriptor, ...]
    first_byte_after_z: int


def _read_edit_byte(stream: BinaryIO, offset: int, label: str = "byte") -> int:
    data = stream.read(1)
    if len(data) != 1:
        raise EditStreamError(f"Truncated {label}", offset)
    return data[0]


def _read_short_string(stream: BinaryIO, offset: int, label: str) -> tuple[str, int]:
    length = _read_edit_byte(stream, offset, f"{label} length")
    raw = stream.read(length)
    if len(raw) != length:
        raise EditStreamError(f"Truncated {label}", offset + 1 + len(raw))
    try:
        return raw.decode("ascii"), length + 1
    except UnicodeDecodeError as exc:
        raise EditStreamError(f"{label} is not ASCII", offset + 1 + exc.start) from exc


def _read_positive_int(stream: BinaryIO, offset: int) -> tuple[int, int]:
    data = stream.read(2)
    if len(data) != 2:
        raise EditStreamError("Truncated positive integer", offset + len(data))
    rem = int.from_bytes(data, "big", signed=True)
    if rem == 0:
        raise EditStreamError("Positive-integer remainder cannot be zero", offset)
    if rem > 0:
        return rem - 1, 2
    qdata = stream.read(2)
    if len(qdata) != 2:
        raise EditStreamError("Truncated positive-integer quotient", offset + 2 + len(qdata))
    quot = int.from_bytes(qdata, "big", signed=True)
    if quot <= 0:
        raise EditStreamError(f"Positive-integer quotient must be > 0, got {quot}", offset + 2)
    return quot * 32767 + (-rem) - 1, 4


def _read_field_descriptor(stream: BinaryIO, start_offset: int) -> tuple[FieldDescriptor, int]:
    offset = start_offset
    name, consumed = _read_short_string(stream, offset, "field name")
    if not name:
        raise EditStreamError("Field name cannot be empty", offset)
    offset += consumed

    pc_data = stream.read(2)
    if len(pc_data) != 2:
        raise EditStreamError("Truncated pointer class", offset + len(pc_data))
    ptr_class = int.from_bytes(pc_data, "big", signed=False)
    offset += 2

    n_elts, consumed = _read_positive_int(stream, offset)
    offset += consumed

    field_type: str | None = None
    if ptr_class == 0:
        field_type, consumed = _read_short_string(stream, offset, "field type")
        if not field_type:
            raise EditStreamError("Field type cannot be empty", offset)
        offset += consumed

    if n_elts == 1:
        xmt_code = _read_edit_byte(stream, offset, "transmit code")
        if xmt_code not in (0, 1):
            raise EditStreamError(f"Transmit code must be 0 or 1, got {xmt_code}", offset)
        offset += 1
    else:
        xmt_code = 1

    return FieldDescriptor(name, ptr_class, n_elts, field_type, xmt_code), offset - start_offset


def decode_edit_stream(
    stream: BinaryIO, start_offset: int, base_fields: tuple[FieldDescriptor, ...]
) -> EditStreamResult:
    """Apply one first-occurrence embedded-schema edit at ``start_offset``."""
    offset = start_offset
    current_count = _read_edit_byte(stream, offset, "current field count")
    offset += 1
    if current_count == 0xFF:
        return EditStreamResult(True, len(base_fields), len(base_fields), base_fields, (), offset)

    base_index = 0
    fields: list[FieldDescriptor] = []
    descriptors: list[FieldDescriptor] = []
    while True:
        op_off = offset
        opcode = _read_edit_byte(stream, offset, "edit opcode")
        offset += 1
        if opcode == ord("Z"):
            if len(fields) != current_count:
                raise EditStreamError(
                    f"Header declares {current_count} fields, edit produced {len(fields)}",
                    start_offset,
                )
            return EditStreamResult(
                False, len(base_fields), current_count, tuple(fields), tuple(descriptors), offset
            )
        if opcode == ord("C"):
            if base_index >= len(base_fields):
                raise EditStreamError("Copy after end of base fields", op_off)
            fields.append(base_fields[base_index])
            base_index += 1
        elif opcode == ord("D"):
            if base_index >= len(base_fields):
                raise EditStreamError("Delete after end of base fields", op_off)
            base_index += 1
        elif opcode in (ord("I"), ord("A")):
            if opcode == ord("A") and base_index != len(base_fields):
                raise EditStreamError("Append before all base fields consumed", op_off)
            desc, consumed = _read_field_descriptor(stream, offset)
            offset += consumed
            fields.append(desc)
            descriptors.append(desc)
        else:
            raise EditStreamError(f"Unknown edit opcode 0x{opcode:02x}", op_off)


_SUMMARY_RE = re.compile(r"^(\d+)\s+(\d+)\s+(\d+)\s+(\d+)\s*$")
_NODE_RE = re.compile(r"^(\d+)\s+([^;]+);\s*([^;]*);\s+(-?\d+)\s+(-?\d+)\s+(-?\d+)\s*$")
_FIELD_RE = re.compile(r"^([^;]+);\s*([a-z]);\s+(-?\d+)\s+(-?\d+)\s+(-?\d+)\s*$")


def parse_text_schema(stream: TextIO) -> TextSchema:
    """Parse a user-supplied Parasolid text schema (.sch_txt)."""
    lines = stream.read().splitlines()
    summary: tuple[int, int, int, int] | None = None
    summary_line = 0
    nodes: list[NodeDefinition] = []
    seen_types: set[int] = set()
    cur_header = None
    cur_fields: list[FieldDescriptor] = []

    def finish_node(line_no: int) -> None:
        nonlocal cur_header, cur_fields
        if cur_header is None:
            return
        nt, name, desc, xmt, decl_cnt, var_flag, src_line = cur_header
        if len(cur_fields) != decl_cnt:
            raise SchemaParseError(f"Node {nt} declares {decl_cnt} fields, got {len(cur_fields)}", line_no)
        nodes.append(NodeDefinition(nt, name, desc, xmt, decl_cnt, bool(var_flag), tuple(cur_fields), src_line))
        cur_header = None
        cur_fields = []

    for line_no, raw_line in enumerate(lines, 1):
        line = raw_line.strip()
        if summary is None:
            m = _SUMMARY_RE.fullmatch(line)
            if m:
                summary = tuple(int(v) for v in m.groups())
                summary_line = line_no
            continue
        if not line or line.startswith("**"):
            continue
        if line.startswith("*") and "end of schema" in line.lower():
            finish_node(line_no)
            break
        nm = _NODE_RE.fullmatch(line)
        if nm:
            finish_node(line_no)
            nt = int(nm.group(1))
            if nt in seen_types:
                raise SchemaParseError(f"Duplicate node type {nt}", line_no)
            seen_types.add(nt)
            xmt, fcnt, vflag = int(nm.group(4)), int(nm.group(5)), int(nm.group(6))
            if xmt not in (0, 1) or vflag not in (0, 1) or fcnt < 0:
                raise SchemaParseError(f"Invalid node flags on node {nt}", line_no)
            cur_header = (nt, nm.group(2).strip(), nm.group(3).strip(), xmt, fcnt, vflag, line_no)
            cur_fields = []
            continue
        fm = _FIELD_RE.fullmatch(line)
        if fm:
            if cur_header is None:
                raise SchemaParseError("Field outside node definition", line_no)
            fname, ftype, xmt_s, ptr_s, nelts_s = fm.groups()
            if ftype not in VALID_FIELD_TYPES:
                raise SchemaParseError(f"Unknown field type {ftype!r}", line_no)
            xmt, ptr_cls, nelts = int(xmt_s), int(ptr_s), int(nelts_s)
            if xmt not in (0, 1) or ptr_cls < 0 or (ftype != "p" and ptr_cls != 0) or nelts < 0:
                raise SchemaParseError(f"Invalid field descriptor {fname!r}", line_no)
            cur_fields.append(FieldDescriptor(fname.strip(), ptr_cls, nelts, ftype, xmt, line_no))
            continue
        raise SchemaParseError(f"Malformed schema line: {line!r}", line_no)

    if summary is None:
        raise SchemaParseError("Missing 4-integer schema summary", len(lines) or 1)
    finish_node(len(lines))
    max_nt, exp_nodes, exp_fields, storage_sz = summary
    actual_fields = sum(n.field_count for n in nodes)
    if len(nodes) != exp_nodes or actual_fields != exp_fields:
        raise SchemaParseError(
            f"Summary mismatch: expected {exp_nodes} nodes/{exp_fields} fields, "
            f"got {len(nodes)}/{actual_fields}",
            summary_line,
        )
    return TextSchema(
        max_nt, exp_nodes, exp_fields, storage_sz,
        tuple(sorted(nodes, key=lambda item: item.node_type)),
        len(lines), summary_line,
    )


def resolve_schema(
    schema_text: str,
    embedded_base: int,
    input_path: Path | str | None = None,
    schema_dir: Path | str | None = None,
    profile_dir: Path | str | None = None,
) -> Path:
    """Locate a user-supplied .sch_txt file without bundling proprietary schemas."""
    candidates: list[Path] = []
    names = [
        f"{schema_text}.sch_txt",
        f"{schema_text.lower()}.sch_txt",
        f"sch_{embedded_base}.sch_txt",
        f"SCH_{embedded_base}.sch_txt",
    ]

    def add_dir(folder: Path | str | None) -> None:
        if not folder:
            return
        p = Path(folder)
        if p.is_file():
            candidates.append(p)
        else:
            for nm in names:
                candidates.append(p / nm)

    add_dir(schema_dir)
    env_schema = os.environ.get("NXPRT_SCHEMA")
    if env_schema:
        add_dir(env_schema)
    if input_path is not None:
        add_dir(Path(input_path).resolve().parent)
    if profile_dir is not None:
        add_dir(Path(profile_dir) / "schemas")

    seen: set[str] = set()
    searched: list[str] = []
    for cand in candidates:
        key = str(cand)
        if key in seen:
            continue
        seen.add(key)
        searched.append(key)
        if cand.is_file():
            return cand

    raise SchemaNotFoundError(schema_text, embedded_base, searched)


# ---------------------------------------------------------------------------
# Record decoders (X_B neutral binary + X_T ASCII text)
# ---------------------------------------------------------------------------
class RecordDecodeError(XBPrefixError):
    pass


@dataclass(frozen=True)
class DecodedField:
    descriptor: FieldDescriptor
    value: object

    @property
    def name(self) -> str:
        return self.descriptor.name


@dataclass(frozen=True)
class NodeRecord:
    node_type: int
    node_index: int
    variable_length: int | None
    start_offset: int
    end_offset: int
    definition: NodeDefinition
    effective_fields: tuple[FieldDescriptor, ...]
    fields: tuple[DecodedField, ...]


@dataclass(frozen=True)
class DecodedStream:
    prefix: XBPrefix
    records: tuple[NodeRecord, ...]
    terminator_offset: int
    final_offset: int

    @property
    def record_count(self) -> int:
        return len(self.records)


def _decode_inline_definition(
    stream: BinaryIO, start_offset: int, node_type: int
) -> tuple[NodeDefinition, int]:
    stream.seek(start_offset)
    offset = start_offset
    field_count = _read_edit_byte(stream, offset, "inline field count")
    offset += 1
    name, consumed = _read_short_string(stream, offset, "inline node name")
    offset += consumed
    desc, consumed = _read_short_string(stream, offset, "inline node description")
    offset += consumed
    if not name:
        raise RecordDecodeError(f"Inline node {node_type} has no name", start_offset)
    fields: list[FieldDescriptor] = []
    for _ in range(field_count):
        fdesc, consumed = _read_field_descriptor(stream, offset)
        offset += consumed
        fields.append(fdesc)
    defn = NodeDefinition(
        node_type=node_type, name=name, description=desc, xmt_code=1,
        declared_field_count=field_count,
        is_variable=any(f.n_elts == 1 for f in fields),
        fields=tuple(fields), source_line=0,
    )
    return defn, offset


def decode_xb_records(stream: BinaryIO, base_schema: TextSchema) -> DecodedStream:
    """Decode every record of a neutral-binary X_B stream."""
    stream.seek(0)
    prefix = decode_xb_prefix(stream)
    if prefix.user_field_size:
        raise RecordDecodeError(
            f"Unsupported user_field_size {prefix.user_field_size}", prefix.node_stream_offset
        )

    stream.seek(prefix.node_stream_offset)
    offset = prefix.node_stream_offset
    records: list[NodeRecord] = []
    definitions: dict[int, tuple[NodeDefinition, tuple[FieldDescriptor, ...]]] = {}
    seen_indices: set[int] = set()

    while True:
        rec_start = offset
        nt_bytes = stream.read(2)
        if len(nt_bytes) != 2:
            raise RecordDecodeError("Truncated node type", offset + len(nt_bytes))
        node_type = int.from_bytes(nt_bytes, "big", signed=False)
        offset += 2

        if node_type == 1:
            idx, consumed = decode_physical_value(stream, "p", offset)
            offset += consumed
            if idx != 0:
                raise RecordDecodeError(f"Terminator index must be 0, got {idx}", offset - consumed)
            if stream.read(1):
                raise RecordDecodeError("Trailing bytes after X_B terminator", offset)
            return DecodedStream(prefix, tuple(records), rec_start, offset)

        if node_type not in definitions:
            try:
                defn = base_schema.node(node_type)
            except KeyError:
                defn, offset = _decode_inline_definition(stream, offset, node_type)
                eff = defn.effective_fields
            else:
                edit = decode_edit_stream(stream, offset, defn.effective_fields)
                eff = edit.effective_fields
                offset = edit.first_byte_after_z
            definitions[node_type] = (defn, eff)
        else:
            defn, eff = definitions[node_type]

        var_len: int | None = None
        if defn.is_variable:
            vval, consumed = decode_physical_value(stream, "d", offset)
            offset += consumed
            var_len = int(vval)
            if var_len < 0:
                raise RecordDecodeError(f"Negative variable length {var_len}", offset - consumed)

        idx_val, consumed = decode_physical_value(stream, "p", offset)
        offset += consumed
        node_index = int(idx_val)
        if node_index == 0 or node_index in seen_indices:
            raise RecordDecodeError(f"Invalid or duplicate node index {node_index}", offset - consumed)
        seen_indices.add(node_index)

        decoded_fields: list[DecodedField] = []
        for desc in eff:
            count = var_len if desc.n_elts == 1 else (desc.n_elts or 1)
            if count is None:
                raise RecordDecodeError(f"Variable field {desc.name!r} on fixed node", offset)
            vals = []
            for _ in range(count):
                val, consumed = decode_physical_value(stream, desc.wire_type, offset)
                offset += consumed
                vals.append(val)
            fval: object = vals[0] if desc.n_elts == 0 else tuple(vals)
            decoded_fields.append(DecodedField(desc, fval))

        records.append(NodeRecord(
            node_type, node_index, var_len, rec_start, offset, defn, eff, tuple(decoded_fields)
        ))
        stream.seek(offset)


class _XtScanner:
    """Whitespace-delimited tokenizer for Parasolid ASCII text transmit (X_T) streams."""

    def __init__(self, text: str) -> None:
        self.text = text
        self.pos = 0
        self.length = len(text)

    def skip_ws(self) -> None:
        while self.pos < self.length and self.text[self.pos].isspace():
            self.pos += 1

    def eof(self) -> bool:
        self.skip_ws()
        return self.pos >= self.length

    def read_token(self) -> str:
        self.skip_ws()
        start = self.pos
        while self.pos < self.length and not self.text[self.pos].isspace():
            self.pos += 1
        if start == self.pos:
            raise RecordDecodeError("Unexpected EOF in X_T stream", self.pos)
        return self.text[start:self.pos]

    def read_int(self) -> int:
        tok = self.read_token()
        try:
            return int(tok)
        except ValueError as exc:
            raise RecordDecodeError(f"Expected int in X_T, got {tok!r}", self.pos) from exc

    def read_float(self) -> float:
        tok = self.read_token()
        try:
            return float(tok)
        except ValueError as exc:
            raise RecordDecodeError(f"Expected float in X_T, got {tok!r}", self.pos) from exc

    def read_pointer(self) -> int:
        tok = self.read_token()
        if tok == "?" or tok == "$":
            return 0
        if tok.startswith("?") or tok.startswith("$"):
            return 0
        try:
            return int(tok)
        except ValueError as exc:
            raise RecordDecodeError(f"Expected pointer in X_T, got {tok!r}", self.pos) from exc

    def read_char(self) -> bytes:
        tok = self.read_token()
        return tok[:1].encode("ascii", errors="replace")

    def read_logical(self) -> bool:
        tok = self.read_token()
        if tok in ("T", "t", "+", "1"):
            return True
        if tok in ("F", "f", "-", "0"):
            return False
        raise RecordDecodeError(f"Invalid logical {tok!r} in X_T", self.pos)

    def read_value(self, wire_type: str) -> object:
        if wire_type == "p":
            return self.read_pointer()
        if wire_type in ("d", "n", "u", "w"):
            return self.read_int()
        if wire_type == "f":
            return self.read_float()
        if wire_type == "i":
            return (self.read_float(), self.read_float())
        if wire_type in ("v", "h"):
            return (self.read_float(), self.read_float(), self.read_float())
        if wire_type == "b":
            return tuple(self.read_float() for _ in range(6))
        if wire_type == "c":
            return self.read_char()
        if wire_type == "l":
            return self.read_logical()
        raise UnsupportedFieldTypeError(f"Unsupported X_T wire type {wire_type!r}", self.pos)


def decode_xt_records(source_bytes: bytes, base_schema: TextSchema) -> DecodedStream:
    """Decode an ASCII Parasolid X_T stream against ``base_schema``."""
    text = source_bytes.decode("ascii", errors="replace")
    end_marker = text.find("**END_OF_HEADER")
    if end_marker == -1:
        raise InvalidContainerError("Missing **END_OF_HEADER in Parasolid X_T stream")
    meta = parse_parasolid_header(text[:end_marker])
    schema_text = meta.get("SCH", "SCH_0_0_0")
    parts = schema_text.split("_")
    emb_base = int(parts[3]) if len(parts) == 4 and parts[3].isdigit() else 0
    prefix = XBPrefix(
        magic=b"PS\x00\x00", modeller_text=meta.get("APPL", "X_T"),
        schema_text=schema_text, embedded_schema_base=emb_base,
        max_node_types=base_schema.max_node_types, user_field_size=0,
        node_stream_offset=end_marker, first_node_type=0,
    )
    body_start = text.find("\n", end_marker)
    scanner = _XtScanner(text[body_start + 1 if body_start != -1 else end_marker + 15 :])
    records: list[NodeRecord] = []
    seen: set[int] = set()

    # Optional X_T leading header line (T<n><modeller> ...) before first record
    while not scanner.eof():
        saved = scanner.pos
        tok = scanner.read_token()
        if tok.startswith("**"):
            continue
        if tok.startswith(("T", "V")) and len(tok) > 1 and tok[1:].isdigit():
            # Skip counted header text tokens before first numeric node type
            count = int(tok[1:])
            scanner.pos += count
            continue
        try:
            first_num = int(tok)
        except ValueError:
            continue
        scanner.pos = saved
        if first_num >= 1:
            break

    while not scanner.eof():
        rec_start = scanner.pos
        raw_type = scanner.read_int()
        node_type = abs(raw_type)
        if node_type == 1:
            term_idx = scanner.read_pointer()
            if term_idx != 0:
                raise RecordDecodeError(f"X_T terminator index must be 0, got {term_idx}", rec_start)
            return DecodedStream(prefix, tuple(records), rec_start, scanner.pos)
        try:
            defn = base_schema.node(node_type)
        except KeyError as exc:
            raise RecordDecodeError(f"Unknown X_T node type {node_type}", rec_start) from exc
        eff = defn.effective_fields
        var_len: int | None = None
        if defn.is_variable:
            var_len = scanner.read_int()
            if var_len < 0:
                raise RecordDecodeError(f"Negative X_T variable length {var_len}", rec_start)
        node_index = scanner.read_pointer()
        if node_index <= 0 or node_index in seen:
            raise RecordDecodeError(f"Invalid or duplicate X_T node index {node_index}", rec_start)
        seen.add(node_index)
        decoded_fields: list[DecodedField] = []
        for desc in eff:
            count = var_len if desc.n_elts == 1 else (desc.n_elts or 1)
            vals = [scanner.read_value(desc.wire_type) for _ in range(count or 0)]
            fval: object = vals[0] if desc.n_elts == 0 else tuple(vals)
            decoded_fields.append(DecodedField(desc, fval))
        records.append(NodeRecord(
            node_type, node_index, var_len, rec_start, scanner.pos, defn, eff, tuple(decoded_fields)
        ))

    raise RecordDecodeError("X_T stream ended without type-1 terminator", scanner.pos)


# ---------------------------------------------------------------------------
# Typed B-rep entity graph (expanded coverage: analytic + NURBS + swept/spun/offset/intersection)
# ---------------------------------------------------------------------------
BODY = 12
SHELL = 13
FACE = 14
LOOP = 15
EDGE = 16
HALFEDGE = 17
VERTEX = 18
REGION = 19
POINT = 29
LINE = 30
CIRCLE = 31
ELLIPSE = 32
INTERSECTION = 38
BSPLINE_VERTICES = 45
PLANE = 50
CYLINDER = 51
CONE = 52
SPHERE = 53
TORUS = 54
OFFSET_SURF = 60
SWEPT_SURF = 67
SPUN_SURF = 68
TRANSFORM = 100
B_SURFACE = 124
NURBS_SURF = 126
KNOT_MULT = 127
KNOT_SET = 128
TRIMMED_CURVE = 133
B_CURVE = 134
NURBS_CURVE = 136
SP_CURVE = 137

TYPE_NAMES = {
    BODY: "BODY", SHELL: "SHELL", FACE: "FACE", LOOP: "LOOP", EDGE: "EDGE",
    HALFEDGE: "HALFEDGE", VERTEX: "VERTEX", REGION: "REGION", POINT: "POINT",
    LINE: "LINE", CIRCLE: "CIRCLE", ELLIPSE: "ELLIPSE",
    INTERSECTION: "INTERSECTION", BSPLINE_VERTICES: "BSPLINE_VERTICES",
    PLANE: "PLANE", CYLINDER: "CYLINDER", CONE: "CONE", SPHERE: "SPHERE",
    TORUS: "TORUS", OFFSET_SURF: "OFFSET_SURF", SWEPT_SURF: "SWEPT_SURF",
    SPUN_SURF: "SPUN_SURF", TRANSFORM: "TRANSFORM", B_SURFACE: "B_SURFACE",
    NURBS_SURF: "NURBS_SURF", KNOT_MULT: "KNOT_MULT", KNOT_SET: "KNOT_SET",
    TRIMMED_CURVE: "TRIMMED_CURVE", B_CURVE: "B_CURVE",
    NURBS_CURVE: "NURBS_CURVE", SP_CURVE: "SP_CURVE",
}

SUPPORTED_SURFACES = frozenset({
    PLANE, CYLINDER, CONE, SPHERE, TORUS, B_SURFACE, OFFSET_SURF, SWEPT_SURF, SPUN_SURF,
})
SUPPORTED_CURVES = frozenset({
    LINE, CIRCLE, ELLIPSE, B_CURVE, TRIMMED_CURVE, INTERSECTION, SP_CURVE,
})
PERIODIC_CURVES = frozenset({CIRCLE, ELLIPSE})

Vector = tuple[float, float, float]


class EntityGraphError(NxPrtError):
    pass


class DanglingPointerError(EntityGraphError):
    pass


class WrongNodeTypeError(EntityGraphError):
    pass


class BrokenRingError(EntityGraphError):
    pass


class UnsupportedEntityError(EntityGraphError):
    pass


class TopologyError(EntityGraphError):
    pass


@dataclass(frozen=True)
class TransformMatrix:
    rotation: tuple[float, ...]  # 9 floats, row-major 3x3
    translation: Vector          # metres
    scale: float = 1.0


@dataclass(frozen=True)
class NurbsCurveData:
    degree: int
    poles: tuple[Vector, ...]
    weights: tuple[float, ...] | None
    knots: tuple[float, ...]
    mults: tuple[int, ...]
    periodic: bool
    closed: bool


@dataclass(frozen=True)
class NurbsSurfaceData:
    u_degree: int
    v_degree: int
    poles: tuple[tuple[Vector, ...], ...]           # [u][v]
    weights: tuple[tuple[float, ...], ...] | None   # [u][v]
    u_knots: tuple[float, ...]
    v_knots: tuple[float, ...]
    u_mults: tuple[int, ...]
    v_mults: tuple[int, ...]
    u_periodic: bool
    v_periodic: bool


@dataclass(frozen=True)
class Surface:
    kind: int
    origin: Vector = (0.0, 0.0, 0.0)
    axis: Vector = (0.0, 0.0, 1.0)
    x_axis: Vector | None = None
    radius: float | None = None
    major_radius: float | None = None
    minor_radius: float | None = None
    sin_half_angle: float | None = None
    sense_positive: bool = True
    nurbs: NurbsSurfaceData | None = None
    base_surface: Surface | None = None
    offset_distance: float | None = None
    section_curve: Curve | None = None
    sweep_vector: Vector | None = None

    @property
    def normal(self) -> Vector:
        return self.axis

    @property
    def is_planar(self) -> bool:
        return self.kind == PLANE


@dataclass(frozen=True)
class Curve:
    kind: int
    origin: Vector = (0.0, 0.0, 0.0)
    direction: Vector | None = None
    normal: Vector | None = None
    x_axis: Vector | None = None
    radius: float | None = None
    major_radius: float | None = None
    minor_radius: float | None = None
    sense_positive: bool = True
    nurbs: NurbsCurveData | None = None
    surfaces: tuple[Surface, Surface] | None = None  # INTERSECTION pair
    trim_start: Vector | None = None
    trim_end: Vector | None = None

    @property
    def is_periodic(self) -> bool:
        if self.kind in PERIODIC_CURVES:
            return True
        if self.kind == B_CURVE and self.nurbs is not None:
            return bool(self.nurbs.periodic or self.nurbs.closed)
        return False


@dataclass(frozen=True)
class EdgeGeometry:
    index: int
    curve_index: int
    start: Vector | None
    end: Vector | None
    start_vertex: int
    end_vertex: int
    curve: Curve

    @property
    def is_closed(self) -> bool:
        return self.start is None and self.end is None


@dataclass(frozen=True)
class LoopGeometry:
    index: int
    halfedges: tuple[int, ...]
    points: tuple[Vector | None, ...]
    edges: tuple[int, ...]
    senses: tuple[bool, ...]


@dataclass(frozen=True)
class FaceGeometry:
    index: int
    surface: Surface
    surface_index: int
    loops: tuple[LoopGeometry, ...]
    sense_positive: bool


@dataclass(frozen=True)
class BodyGeometry:
    index: int
    faces: tuple[FaceGeometry, ...]
    transform: TransformMatrix | None = None


class EntityGraph:
    """Resolved, validated B-rep view over a ``DecodedStream``."""

    def __init__(self, decoded: DecodedStream) -> None:
        self._decoded = decoded
        self._by_index = {r.node_index: r for r in decoded.records}
        self._values = {
            r.node_index: {f.name: f.value for f in r.fields}
            for r in decoded.records
        }

    def record(self, index: int, expected: int | None = None, context: str = "") -> NodeRecord:
        if not index:
            raise DanglingPointerError(f"Null pointer where a record is required ({context})")
        try:
            rec = self._by_index[index]
        except KeyError as exc:
            raise DanglingPointerError(f"Pointer {index} not found ({context})") from exc
        if expected is not None and rec.node_type != expected:
            raise WrongNodeTypeError(
                f"Pointer {index} is type {rec.node_type} ({TYPE_NAMES.get(rec.node_type, '?')}), "
                f"expected {expected} ({TYPE_NAMES.get(expected, '?')}) ({context})"
            )
        return rec

    def values(self, index: int) -> dict[str, object]:
        if index not in self._values:
            raise DanglingPointerError(f"Pointer {index} not found")
        return self._values[index]

    def of_type(self, node_type: int) -> list[NodeRecord]:
        return [r for r in self._decoded.records if r.node_type == node_type]

    def chain(self, first: int, key: str = "next") -> list[int]:
        out: list[int] = []
        seen: set[int] = set()
        idx = first
        while idx and idx not in seen:
            seen.add(idx)
            out.append(idx)
            idx = int(self.values(idx).get(key, 0) or 0)
        return out

    @staticmethod
    def _vec(values: dict, *names: str) -> Vector:
        for name in names:
            if name in values:
                return tuple(float(c) for c in values[name])  # type: ignore[return-value]
        raise EntityGraphError(f"None of {names} found in {sorted(values)}")

    def _transform(self, index: int) -> TransformMatrix | None:
        if not index:
            return None
        tv = self.values(index)
        rot = tuple(float(x) for x in tv.get("rotation_matrix", (1, 0, 0, 0, 1, 0, 0, 0, 1)))
        trans = self._vec(tv, "translation_vector") if "translation_vector" in tv else (0.0, 0.0, 0.0)
        scale = float(tv.get("scale", 1.0) or 1.0)
        return TransformMatrix(rot, trans, scale)

    def _decode_nurbs_curve(self, nurbs_idx: int) -> NurbsCurveData:
        nv = self.values(nurbs_idx)
        degree = int(nv["degree"])
        n_verts = int(nv["n_vertices"])
        vdim = int(nv["vertex_dim"])
        rational = bool(nv.get("rational", False))
        periodic = bool(nv.get("periodic", False))
        closed = bool(nv.get("closed", False))

        verts_raw = tuple(float(x) for x in self.values(int(nv["bspline_vertices"]))["vertices"])
        mults = tuple(int(x) for x in self.values(int(nv["knot_mult"]))["mult"])
        knots = tuple(float(x) for x in self.values(int(nv["knots"]))["knots"])
        if len(verts_raw) < n_verts * vdim:
            raise EntityGraphError(f"NURBS_CURVE {nurbs_idx}: insufficient vertex floats")
        poles: list[Vector] = []
        weights: list[float] | None = [] if rational else None
        for i in range(n_verts):
            base = i * vdim
            if rational and vdim >= 4:
                w = verts_raw[base + 3]
                if abs(w) < 1e-15:
                    raise EntityGraphError(f"NURBS_CURVE {nurbs_idx}: zero rational weight")
                poles.append((verts_raw[base] / w, verts_raw[base + 1] / w, verts_raw[base + 2] / w))
                weights.append(w)  # type: ignore[union-attr]
            else:
                z = verts_raw[base + 2] if vdim >= 3 else 0.0
                poles.append((verts_raw[base], verts_raw[base + 1], z))
        return NurbsCurveData(
            degree, tuple(poles), tuple(weights) if weights is not None else None,
            knots, mults, periodic, closed,
        )

    def _decode_nurbs_surface(self, nurbs_idx: int) -> NurbsSurfaceData:
        nv = self.values(nurbs_idx)
        u_deg = int(nv["u_degree"])
        v_deg = int(nv["v_degree"])
        nu = int(nv["n_u_vertices"])
        nv_cnt = int(nv["n_v_vertices"])
        vdim = int(nv["vertex_dim"])
        rational = bool(nv.get("rational", False))
        u_per = bool(nv.get("u_periodic", False))
        v_per = bool(nv.get("v_periodic", False))

        verts_raw = tuple(float(x) for x in self.values(int(nv["bspline_vertices"]))["vertices"])
        u_mults = tuple(int(x) for x in self.values(int(nv["u_knot_mult"]))["mult"])
        v_mults = tuple(int(x) for x in self.values(int(nv["v_knot_mult"]))["mult"])
        u_knots = tuple(float(x) for x in self.values(int(nv["u_knots"]))["knots"])
        v_knots = tuple(float(x) for x in self.values(int(nv["v_knots"]))["knots"])
        if len(verts_raw) < nu * nv_cnt * vdim:
            raise EntityGraphError(f"NURBS_SURF {nurbs_idx}: insufficient vertex floats")

        poles_grid: list[tuple[Vector, ...]] = []
        weights_grid: list[tuple[float, ...]] | None = [] if rational else None
        for ui in range(nu):
            row_p: list[Vector] = []
            row_w: list[float] = []
            for vi in range(nv_cnt):
                base = (ui * nv_cnt + vi) * vdim
                if rational and vdim >= 4:
                    w = verts_raw[base + 3]
                    if abs(w) < 1e-15:
                        raise EntityGraphError(f"NURBS_SURF {nurbs_idx}: zero weight")
                    row_p.append((verts_raw[base] / w, verts_raw[base + 1] / w, verts_raw[base + 2] / w))
                    row_w.append(w)
                else:
                    row_p.append((verts_raw[base], verts_raw[base + 1], verts_raw[base + 2]))
            poles_grid.append(tuple(row_p))
            if weights_grid is not None:
                weights_grid.append(tuple(row_w))
        return NurbsSurfaceData(
            u_deg, v_deg, tuple(poles_grid),
            tuple(weights_grid) if weights_grid is not None else None,
            u_knots, v_knots, u_mults, v_mults, u_per, v_per,
        )

    def surface(self, surface_index: int) -> Surface:
        rec = self.record(surface_index, context="face surface")
        kind = rec.node_type
        if kind not in SUPPORTED_SURFACES:
            raise UnsupportedEntityError(
                f"Surface {surface_index} has unsupported node type {kind} "
                f"({TYPE_NAMES.get(kind, 'unknown')})"
            )
        sv = self.values(surface_index)
        sense_pos = sv.get("sense", b"+") == b"+"

        if kind in (PLANE, CYLINDER, CONE, SPHERE, TORUS):
            common = dict(
                kind=kind,
                origin=self._vec(sv, "pvec", "centre"),
                axis=self._vec(sv, "normal", "axis"),
                sense_positive=sense_pos,
            )
            if "x_axis" in sv:
                common["x_axis"] = self._vec(sv, "x_axis")
            if kind == PLANE:
                return Surface(**common)
            if kind == CYLINDER:
                return Surface(radius=float(sv["radius"]), **common)
            if kind == CONE:
                return Surface(
                    radius=float(sv["radius"]),
                    sin_half_angle=float(sv["sin_half_angle"]),
                    **common,
                )
            if kind == SPHERE:
                return Surface(radius=float(sv["radius"]), **common)
            return Surface(
                major_radius=float(sv["major_radius"]),
                minor_radius=float(sv["minor_radius"]),
                **common,
            )
        if kind == B_SURFACE:
            return Surface(
                kind=kind, sense_positive=sense_pos,
                nurbs=self._decode_nurbs_surface(int(sv["nurbs"])),
            )
        if kind == OFFSET_SURF:
            return Surface(
                kind=kind, sense_positive=sense_pos,
                base_surface=self.surface(int(sv["surface"])),
                offset_distance=float(sv["offset"]),
            )
        if kind == SWEPT_SURF:
            return Surface(
                kind=kind, sense_positive=sense_pos,
                section_curve=self.curve(int(sv["section"])),
                sweep_vector=self._vec(sv, "sweep"),
            )
        # SPUN_SURF
        return Surface(
            kind=kind, origin=self._vec(sv, "base"), axis=self._vec(sv, "axis"),
            sense_positive=sense_pos, section_curve=self.curve(int(sv["profile"])),
        )

    def curve(self, curve_index: int) -> Curve:
        rec = self.record(curve_index, context="edge curve")
        kind = rec.node_type
        if kind not in SUPPORTED_CURVES:
            raise UnsupportedEntityError(
                f"Curve {curve_index} has unsupported node type {kind} "
                f"({TYPE_NAMES.get(kind, 'unknown')})"
            )
        cv = self.values(curve_index)
        sense_pos = cv.get("sense", b"+") == b"+"

        if kind == TRIMMED_CURVE:
            basis = self.curve(int(cv["basis_curve"]))
            p1 = self._vec(cv, "point_1") if "point_1" in cv else None
            p2 = self._vec(cv, "point_2") if "point_2" in cv else None
            combined_sense = (basis.sense_positive == sense_pos)
            return Curve(
                kind=basis.kind, origin=basis.origin, direction=basis.direction,
                normal=basis.normal, x_axis=basis.x_axis, radius=basis.radius,
                major_radius=basis.major_radius, minor_radius=basis.minor_radius,
                sense_positive=combined_sense, nurbs=basis.nurbs,
                surfaces=basis.surfaces, trim_start=p1, trim_end=p2,
            )
        if kind == SP_CURVE:
            orig_idx = int(cv.get("original", 0) or 0)
            if orig_idx:
                orig = self.curve(orig_idx)
                return Curve(
                    kind=orig.kind, origin=orig.origin, direction=orig.direction,
                    normal=orig.normal, x_axis=orig.x_axis, radius=orig.radius,
                    major_radius=orig.major_radius, minor_radius=orig.minor_radius,
                    sense_positive=(orig.sense_positive == sense_pos),
                    nurbs=orig.nurbs, surfaces=orig.surfaces,
                )
            raise UnsupportedEntityError(
                f"SP_CURVE {curve_index} without an original 3D curve is not yet supported"
            )
        if kind == INTERSECTION:
            pair = cv["surface"]
            if not isinstance(pair, (list, tuple)) or len(pair) != 2:
                raise EntityGraphError(f"INTERSECTION {curve_index} missing surface pair")
            s0 = self.surface(int(pair[0]))
            s1 = self.surface(int(pair[1]))
            return Curve(kind=INTERSECTION, sense_positive=sense_pos, surfaces=(s0, s1))
        if kind == B_CURVE:
            return Curve(
                kind=B_CURVE, sense_positive=sense_pos,
                nurbs=self._decode_nurbs_curve(int(cv["nurbs"])),
            )

        origin = self._vec(cv, "pvec", "centre")
        x_axis = self._vec(cv, "x_axis") if "x_axis" in cv else None
        if kind == LINE:
            return Curve(
                kind=LINE, origin=origin, direction=self._vec(cv, "direction"),
                sense_positive=sense_pos,
            )
        if kind == CIRCLE:
            return Curve(
                kind=CIRCLE, origin=origin, normal=self._vec(cv, "normal"),
                x_axis=x_axis, radius=float(cv["radius"]), sense_positive=sense_pos,
            )
        return Curve(
            kind=ELLIPSE, origin=origin, normal=self._vec(cv, "normal"),
            x_axis=x_axis, major_radius=float(cv["major_radius"]),
            minor_radius=float(cv["minor_radius"]), sense_positive=sense_pos,
        )

    def _ring(self, loop_index: int) -> tuple[int, ...]:
        start = int(self.values(loop_index)["halfedge"])
        self.record(start, HALFEDGE, f"LOOP {loop_index} halfedge")
        ring: list[int] = []
        seen: set[int] = set()
        cur = start
        while cur and cur not in seen:
            seen.add(cur)
            ring.append(cur)
            self.record(cur, HALFEDGE, f"LOOP {loop_index} ring")
            cur = int(self.values(cur)["forward"])
        if cur != start or not ring:
            raise BrokenRingError(f"LOOP {loop_index}: halfedge ring did not close")
        return tuple(ring)

    def halfedge_start_point(self, halfedge_index: int) -> tuple[Vector | None, int]:
        hv = self.values(halfedge_index)
        v_idx = int(hv["vertex"])
        if v_idx == 0:
            return None, 0
        self.record(v_idx, VERTEX, f"HALFEDGE {halfedge_index} vertex")
        p_idx = int(self.values(v_idx)["point"])
        self.record(p_idx, POINT, f"VERTEX {v_idx} point")
        pvec = self.values(p_idx)["pvec"]
        return tuple(float(c) for c in pvec), v_idx  # type: ignore[return-value]

    def edge_geometry(self, edge_index: int) -> EdgeGeometry:
        ev = self.values(edge_index)
        curve_idx = int(ev["curve"])
        curve = self.curve(curve_idx)
        he_idx = int(ev["halfedge"])
        self.record(he_idx, HALFEDGE, f"EDGE {edge_index} halfedge")
        other_idx = int(self.values(he_idx)["other"])
        self.record(other_idx, HALFEDGE, f"HALFEDGE {he_idx} other")
        start, sv = self.halfedge_start_point(he_idx)
        end, ev_idx = self.halfedge_start_point(other_idx)
        if start is None or end is None:
            if not curve.is_periodic:
                raise TopologyError(f"EDGE {edge_index} is vertexless on non-periodic curve")
            if start is not None or end is not None:
                raise TopologyError(f"EDGE {edge_index} has vertex on only one end")
        elif sv == ev_idx and not curve.is_periodic:
            raise TopologyError(f"EDGE {edge_index} starts and ends at same vertex on non-periodic curve")
        return EdgeGeometry(edge_index, curve_idx, start, end, sv, ev_idx, curve)

    def loop_geometry(self, loop_index: int) -> LoopGeometry:
        ring = self._ring(loop_index)
        points: list[Vector | None] = []
        edges: list[int] = []
        senses: list[bool] = []
        for he in ring:
            pt, _ = self.halfedge_start_point(he)
            points.append(pt)
            hv = self.values(he)
            e_idx = int(hv["edge"])
            self.record(e_idx, EDGE, f"HALFEDGE {he} edge")
            edges.append(e_idx)
            senses.append(hv.get("sense", b"+") == b"+")
        return LoopGeometry(loop_index, ring, tuple(points), tuple(edges), tuple(senses))

    def face_geometry(self, face_index: int) -> FaceGeometry:
        fv = self.values(face_index)
        surf_idx = int(fv["surface"])
        surf = self.surface(surf_idx)
        loops = tuple(self.loop_geometry(li) for li in self.chain(int(fv["loop"])))
        if not loops:
            raise TopologyError(f"FACE {face_index} has no loops")
        return FaceGeometry(face_index, surf, surf_idx, loops, fv.get("sense", b"+") == b"+")

    def bodies(self) -> list[BodyGeometry]:
        body_recs = self.of_type(BODY)
        if not body_recs:
            raise TopologyError("Stream contains no BODY records")
        result: list[BodyGeometry] = []
        for brec in body_recs:
            bv = self.values(brec.node_index)
            t_idx = int(bv.get("transform", 0) or 0)
            tfm = self._transform(t_idx) if t_idx else None
            faces: list[FaceGeometry] = []
            for sh_idx in self.chain(int(bv["shell"])):
                sh_v = self.values(sh_idx)
                for f_idx in self.chain(int(sh_v["face"])):
                    self.record(f_idx, FACE, f"SHELL {sh_idx} face")
                    faces.append(self.face_geometry(f_idx))
            result.append(BodyGeometry(brec.node_index, tuple(faces), tfm))
        return result

    def faces(self) -> Iterator[FaceGeometry]:
        for body in self.bodies():
            yield from body.faces

    def validate(self) -> dict[str, int]:
        counts = {name.lower(): len(self.of_type(t)) for t, name in TYPE_NAMES.items()}
        if counts["halfedge"] != 2 * counts["edge"]:
            raise TopologyError(
                f"Expected 2 halfedges per edge, got {counts['halfedge']} / {counts['edge']}"
            )
        all_faces = list(self.faces())
        if len(all_faces) != counts["face"]:
            raise TopologyError(
                f"Walked {len(all_faces)} faces through shells, expected {counts['face']}"
            )
        seen_he: set[int] = set()
        edge_use: dict[int, int] = {}
        loop_total = 0
        for face in all_faces:
            loop_total += len(face.loops)
            for loop in face.loops:
                for he in loop.halfedges:
                    if he in seen_he:
                        raise TopologyError(f"HALFEDGE {he} used in multiple loops")
                    seen_he.add(he)
                for e_idx in loop.edges:
                    edge_use[e_idx] = edge_use.get(e_idx, 0) + 1
        if loop_total != counts["loop"] or len(seen_he) != counts["halfedge"]:
            raise TopologyError("Loop / halfedge coverage mismatch")
        for rec in self.of_type(EDGE):
            self.edge_geometry(rec.node_index)
        wrong = {e: n for e, n in edge_use.items() if n != 2}
        if wrong:
            raise TopologyError(f"{len(wrong)} edge(s) not shared by exactly 2 loops")
        counts["faces_walked"] = len(all_faces)
        counts["loops_walked"] = loop_total
        return counts


def build_entity_graph(decoded: DecodedStream) -> EntityGraph:
    graph = EntityGraph(decoded)
    graph.validate()
    return graph


def planar_volume_oracle(graph: EntityGraph, scale: float = 1000.0) -> float:
    """Pure-Python divergence-theorem volume oracle for planar polyhedral graphs (mm^3)."""
    total = 0.0
    for face in graph.faces():
        if not face.surface.is_planar:
            raise ValueError("planar_volume_oracle requires all faces to be planar")
        normal = face.surface.normal
        if face.sense_positive != face.surface.sense_positive:
            normal = (-normal[0], -normal[1], -normal[2])
        for loop in face.loops:
            pts = [tuple(c * scale for c in p) for p in loop.points if p is not None]
            if len(pts) < 3:
                continue
            ax = ay = az = 0.0
            for i, p0 in enumerate(pts):
                p1 = pts[(i + 1) % len(pts)]
                ax += 0.5 * (p0[1] * p1[2] - p0[2] * p1[1])
                ay += 0.5 * (p0[2] * p1[0] - p0[0] * p1[2])
                az += 0.5 * (p0[0] * p1[1] - p0[1] * p1[0])
            p_ref = pts[0]
            total += (p_ref[0] * ax + p_ref[1] * ay + p_ref[2] * az) / 3.0
    return total
