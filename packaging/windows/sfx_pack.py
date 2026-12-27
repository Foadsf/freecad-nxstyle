#!/usr/bin/env python3
# SPDX-License-Identifier: LGPL-2.1-or-later
"""Make NX-Style's single-file Windows executable: the launcher stub with a folder appended as its payload.

    python packaging/windows/sfx_pack.py STUB.exe FOLDER OUT.exe --key 0.1.1     pack
    python packaging/windows/sfx_pack.py OUT.exe --verify                       check a packed .exe

Needs the zstandard package. The stub (launcher.c, sfx.c) decompresses with zstd's own decoder, built in.

Layout of OUT.exe (integers little-endian):

    STUB.exe as built (PE image; resources: icon, version, manifest)
    payload:
        "NXSFXZS1"  u64 logical size  u32 zstd window log
        one zstd frame (level 19, long-distance matching) of the logical stream
    trailer, the last 64 bytes:
        u64 payload offset  u64 payload size  char[32] key (NUL-padded)  "NXSTYLE-SFX-END!"

The logical stream is an index followed by the files' bytes in index order:
    "NXIDX1\\0\\0"  u32 file count, then per file: u32 path length, UTF-8 path with '/', u64 size

The key names the folder the stub unpacks into (%LOCALAPPDATA%\\FreeCAD-NXStyle\\runtime\\<key>): the version and
the first 12 hex digits of the payload's SHA-256, so a new build never reuses an old unpacked copy.
"""

from __future__ import annotations

import argparse
import hashlib
import re
import os
import struct
import sys
import time
from pathlib import Path

MAGIC, IDX_MAGIC, END_MAGIC = b"NXSFXZS1", b"NXIDX1\0\0", b"NXSTYLE-SFX-END!"
LEVEL, WINDOW_LOG = 19, 27          # 128 MiB window: the decoder allows exactly this much
CHUNK = 1 << 20


KEY_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,17}$")   # + "-" + 12 hex digits fits the 32-byte field
RESERVED = {"CON", "PRN", "AUX", "NUL"} | {f"{p}{i}" for p in ("COM", "LPT") for i in range(1, 10)}


def validate_key(key: str) -> str:
    """The version part of the unpack folder's name, checked before anything is written: the full
    key is <key>-<12 hex digits> in a 32-byte trailer field, and the stub uses it as one folder name."""
    if not KEY_RE.match(key or "") or key in (".", ".."):
        raise SystemExit(f"key {key!r} must be 1-18 characters of [A-Za-z0-9._-] starting alphanumeric")
    return key


def _check_rel_path(rel: str) -> None:
    parts = rel.split("/")
    if (not rel or rel.startswith("/") or "\\" in rel or ":" in rel
            or any(part in ("", ".", "..") or part.endswith((".", " "))
                   or part.split(".")[0].upper() in RESERVED for part in parts)):
        raise SystemExit(f"unsafe payload path {rel!r}")


def files_of(folder: Path) -> list[tuple[str, Path]]:
    """Every file under folder, or an error: an empty or symlinked directory, a symlink, or an
    unreadable folder must not silently make the payload incomplete."""
    folder = folder.resolve()
    out, seen = [], set()
    def on_error(e):
        raise SystemExit(f"cannot walk {folder}: {e}")
    for root, dirs, names in os.walk(folder, onerror=on_error):
        dirs.sort()
        for d in dirs:
            if (Path(root) / d).is_symlink():
                raise SystemExit(f"{Path(root) / d} is a symlinked directory; refusing to pack it")
        if not dirs and not names and Path(root) != folder:
            raise SystemExit(f"{root} is an empty directory; the payload format carries files only, "
                             "so it would be lost")
        for n in sorted(names):
            p = Path(root) / n
            if p.is_symlink() or not p.is_file():
                raise SystemExit(f"{p} is not a regular file; refusing to pack it")
            rel = p.relative_to(folder).as_posix()
            _check_rel_path(rel)
            if rel.casefold() in seen:
                raise SystemExit(f"duplicate payload path {rel!r}")
            seen.add(rel.casefold())
            out.append((rel, p))
    if not out:
        raise SystemExit(f"{folder} holds no files to pack")
    return out


