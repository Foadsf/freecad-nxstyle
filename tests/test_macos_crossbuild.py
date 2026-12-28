# SPDX-License-Identifier: LGPL-2.1-or-later
"""Unit tests for the Linux/Windows-hosted macOS cross-build & Mach-O verifier."""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest import mock
import urllib.error

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "packaging" / "macos"))

import build_linux  # noqa: E402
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

    def _fetch(self, tmp, answers):
        """Fetch a tool that is already unpacked while the server gives `answers` in turn; the calls and waits."""
        content = b"archive"
        spec = {"url": "https://example.invalid/tool.tar.gz", "sha256": hashlib.sha256(content).hexdigest(),
                "bin": "tool"}
        dest = Path(tmp) / "tool-1"
        dest.mkdir()
        (dest / "tool").write_bytes(b"")
        waits = []
        urlopen = mock.Mock(side_effect=[
            io.BytesIO(content) if a == "ok" else urllib.error.HTTPError(spec["url"], a, "refused", {}, io.BytesIO())
            for a in answers])
        error = None
        with mock.patch.object(build_linux.urllib.request, "urlopen", urlopen), \
                mock.patch.object(build_linux.time, "sleep", waits.append), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            try:
                build_linux._fetch_tool("tool", spec, dest, Path(tmp) / "downloads")
            except urllib.error.HTTPError as e:
                error = e.code
        return urlopen.call_count, waits, error

    def test_tool_download_survives_one_refused_request(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(self._fetch(tmp, [403, "ok"]), (2, [10], None))
            self.assertEqual((Path(tmp) / "downloads" / "tool.tar.gz").read_bytes(), b"archive")

    def test_tool_download_gives_up_after_three_refusals(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(self._fetch(tmp, [403, 403, 403, "ok"]), (3, [10, 20], 403))


if __name__ == "__main__":
    unittest.main()
