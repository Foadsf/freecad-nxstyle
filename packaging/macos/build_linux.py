#!/usr/bin/env python3
# SPDX-License-Identifier: LGPL-2.1-or-later
"""Build NX-Style-<version>-macos-<arch>.dmg on Linux without a Mac, Xcode, or Apple SDK.

Adopted from Foadsf/floss-macos-gui-mwe:
  1. Bootstrap pinned Zig 0.16.0, rcodesign 0.29.0, and Mozilla's libdmg-hfsplus (SHA-256 / commit pinned).
  2. Fetch FreeCAD's pinned macOS .dmg (packaging/freecad.json) and extract FreeCAD.app on Linux.
  3. Cross-compile packaging/macos/launcher.c via `zig cc` for arm64 or x86_64 (libSystem only).
  4. Assemble NX-Style.app (Info.plist, PkgInfo, nxstyle.icns, FreeCAD.app, staged nxstyle).
  5. Ad-hoc sign the outer NX-Style.app via `rcodesign sign --exclude '**'` (preserving FreeCAD.app's signature).
  6. Build compressed UDIF .dmg via mkfs.hfsplus + hfsplus --symlinks clone_link + dmg build.

Usage:
    python3 packaging/macos/build_linux.py bootstrap [--tools-dir .macos-tools]
    python3 packaging/macos/build_linux.py build <arm64|x86_64> <out-dir> [--tools-dir .macos-tools]
"""

from __future__ import annotations

import argparse
import hashlib
import http.client
import json
import os
import plistlib
import platform
import shutil
import subprocess
import sys
import tarfile
import time
import urllib.request
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
sys.path.insert(0, str(HERE))
import check_macos  # noqa: E402

ZIG_ARCH = {"arm64": "aarch64", "x86_64": "x86_64"}


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _run(cmd: list, **kw) -> subprocess.CompletedProcess:
    return subprocess.run([str(c) for c in cmd], check=True, **kw)


def _host_key() -> str:
    sys_name = platform.system().lower()
    mach = platform.machine().lower()
    arch = {"amd64": "x86_64", "x86_64": "x86_64"}.get(mach)
    if sys_name not in ("linux", "windows") or not arch:
        raise SystemExit(f"Unsupported host for macOS cross-build: {platform.system()} {platform.machine()}")
    return f"{sys_name}-{arch}"


def _fetch_tool(name: str, spec: dict, dest: Path, downloads: Path) -> Path:
    downloads.mkdir(parents=True, exist_ok=True)
    archive = downloads / spec["url"].rsplit("/", 1)[-1]
    if not archive.is_file() or _sha256(archive) != spec["sha256"]:
        print(f"  downloading {name}: {spec['url']}", flush=True)
        req = urllib.request.Request(spec["url"], headers={"User-Agent": "freecad-nxstyle-macos-build"})
        for attempt in range(1, 4):  # as bundle.fetch: one refused or dropped request must not fail the build
            try:
                with urllib.request.urlopen(req, timeout=300) as r, archive.open("wb") as fh:
                    shutil.copyfileobj(r, fh)
                break
            except (OSError, http.client.HTTPException) as e:
                print(f"  download failed (attempt {attempt}): {e}", file=sys.stderr, flush=True)
                if attempt == 3:
                    raise
                time.sleep(10 * attempt)
    got = _sha256(archive)
    if got != spec["sha256"]:
        archive.unlink(missing_ok=True)
        raise SystemExit(f"{name}: SHA-256 mismatch (expected {spec['sha256']}, got {got})")
    binary = dest / spec["bin"]
    if not binary.is_file():
        dest.mkdir(parents=True, exist_ok=True)
        if archive.name.endswith(".zip"):
            with zipfile.ZipFile(archive) as zf:
                zf.extractall(dest)
        else:
            with tarfile.open(archive) as tf:
                tf.extractall(dest, filter="data")
        binary.chmod(binary.stat().st_mode | 0o111)
    print(f"  {name}: {binary}", flush=True)
    return binary