def index_of(files: list[tuple[str, Path]]) -> tuple[bytes, int]:
    parts, total = [IDX_MAGIC, struct.pack("<I", len(files))], 0
    for rel, p in files:
        b = rel.encode("utf-8")
        size = p.stat().st_size
        parts.append(struct.pack("<I", len(b)) + b + struct.pack("<Q", size))
        total += size
    idx = b"".join(parts)
    return idx, len(idx) + total


class HashingWriter:
    def __init__(self, f):
        self.f, self.h, self.n = f, hashlib.sha256(), 0

    def write(self, b):
        self.f.write(b)
        self.h.update(b)
        self.n += len(b)
        return len(b)

    def flush(self):
        self.f.flush()


def pack(stub: Path, folder: Path, out: Path, key: str, level: int) -> None:
    validate_key(key)                      # before OUT is created, not after the payload is written
    folder_r, out_r = folder.resolve(), out.resolve()
    if out_r == folder_r or folder_r in out_r.parents:
        raise SystemExit(f"the output {out} is inside the folder being packed {folder}")
    if stub.resolve() == out_r:
        raise SystemExit("the output would overwrite the stub")
    files = files_of(folder)
    idx, logical = index_of(files)
    stub_bytes = stub.read_bytes()
    import zstandard
    t0 = time.monotonic()
    params = zstandard.ZstdCompressionParameters.from_level(level, window_log=WINDOW_LOG, enable_ldm=True,
                                                            threads=-1)
    with out.open("wb") as f:
        f.write(stub_bytes)
        head = MAGIC + struct.pack("<QI", logical, WINDOW_LOG)
        hw = HashingWriter(f)
        hw.write(head)
        cctx = zstandard.ZstdCompressor(compression_params=params)
        with cctx.stream_writer(hw, size=logical, closefd=False) as z:
            z.write(idx)
            for _rel, p in files:
                with p.open("rb") as src:
                    while chunk := src.read(CHUNK):
                        z.write(chunk)
        full_key = f"{key}-{hw.h.hexdigest()[:12]}"
        f.write(struct.pack("<QQ", len(stub_bytes), hw.n) + full_key.encode().ljust(32, b"\0") + END_MAGIC)
    print(f"{out.name}: {len(files)} files, {logical / 2**20:.0f} MB -> payload {hw.n / 2**20:.0f} MB, key {full_key}, "
          f"{time.monotonic() - t0:.0f} s")


class _LimitedReader:
    """At most n bytes of a file, so the zstd frame is streamed, never loaded whole, and the
    trailer is not fed to the decoder as a second frame."""
    def __init__(self, f, n):
        self.f, self.left = f, n
    def read(self, size=-1):
        if self.left <= 0:
            return b""
        data = self.f.read(self.left if size is None or size < 0 else min(size, self.left))
        self.left -= len(data)
        return data
    def readable(self):
        return True


def _read_exact(reader, n: int) -> bytes:
    buf = bytearray()
    while len(buf) < n:
        chunk = reader.read(n - len(buf))
        if not chunk:
            raise SystemExit("the payload ends inside its index")
        buf += chunk
    return bytes(buf)


