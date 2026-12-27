# SPDX-License-Identifier: LGPL-2.1-or-later
"""Unit tests for the Linux/Windows-hosted macOS cross-build & Mach-O verifier."""

from __future__ import annotations

import json
from pathlib import Path
import struct
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "packaging" / "macos"))

import check_macos  # noqa: E402


def _make_fake_macho(cputype: int, dylib: str = "/usr/lib/libSystem.B.dylib", signed: bool = True) -> bytes:
    """Build a minimal syntactically valid 64-bit little-endian Mach-O header + load commands."""
    cmds = bytearray()
    ncmds = 0

    # LC_LOAD_DYLIB (0x0C): cmd, cmdsize, name_offset(24), timestamp, curver, compatver, string + pad
    name_bytes = dylib.encode("utf-8") + b"\x00"
    cmdsize = (24 + len(name_bytes) + 7) & ~7
    cmds += struct.pack("<6I", check_macos.LC_LOAD_DYLIB, cmdsize, 24, 2, 0x00010000, 0x00010000)
    cmds += name_bytes + b"\x00" * (cmdsize - 24 - len(name_bytes))
    ncmds += 1

    if signed:
        cmds += struct.pack("<4I", check_macos.LC_CODE_SIGNATURE, 16, 0, 0)
        ncmds += 1

    header = struct.pack("<8I", check_macos.MH_MAGIC_64, cputype, 0, 2, ncmds, len(cmds), 0, 0)
    return bytes(header + cmds)


class MacOSCrossBuildTests(unittest.TestCase):
    def test_macho_thin_and_universal_arch_detection(self):
        arm = _make_fake_macho(check_macos.CPU_TYPE_ARM64, signed=True)
        x64 = _make_fake_macho(check_macos.CPU_TYPE_X86_64, signed=True)
        self.assertEqual([s.arch for s in check_macos.slices(arm)], ["arm64"])
        self.assertEqual([s.arch for s in check_macos.slices(x64)], ["x86_64"])
        self.assertTrue(check_macos.slices(arm)[0].signed)

        # Wrap both in a Universal (FAT_MAGIC) header
        off0 = 64
        off1 = off0 + len(arm)
        fat = bytearray(struct.pack(">2I", check_macos.FAT_MAGIC, 2))
        fat += struct.pack(">5I", check_macos.CPU_TYPE_ARM64, 0, off0, len(arm), 12)
        fat += struct.pack(">5I", check_macos.CPU_TYPE_X86_64, 0, off1, len(x64), 12)
        fat += b"\x00" * (off0 - len(fat)) + arm + x64
        self.assertEqual([s.arch for s in check_macos.slices(bytes(fat))], ["arm64", "x86_64"])

    def test_audit_monolithic_accepts_libsystem_and_rejects_extra_dylib(self):
        with tempfile.TemporaryDirectory() as tmp:
            ok_bin = Path(tmp) / "ok"
            ok_bin.write_bytes(_make_fake_macho(check_macos.CPU_TYPE_ARM64))
            self.assertEqual(check_macos.audit_monolithic(ok_bin, "arm64"), [])
            self.assertTrue(check_macos.audit_monolithic(ok_bin, "x86_64"))

            bad_bin = Path(tmp) / "bad"
            bad_bin.write_bytes(_make_fake_macho(check_macos.CPU_TYPE_ARM64, dylib="/opt/homebrew/lib/libfoo.dylib"))
            probs = check_macos.audit_monolithic(bad_bin, "arm64")
            self.assertTrue(any("libfoo.dylib" in p for p in probs))

    def test_toolchain_pins_have_valid_sha256_and_commit(self):
        data = json.loads((ROOT / "packaging" / "macos" / "toolchain.json").read_text(encoding="utf-8"))
        for tool in ("zig", "rcodesign"):
            for host in ("linux-x86_64", "windows-x86_64"):
                sha = data[tool][host]["sha256"]
                self.assertEqual(len(sha), 64, (tool, host))
                int(sha, 16)
        self.assertEqual(len(data["libdmg-hfsplus"]["commit"]), 40)

    def test_native_c_launcher_preserves_psn_strip_and_wait_contract(self):
        src = (ROOT / "packaging" / "macos" / "launcher.c").read_text(encoding="utf-8")
        self.assertIn("_NSGetExecutablePath", src)
        self.assertIn("-psn_", src)
        self.assertIn("--wait", src)
        self.assertIn("--freecad", src)


if __name__ == "__main__":
    unittest.main()