def _build_libdmg(spec: dict, tools_dir: Path) -> dict[str, str]:
    src = tools_dir / "libdmg-hfsplus"
    dmg_bin = src / "build" / "dmg" / "dmg"
    hfs_bin = src / "build" / "hfs" / "hfsplus"
    if dmg_bin.is_file() and hfs_bin.is_file():
        print(f"  libdmg-hfsplus: cached at {src}", flush=True)
        return {"dmg": str(dmg_bin), "hfsplus": str(hfs_bin)}
    if not src.exists():
        _run(["git", "clone", "--quiet", spec["repo"], str(src)])
    _run(["git", "-C", str(src), "checkout", "--quiet", spec["commit"]])
    for cmd in (
        ["cmake", "-S", str(src), "-B", str(src / "build"), "-DCMAKE_BUILD_TYPE=Release"],
        ["cmake", "--build", str(src / "build"), "--target", "dmg-bin", "hfsplus", "-j", "4"],
    ):
        r = subprocess.run(cmd, capture_output=True, text=True)
        if r.returncode:
            raise SystemExit(f"{' '.join(cmd)} failed:\n{r.stdout[-3000:]}\n{r.stderr[-3000:]}")
    print(f"  libdmg-hfsplus: built {spec['commit'][:12]}", flush=True)
    return {"dmg": str(dmg_bin), "hfsplus": str(hfs_bin)}


def bootstrap(tools_dir: Path, need_dmg: bool = True) -> dict[str, str]:
    spec = json.loads((HERE / "toolchain.json").read_text(encoding="utf-8"))
    hkey = _host_key()
    tools_dir = tools_dir.resolve()
    downloads = tools_dir / "downloads"
    print(f"==> Bootstrapping macOS cross-build toolchain for {hkey}", flush=True)
    found: dict[str, str] = {"host": hkey}
    for name in ("zig", "rcodesign"):
        found[name] = str(_fetch_tool(name, spec[name][hkey], tools_dir / f"{name}-{spec[name]['version']}", downloads))
    if need_dmg and hkey.startswith("linux"):
        mkfs = shutil.which("mkfs.hfsplus") or shutil.which("mkfs.hfsplus", path="/usr/sbin:/sbin")
        if not mkfs:
            raise SystemExit("mkfs.hfsplus not found: install hfsprogs (sudo apt-get install -y hfsprogs)")
        found["mkfs_hfsplus"] = mkfs
        found.update(_build_libdmg(spec["libdmg-hfsplus"], tools_dir))
    tools_dir.mkdir(parents=True, exist_ok=True)
    (tools_dir / "tools.json").write_text(json.dumps(found, indent=2) + "\n", encoding="utf-8")
    return found


def _extract_freecad_app(dmg_path: Path, dest_app: Path, work: Path, dmg_tool: Path, hfs_tool: Path) -> None:
    """Extract FreeCAD.app from FreeCAD's upstream .dmg on Linux preserving symlinks & modes."""
    raw_hfs = work / "upstream.hfs"
    raw_hfs.unlink(missing_ok=True)
    print(f"==> Extracting HFS+ partition from {dmg_path.name}", flush=True)
    _run([dmg_tool, "extract", dmg_path, raw_hfs], stdout=subprocess.DEVNULL)

    dest_app.parent.mkdir(parents=True, exist_ok=True)
    if dest_app.exists():
        shutil.rmtree(dest_app)

    # 1. Prefer kernel read-only HFS+ mount on Linux (100% symlink & permission fidelity).
    #    Use sudo cp -a + chown so macOS UID 501 / mode 0600 files are readable by the runner.
    mnt = work / "mnt"
    mnt.mkdir(parents=True, exist_ok=True)
    m = subprocess.run(["sudo", "mount", "-o", "loop,ro", "-t", "hfsplus", str(raw_hfs), str(mnt)],
                       capture_output=True, text=True)
    if m.returncode == 0:
        try:
            _run(["sudo", "cp", "-a", str(mnt / "FreeCAD.app"), str(dest_app)])
            _run(["sudo", "chown", "-R", f"{os.getuid()}:{os.getgid()}", str(dest_app)])
            _run(["find", str(dest_app), "!", "-type", "l", "-exec", "chmod", "u+r", "{}", "+"])
            print("  extracted FreeCAD.app via loop hfsplus mount", flush=True)
            return
        finally:
            subprocess.run(["sudo", "umount", str(mnt)], check=False)

    # 2. Fallback: 7z (pure userspace HFS+ extraction for unprivileged environments)
    sevenz = shutil.which("7z") or shutil.which("7zz")
    if sevenz:
        ext_dir = work / "ext7z"
        if ext_dir.exists():
            shutil.rmtree(ext_dir)
        ext_dir.mkdir(parents=True)
        r = subprocess.run([sevenz, "x", "-y", str(raw_hfs), f"-o{ext_dir}"], capture_output=True, text=True)
        candidates = list(ext_dir.glob("FreeCAD.app")) + list(ext_dir.glob("*/FreeCAD.app"))
        if r.returncode == 0 and candidates:
            shutil.move(str(candidates[0]), str(dest_app))
            shutil.rmtree(ext_dir, ignore_errors=True)
            print(f"  extracted FreeCAD.app via {Path(sevenz).name}", flush=True)
            return
        shutil.rmtree(ext_dir, ignore_errors=True)

    # 3. Fallback: libdmg-hfsplus extractall
    _run([hfs_tool, raw_hfs, "extractall", "/FreeCAD.app", dest_app], stdout=subprocess.DEVNULL)
    print("  extracted FreeCAD.app via hfsplus extractall", flush=True)