def verify(exe: Path) -> int:
    """Decompress exe's payload (streaming) and check it against its index: every path safe and
    unique, every file's bytes present exactly as the index lists, nothing extra; prints the key."""
    import zstandard

    with exe.open("rb") as f:
        f.seek(0, os.SEEK_END)
        file_size = f.tell()
        if file_size < 64:
            raise SystemExit("no payload trailer")
        f.seek(-64, os.SEEK_END)
        off, size, key, magic = struct.unpack("<QQ32s16s", f.read(64))
        if magic != END_MAGIC:
            raise SystemExit("no payload trailer")
        if off + size + 64 != file_size or size < 20:
            raise SystemExit("the trailer does not match the file size")
        f.seek(off)
        head = f.read(20)
        if head[:8] != MAGIC:
            raise SystemExit("bad payload magic")
        logical, wlog = struct.unpack("<QI", head[8:])
        if wlog > WINDOW_LOG:
            raise SystemExit(f"unknown payload format (window log {wlog})")
        t0 = time.monotonic()
        dctx = zstandard.ZstdDecompressor(max_window_size=1 << wlog)
        reader = dctx.stream_reader(_LimitedReader(f, size - 20), read_size=CHUNK)
        if _read_exact(reader, 8) != IDX_MAGIC:
            raise SystemExit("the payload has no index")
        count = struct.unpack("<I", _read_exact(reader, 4))[0]
        entries, seen, idx_len = [], set(), 12
        for _ in range(count):
            ln = struct.unpack("<I", _read_exact(reader, 4))[0]
            if ln == 0 or ln > 1000:
                raise SystemExit("the payload's index is damaged")
            raw = _read_exact(reader, ln)
            entry_size = struct.unpack("<Q", _read_exact(reader, 8))[0]
            idx_len += 4 + ln + 8
            try:
                rel = raw.decode("utf-8")
            except UnicodeDecodeError:
                raise SystemExit("the payload's index holds a non-UTF-8 path") from None
            _check_rel_path(rel)
            if rel.casefold() in seen:
                raise SystemExit(f"duplicate payload path {rel!r}")
            seen.add(rel.casefold())
            entries.append((rel, entry_size))
        got = idx_len
        for _rel, entry_size in entries:
            left = entry_size
            while left:
                chunk = reader.read(min(left, CHUNK))
                if not chunk:
                    raise SystemExit("the payload ends inside a file")
                left -= len(chunk)
                got += len(chunk)
        if reader.read(1):
            raise SystemExit("the payload has more data than its index lists")
        if got != logical:
            raise SystemExit(f"the payload does not decompress to its index: {got} of {logical} bytes")
    name = key.rstrip(b"\0").decode(errors="replace")
    print(f"{exe.name}: key {name}, {len(entries)} files, {logical / 2**20:.0f} MB, "
          f"decompressed in {time.monotonic() - t0:.1f} s: ok")
    return 0


def restub(exe: Path, stub: Path, out: Path) -> int:
    """out = stub + exe's payload and key: a rebuilt launcher tried on a packed payload without packing again."""
    with exe.open("rb") as f:
        f.seek(0, os.SEEK_END)
        file_size = f.tell()
        if file_size < 64:
            raise SystemExit("no payload trailer")
        f.seek(-64, os.SEEK_END)
        off, size, key, magic = struct.unpack("<QQ32s16s", f.read(64))
        if magic != END_MAGIC:
            raise SystemExit("no payload trailer")
        if off + size + 64 != file_size:
            raise SystemExit("the trailer does not match the file size")
        stub_bytes = stub.read_bytes()
        with out.open("wb") as o:
            o.write(stub_bytes)
            f.seek(off)
            left = size
            while left:
                chunk = f.read(min(left, 16 << 20))
                if not chunk:
                    raise SystemExit("the payload is truncated")
                o.write(chunk)
                left -= len(chunk)
            o.write(struct.pack("<QQ", len(stub_bytes), size) + key + END_MAGIC)
    print(f"{out.name}: {stub.name} + the payload of {exe.name}")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("stub", type=Path)
    ap.add_argument("folder", type=Path, nargs="?")
    ap.add_argument("out", type=Path, nargs="?")
    ap.add_argument("--key", help="the version part of the unpack folder's name")
    ap.add_argument("--level", type=int, default=LEVEL)
    ap.add_argument("--verify", action="store_true", help="check the payload of STUB (a packed .exe) instead")
    ap.add_argument("--restub", type=Path, metavar="NEW_STUB",
                    help="write OUT (given as FOLDER) as NEW_STUB + the payload of STUB (a packed .exe)")
    args = ap.parse_args(argv)
    if args.verify:
        return verify(args.stub)
    if args.restub:
        if not args.folder:
            ap.error("--restub needs the output path")
        return restub(args.stub, args.restub, args.folder)
    if not (args.folder and args.out and args.key):
        ap.error("STUB FOLDER OUT and --key are needed to pack")
    pack(args.stub, args.folder, args.out, args.key, args.level)
    return 0


if __name__ == "__main__":
    sys.exit(main())
