#!/usr/bin/env python3
# SPDX-License-Identifier: LGPL-2.1-or-later
"""Pure-Python Mach-O inspection and Linux-native macOS .dmg verification.

Replaces macOS-only `lipo -archs`, `plutil`, `PlistBuddy`, and `hdiutil` checks so
GitHub Actions verifies NX-Style's macOS bundles on Linux/Windows runners (using
techniques from Foadsf/floss-macos-gui-mwe).
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass, field
import plistlib
import shutil
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

MH_MAGIC_64 = 0xFEEDFACF
FAT_MAGIC = 0xCAFEBABE
CPU_TYPE_X86_64 = 0x01000007
CPU_TYPE_ARM64 = 0x0100000C
CPU_NAMES = {CPU_TYPE_X86_64: "x86_64", CPU_TYPE_ARM64: "arm64"}

LC_LOAD_DYLIB = 0x0C
LC_LOAD_WEAK_DYLIB = 0x80000018
LC_REEXPORT_DYLIB = 0x8000001F
LC_LAZY_LOAD_DYLIB = 0x20
LC_LOAD_UPWARD_DYLIB = 0x80000023
LC_RPATH = 0x8000001C
LC_BUILD_VERSION = 0x32
LC_CODE_SIGNATURE = 0x1D
DYLIB_COMMANDS = {
    LC_LOAD_DYLIB,
    LC_LOAD_WEAK_DYLIB,
    LC_REEXPORT_DYLIB,
    LC_LAZY_LOAD_DYLIB,
    LC_LOAD_UPWARD_DYLIB,
}


@dataclass
class Slice:
    arch: str
    cputype: int
    dylibs: list[str] = field(default_factory=list)
    rpaths: list[str] = field(default_factory=list)
    minos: str = ""
    signed: bool = False


def _version(v: int) -> str:
    return f"{v >> 16}.{(v >> 8) & 0xFF}.{v & 0xFF}"


def parse_thin(data: bytes) -> Slice:
    if len(data) < 32:
        raise ValueError("Mach-O data truncated before header")
    magic, cputype, _sub, _ft, ncmds, _scmds, _flags, _res = struct.unpack_from("<8I", data, 0)
    if magic != MH_MAGIC_64:
        raise ValueError(f"not a 64-bit little-endian Mach-O (magic {magic:#x})")
    sl = Slice(CPU_NAMES.get(cputype, f"cpu{cputype:#x}"), cputype)
    off = 32
    for _ in range(ncmds):
        if off + 8 > len(data):
            raise ValueError("Mach-O load command truncated")
        cmd, cmdsize = struct.unpack_from("<2I", data, off)
        if cmdsize < 8 or off + cmdsize > len(data):
            raise ValueError(f"Invalid Mach-O load command size {cmdsize}")
        if cmd in DYLIB_COMMANDS:
            name_off = struct.unpack_from("<I", data, off + 8)[0]
            sl.dylibs.append(data[off + name_off : off + cmdsize].split(b"\0", 1)[0].decode("utf-8", "replace"))
        elif cmd == LC_RPATH:
            name_off = struct.unpack_from("<I", data, off + 8)[0]
            sl.rpaths.append(data[off + name_off : off + cmdsize].split(b"\0", 1)[0].decode("utf-8", "replace"))
        elif cmd == LC_BUILD_VERSION and cmdsize >= 20:
            _plat, minos, _sdk = struct.unpack_from("<3I", data, off + 8)
            sl.minos = _version(minos)
        elif cmd == LC_CODE_SIGNATURE:
            sl.signed = True
        off += cmdsize
    return sl


def slices(data: bytes) -> list[Slice]:
    """Return every architecture slice of a thin or Universal (fat) Mach-O binary."""
    if len(data) < 8:
        raise ValueError("Mach-O file too short")
    if struct.unpack_from(">I", data, 0)[0] == FAT_MAGIC:
        n = struct.unpack_from(">I", data, 4)[0]
        out: list[Slice] = []
        for i in range(n):
            _cpu, _sub, offset, size, _align = struct.unpack_from(">5I", data, 8 + 20 * i)
            out.append(parse_thin(data[offset : offset + size]))
        return out
    return [parse_thin(data)]


def macho_archs(path: Path) -> list[str]:
    return [s.arch for s in slices(path.read_bytes())]


def audit_monolithic(path: Path, expected_arch: str) -> list[str]:
    """Verify a launcher Mach-O matches ``expected_arch`` and links only libSystem."""
    problems: list[str] = []
    sl = slices(path.read_bytes())
    archs = [s.arch for s in sl]
    if archs != [expected_arch]:
        problems.append(f"{path.name}: architectures {archs}, expected [{expected_arch}]")
    for s in sl:
        for d in s.dylibs:
            if d != "/usr/lib/libSystem.B.dylib":
                problems.append(f"{path.name} ({s.arch}): unexpected dylib {d}")
        for r in s.rpaths:
            problems.append(f"{path.name} ({s.arch}): unexpected LC_RPATH {r}")
    return problems


def _run(cmd: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True)


def verify_dmg(
    dmg_path: Path,
    arch: str,
    version: str,
    icon_path: Path,
    dmg_tool: Path,
    hfs_tool: Path,
    rcodesign_tool: Path | None = None,
) -> list[str]:
    """Verify a built macOS .dmg on Linux without a Mac."""
    failures: list[str] = []

    def check(cond: bool, msg: str) -> None:
        print(f"  [{'ok' if cond else 'FAIL'}] {msg}", flush=True)
        if not cond:
            failures.append(msg)

    with dmg_path.open("rb") as fh:
        fh.seek(-512, 2)
        trailer = fh.read(512)
    check(trailer[:4] == b"koly", f"{dmg_path.name}: UDIF 'koly' trailer present")

    with tempfile.TemporaryDirectory(prefix="nxstyle-verify-dmg-") as tmp_s:
        tmp = Path(tmp_s)
        raw = tmp / "raw.hfs"
        r = _run([str(dmg_tool), "extract", str(dmg_path), str(raw)])
        check(r.returncode == 0 and raw.is_file(), f"dmg extract UDIF -> HFS+ ({r.stderr.strip()[:200]})")
        if r.returncode != 0:
            return failures

        root_ls = _run([str(hfs_tool), str(raw), "ls", "/"]).stdout
        check("NX-Style.app" in root_ls, "volume root contains NX-Style.app")
        check("Applications" in root_ls, "volume root contains Applications symlink")
        check(".VolumeIcon.icns" in root_ls, "volume root contains .VolumeIcon.icns")

        # Extract key files via hfsplus for inspection
        plist_out = tmp / "Info.plist"
        icns_out = tmp / "nxstyle.icns"
        launcher_out = tmp / "NX-Style"
        code_res_out = tmp / "CodeResources"
        fc_cmd_out = tmp / "freecadcmd"
        launch_nx_out = tmp / "launch_nx.py"

        for hfs_src, local_dst in (
            ("/NX-Style.app/Contents/Info.plist", plist_out),
            ("/NX-Style.app/Contents/Resources/nxstyle.icns", icns_out),
            ("/NX-Style.app/Contents/MacOS/NX-Style", launcher_out),
            ("/NX-Style.app/Contents/_CodeSignature/CodeResources", code_res_out),
            ("/NX-Style.app/Contents/Resources/FreeCAD.app/Contents/Resources/bin/freecadcmd", fc_cmd_out),
            ("/NX-Style.app/Contents/Resources/nxstyle/launch_nx.py", launch_nx_out),
        ):
            ex = _run([str(hfs_tool), str(raw), "extract", hfs_src, str(local_dst)])
            check(ex.returncode == 0 and local_dst.is_file(), f"extracted {hfs_src}")

        if plist_out.is_file():
            pl = plistlib.loads(plist_out.read_bytes())
            check(pl.get("CFBundleIconFile") == "nxstyle", "Info.plist CFBundleIconFile == nxstyle")
            check(
                pl.get("CFBundleShortVersionString") == version,
                f"Info.plist CFBundleShortVersionString == {version} (got {pl.get('CFBundleShortVersionString')!r})",
            )
            check(pl.get("CFBundleIdentifier") == "io.github.foadsf.freecad-nxstyle", "Info.plist bundle identifier")

        if icns_out.is_file() and icon_path.is_file():
            check(icns_out.read_bytes() == icon_path.read_bytes(), "nxstyle.icns matches packaging/icons/nxstyle.icns")

        if launcher_out.is_file():
            sl = slices(launcher_out.read_bytes())
            check([s.arch for s in sl] == [arch], f"NX-Style launcher arch == [{arch}] (got {[s.arch for s in sl]})")
            check(all(s.signed for s in sl), "NX-Style launcher carries LC_CODE_SIGNATURE")
            problems = audit_monolithic(launcher_out, arch)
            check(not problems, f"NX-Style launcher links only libSystem ({'; '.join(problems)})")
            if rcodesign_tool and rcodesign_tool.is_file():
                sig = _run([str(rcodesign_tool), "print-signature-info", str(launcher_out)])
                check(
                    sig.returncode == 0 and "io.github.foadsf.freecad-nxstyle" in sig.stdout,
                    "rcodesign print-signature-info confirms io.github.foadsf.freecad-nxstyle",
                )

        if fc_cmd_out.is_file():
            fc_archs = macho_archs(fc_cmd_out)
            check(arch in fc_archs, f"bundled freecadcmd contains {arch} slice (got {fc_archs})")

        if launch_nx_out.is_file():
            check(launch_nx_out.stat().st_size > 1000, "bundled launch_nx.py is intact")

        macos_ls = _run([str(hfs_tool), str(raw), "ls", "/NX-Style.app/Contents/MacOS"]).stdout
        check("NX-Style" in macos_ls and "755" in macos_ls, "/NX-Style.app/Contents/MacOS/NX-Style is mode 0755")

    return failures


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Mach-O and macOS .dmg verifier (Linux/Windows/macOS)")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_arch = sub.add_parser("archs")
    p_arch.add_argument("binary", type=Path)

    p_aud = sub.add_parser("audit-launcher")
    p_aud.add_argument("binary", type=Path)
    p_aud.add_argument("--arch", required=True, choices=("arm64", "x86_64"))

    p_ver = sub.add_parser("verify-dmg")
    p_ver.add_argument("dmg", type=Path)
    p_ver.add_argument("--arch", required=True, choices=("arm64", "x86_64"))
    p_ver.add_argument("--version", required=True)
    p_ver.add_argument("--icon", type=Path, required=True)
    p_ver.add_argument("--dmg-tool", type=Path, required=True)
    p_ver.add_argument("--hfs-tool", type=Path, required=True)
    p_ver.add_argument("--rcodesign", type=Path, default=None)

    args = ap.parse_args(argv)
    if args.cmd == "archs":
        print(" ".join(macho_archs(args.binary)))
        return 0
    if args.cmd == "audit-launcher":
        probs = audit_monolithic(args.binary, args.arch)
        if probs:
            for p in probs:
                print(f"ERROR: {p}", file=sys.stderr)
            return 1
        print(f"ok: {args.binary.name} ({args.arch}, libSystem only)")
        return 0
    if args.cmd == "verify-dmg":
        dmg_t = args.dmg_tool if args.dmg_tool.exists() else Path(shutil.which("dmg") or args.dmg_tool)
        hfs_t = args.hfs_tool if args.hfs_tool.exists() else Path(shutil.which("hfsplus") or args.hfs_tool)
        fails = verify_dmg(args.dmg, args.arch, args.version, args.icon, dmg_t, hfs_t, args.rcodesign)
        if fails:
            print(f"{len(fails)} verification failure(s)", file=sys.stderr)
            return 1
        print("all macOS bundle checks passed")
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(main())