def _dir_size_no_symlinks(path: Path) -> int:
    total = 0
    for root, _dirs, files in os.walk(path, followlinks=False):
        for fn in files:
            p = Path(root) / fn
            if not p.is_symlink():
                total += p.stat().st_size
    return total


def build_macos_dmg(arch: str, out_dir: Path, tools_dir: Path, work_dir: Path | None = None) -> Path:
    tools_file = tools_dir.resolve() / "tools.json"
    if not tools_file.is_file():
        tools = bootstrap(tools_dir, need_dmg=True)
    else:
        tools = json.loads(tools_file.read_text(encoding="utf-8"))

    version = subprocess.run(
        [sys.executable, str(ROOT / "packaging" / "bundle.py"), "version"],
        check=True, capture_output=True, text=True,
    ).stdout.strip()
    fc_pins = json.loads((ROOT / "packaging" / "freecad.json").read_text(encoding="utf-8"))
    fc_version = fc_pins["version"]
    asset_name = fc_pins["assets"][f"macos-{arch}"]["name"]

    work = (work_dir or (ROOT / "build" / f"release-macos-{arch}")).resolve()
    work.mkdir(parents=True, exist_ok=True)
    out_dir = out_dir.resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    # 1. Fetch pinned upstream FreeCAD .dmg
    dl_dir = work / "dl"
    _run([sys.executable, str(ROOT / "packaging" / "bundle.py"), "fetch", f"macos-{arch}", dl_dir])
    upstream_dmg = dl_dir / asset_name
    if not upstream_dmg.is_file():
        raise SystemExit(f"Pinned FreeCAD asset {upstream_dmg} missing after fetch")

    # 2. Extract FreeCAD.app into stage/NX-Style.app/Contents/Resources/FreeCAD.app
    stage = work / "stage"
    if stage.exists():
        shutil.rmtree(stage)
    app = stage / "NX-Style.app"
    (app / "Contents" / "MacOS").mkdir(parents=True)
    (app / "Contents" / "Resources").mkdir(parents=True)

    dmg_tool, hfs_tool = Path(tools["dmg"]), Path(tools["hfsplus"])
    fc_app = app / "Contents" / "Resources" / "FreeCAD.app"
    _extract_freecad_app(upstream_dmg, fc_app, work, dmg_tool, hfs_tool)

    # Verify extracted freecadcmd matches target arch
    fc_cmd = fc_app / "Contents" / "Resources" / "bin" / "freecadcmd"
    fc_archs = check_macos.macho_archs(fc_cmd)
    if arch not in fc_archs:
        raise SystemExit(f"Extracted freecadcmd has arches {fc_archs}, expected {arch}")

    # 3. Read LSMinimumSystemVersion from FreeCAD.app/Contents/Info.plist
    fc_plist = plistlib.loads((fc_app / "Contents" / "Info.plist").read_bytes())
    minos = str(fc_plist.get("LSMinimumSystemVersion") or "11.0")

    # 4. Cross-compile native Mach-O launcher (arm64 or x86_64) via Zig
    launcher_bin = app / "Contents" / "MacOS" / "NX-Style"
    zig_target = f"{ZIG_ARCH[arch]}-macos.{minos}"
    print(f"==> Compiling native Mach-O launcher ({zig_target})", flush=True)
    zig_env = dict(os.environ, ZIG_GLOBAL_CACHE_DIR=str(work / "zig-cache"), ZIG_LOCAL_CACHE_DIR=str(work / "zig-cache"))
    _run(
        [
            tools["zig"], "cc", "-target", zig_target, "-Os", "-s",
            "-Wl,-headerpad_max_install_names",
            HERE / "launcher.c", "-o", launcher_bin,
        ],
        env=zig_env,
    )
    launcher_bin.chmod(0o755)
    probs = check_macos.audit_monolithic(launcher_bin, arch)
    if probs:
        raise SystemExit("Launcher Mach-O audit failed:\n  " + "\n  ".join(probs))

    # 5. Write Info.plist, PkgInfo, icon, and stage NX-Style
    plist_text = (HERE / "Info.plist").read_text(encoding="utf-8")
    plist_text = (
        plist_text.replace("@VERSION@", version)
        .replace("@FREECAD@", fc_version)
        .replace("@MINOS@", minos)
    )
    plistlib.loads(plist_text.encode("utf-8"))  # validate well-formed XML plist
    (app / "Contents" / "Info.plist").write_text(plist_text, encoding="utf-8", newline="\n")
    (app / "Contents" / "PkgInfo").write_bytes(b"APPL????")
    shutil.copyfile(ROOT / "packaging" / "icons" / "nxstyle.icns", app / "Contents" / "Resources" / "nxstyle.icns")
    _run([sys.executable, str(ROOT / "packaging" / "bundle.py"), "stage", app / "Contents" / "Resources" / "nxstyle"])

    # 6. Ad-hoc sign the outer NX-Style.app only (FreeCAD.app inside keeps its own signature)
    print("==> Ad-hoc signing NX-Style.app with rcodesign", flush=True)
    _run([tools["rcodesign"], "sign", "--exclude", "**", app])

    # 7. Pack compressed UDIF .dmg using mkfs.hfsplus + libdmg-hfsplus
    out_dmg = out_dir / f"NX-Style-{version}-macos-{arch}.dmg"
    out_dmg.unlink(missing_ok=True)
    raw_out = work / "staged.hfs"
    raw_out.unlink(missing_ok=True)

    payload_bytes = _dir_size_no_symlinks(stage)
    img_bytes = int(payload_bytes * 1.35) + 64 * 1024 * 1024
    print(f"==> Building HFS+ image ({img_bytes // (1024 * 1024)} MiB) -> {out_dmg.name}", flush=True)
    with raw_out.open("wb") as fh:
        fh.truncate(img_bytes)

    mkfs = tools.get("mkfs_hfsplus") or shutil.which("mkfs.hfsplus") or shutil.which("mkfs.hfsplus", path="/usr/sbin:/sbin")
    _run([mkfs, "-v", f"NX-Style {version}", raw_out], stdout=subprocess.DEVNULL)
    _run([hfs_tool, "--symlinks", "clone_link", raw_out, "addall", stage], stdout=subprocess.DEVNULL)
    _run([hfs_tool, raw_out, "symlink", "/Applications", "/Applications"], stdout=subprocess.DEVNULL)
    _run([hfs_tool, raw_out, "add", ROOT / "packaging" / "icons" / "nxstyle.icns", "/.VolumeIcon.icns"], stdout=subprocess.DEVNULL)
    _run([hfs_tool, raw_out, "attr", "/", "C"], stdout=subprocess.DEVNULL)
    _run([dmg_tool, "build", raw_out, out_dmg], stdout=subprocess.DEVNULL)

    raw_out.unlink(missing_ok=True)
    print(f"==> Built {out_dmg} ({out_dmg.stat().st_size:,} bytes)", flush=True)
    return out_dmg


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Build macOS .dmg bundles on Linux without a Mac")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_boot = sub.add_parser("bootstrap")
    p_boot.add_argument("--tools-dir", type=Path, default=ROOT / ".macos-tools")

    p_build = sub.add_parser("build")
    p_build.add_argument("arch", choices=("arm64", "x86_64"))
    p_build.add_argument("out", type=Path)
    p_build.add_argument("--tools-dir", type=Path, default=ROOT / ".macos-tools")
    p_build.add_argument("--work", type=Path, default=None)

    args = ap.parse_args(argv)
    if args.cmd == "bootstrap":
        bootstrap(args.tools_dir, need_dmg=True)
        return 0
    if args.cmd == "build":
        build_macos_dmg(args.arch, args.out, args.tools_dir, args.work)
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(main())
