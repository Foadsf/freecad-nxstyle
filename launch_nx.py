#!/usr/bin/env python3
# SPDX-License-Identifier: LGPL-2.1-or-later
"""Start an unmodified FreeCAD with an NX-style user interface.

The launcher never touches your normal FreeCAD settings. It gives FreeCAD a
private profile (user.cfg, Mod, Macro, temp) through FreeCAD's own
FREECAD_USER_HOME / FREECAD_USER_DATA / FREECAD_USER_TEMP environment
variables and loads the NXStyle module from this folder with ``-M``.

Usage:
    python launch_nx.py [files...]
    python launch_nx.py --list                 # show FreeCAD installs found
    python launch_nx.py --freecad PATH         # pick a specific FreeCAD
    python launch_nx.py --reset-profile        # start from a clean NX profile
    python launch_nx.py --smoke-test OUTDIR    # self-test in a throwaway profile
    python launch_nx.py --run SCRIPT           # run a script in FreeCAD with NX-Style, bounded

Only the Python standard library is used, so any Python 3.8+ (including the
one bundled with FreeCAD) can run it.
"""

from __future__ import annotations

import argparse
import ast
import contextlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path

HERE = Path(__file__).resolve().parent
MODULE_DIR = HERE / "NXStyle"
APP_ID = "FreeCAD-NXStyle"
VERSION_RE = re.compile(r"FreeCAD\s+(\d+)\.(\d+)(?:\.(\d+))?(?:\s*-?RC(\d+))?", re.I)
PROTECTED_ENV = {"FREECAD_USER_HOME", "FREECAD_USER_DATA", "FREECAD_USER_TEMP", "NXSTYLE_PROFILE"}
PROFILE_MARKER = ".nxstyle-profile"


# --------------------------------------------------------------------------
# FreeCAD discovery
# --------------------------------------------------------------------------
class Install:
    def __init__(self, exe: Path, version: tuple[int, int, int] | None, rc: int | None = None):
        self.exe = exe
        self.version = version
        self.rc = rc          # release-candidate number, None for a release (or unknown)

    @property
    def version_str(self) -> str:
        if not self.version:
            return "unknown"
        return ".".join(map(str, self.version)) + (f"RC{self.rc}" if self.rc else "")

    @property
    def sort_key(self):
        # a release candidate sorts before its release, after any older version
        return (self.version or (0, 0, 0), self.rc if self.rc is not None else 1 << 30)

    def __repr__(self) -> str:  # pragma: no cover - debug aid
        return f"Install({self.exe}, {self.version_str})"


def _exe_names() -> list[str]:
    if os.name == "nt":
        return ["freecad.exe", "FreeCAD.exe"]
    return ["FreeCAD", "freecad"]


def _console_exe(gui_exe: Path) -> Path | None:
    """freecadcmd sits next to the GUI binary; it prints --version reliably. In a macOS bundle the GUI binary is
    FreeCAD.app/Contents/MacOS/FreeCAD and freecadcmd is in Contents/Resources/bin."""
    for folder in (gui_exe.parent, gui_exe.parent.parent / "Resources" / "bin"):
        for name in ("freecadcmd.exe", "FreeCADCmd.exe", "freecadcmd", "FreeCADCmd"):
            cand = folder / name
            if cand.is_file():
                return cand
    return None


def _version_command(gui_exe: Path) -> list[str] | None:
    """The command that prints the version, or None when only the GUI binary is at hand.

    On Linux the GUI binary answers --version with a message box and waits for
    OK, so it is never asked. An AppImage runs its bundled freecadcmd when that
    is the first argument (AppRun starts usr/bin/<arg1> if it exists).
    """
    if gui_exe.suffix.lower() == ".appimage":
        return [str(gui_exe), "freecadcmd", "--version"]
    console = _console_exe(gui_exe)
    if console:
        return [str(console), "--version"]
    if os.name == "nt":
        return [str(gui_exe), "--version"]
    return None


def version_from_output(text: str) -> tuple[int, int, int] | None:
    """The version freecadcmd --version prints: "FreeCAD 1.1.4 Revision: ...", a release candidate
    "FreeCAD 26.3.0RC2 Revision: ..." (FreeCAD's numbering after 1.1) or "FreeCAD 26.3 RC2"."""
    m = VERSION_RE.search(text)
    return (int(m.group(1)), int(m.group(2)), int(m.group(3) or 0)) if m else None


def _rc_from_output(text: str) -> int | None:
    m = VERSION_RE.search(text)
    return int(m.group(4)) if m and m.group(4) else None


def version_from_path(gui_exe: Path) -> tuple[int, int, int] | None:
    """A version embedded in the file name ("FreeCAD_1.1.4-Linux-x86_64.AppImage",
    "FreeCAD_26.3.0-RC2-Linux-x86_64.AppImage") or the install folder's name ("FreeCAD 1.0", "FreeCAD 26.3")."""
    # anchored to a FreeCAD-ish name: an unrelated folder ("~/projects/2.5/bin/freecad") is no version
    pat = r"[Ff]ree[Cc][Aa][Dd][ _-]?(\d+)\.(\d+)(?:\.(\d+))?(?:[ _-]?RC(\d+))?"
    m = re.search(pat, gui_exe.name, re.I)
    if not m:
        for parent in list(gui_exe.parents)[:4]:
            m = re.search(pat, parent.name, re.I)
            if m:
                break
    return (int(m.group(1)), int(m.group(2)), int(m.group(3) or 0)) if m else None


def _rc_from_path(gui_exe: Path) -> int | None:
    pat = r"[Ff]ree[Cc][Aa][Dd][ _-]?\d+\.\d+(?:\.\d+)?(?:[ _-]?RC(\d+))?"
    for name in [gui_exe.name] + [p.name for p in list(gui_exe.parents)[:4]]:
        m = re.search(pat, name, re.I)
        if m:
            return int(m.group(1)) if m.group(1) else None
    return None


def probe_version(gui_exe: Path) -> tuple[int, int, int] | None:
    return _probe_version_rc(gui_exe)[0]


def _probe_version_rc(gui_exe: Path) -> tuple[tuple[int, int, int] | None, int | None]:
    cmd = _version_command(gui_exe)
    if cmd:
        try:
            out = subprocess.run(cmd, capture_output=True, text=True, timeout=15, env=_clean_env())
            found = version_from_output(out.stdout + out.stderr)
            if found:
                return found, _rc_from_output(out.stdout + out.stderr)
        except (OSError, subprocess.SubprocessError):
            pass
    return version_from_path(gui_exe), _rc_from_path(gui_exe)


def _clean_env() -> dict:
    env = dict(os.environ)
    for key in [k for k in env if k.upper() in PROTECTED_ENV]:
        del env[key]
    return env


def _windows_registry_dirs() -> list[Path]:
    dirs: list[Path] = []
    try:
        import winreg
    except ImportError:
        return dirs
    roots = [
        (winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Uninstall"),
        (winreg.HKEY_LOCAL_MACHINE, r"Software\Microsoft\Windows\CurrentVersion\Uninstall"),
        (winreg.HKEY_LOCAL_MACHINE, r"Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"),
    ]
    for hive, path in roots:
        try:
            key = winreg.OpenKey(hive, path)
        except OSError:
            continue
        with key:
            for i in range(winreg.QueryInfoKey(key)[0]):
                try:
                    sub = winreg.OpenKey(key, winreg.EnumKey(key, i))
                    with sub:
                        name = winreg.QueryValueEx(sub, "DisplayName")[0]
                        if "freecad" not in str(name).lower():
                            continue
                        loc = winreg.QueryValueEx(sub, "InstallLocation")[0]
                        if loc:
                            dirs.append(Path(os.path.expandvars(str(loc).strip().strip('"'))))
                except OSError:
                    continue
    return dirs


def candidate_executables() -> list[Path]:
    found: list[Path] = []

    def add(p: Path) -> None:
        try:
            p = p.resolve()
        except OSError:
            return
        if p.is_file() and p not in found:
            found.append(p)

    env_exe = os.environ.get("FREECAD_EXE")
    if env_exe:
        if Path(env_exe).is_file():
            add(Path(env_exe))
        else:
            print(f"warning: FREECAD_EXE={env_exe} is not a file; ignoring it", file=sys.stderr)

    for name in _exe_names():
        hit = shutil.which(name)
        if hit:
            add(Path(hit))

    if os.name == "nt":
        roots = [
            os.environ.get("LOCALAPPDATA", "") + r"\Programs",
            os.environ.get("ProgramFiles", r"C:\Program Files"),
            os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"),
            os.path.expanduser(r"~\scoop\apps"),
            r"C:\ProgramData\chocolatey\lib",
        ]
        bases = [Path(r) for r in roots if r]
        bases += _windows_registry_dirs()
        for base in bases:
            if not base.is_dir():
                continue
            for d in [base, *base.glob("[Ff]ree[Cc][Aa][Dd]*")]:
                for sub in ("bin", "current/bin", "tools/bin", ""):
                    for exe in _exe_names():
                        add(d / sub / exe)
                # chocolatey portable keeps FreeCAD one folder deeper
                for exe in d.glob("tools/*/bin/freecad.exe"):
                    add(exe)
    elif sys.platform == "darwin":
        for app in Path("/Applications").glob("FreeCAD*.app"):
            add(app / "Contents/MacOS/FreeCAD")
        for app in Path.home().joinpath("Applications").glob("FreeCAD*.app"):
            add(app / "Contents/MacOS/FreeCAD")
    else:
        for p in ("/usr/bin/freecad", "/usr/local/bin/freecad", "/usr/bin/FreeCAD",
                  "/snap/bin/freecad"):
            add(Path(p))
        for img in Path.home().glob("FreeCAD*.AppImage"):
            add(img)
        for img in Path.home().glob("*/FreeCAD*.AppImage"):
            add(img)
    return found


def discover(probe: bool = True) -> list[Install]:
    """The FreeCAD installs found, newest first. probe=False runs nothing (for --list/--dry-run):
    versions then come from file/folder names only and may be unknown."""
    exes = candidate_executables()
    if probe and len(exes) > 1:
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=min(8, len(exes))) as pool:
            versions = list(pool.map(_probe_version_rc, exes))
    elif probe:
        versions = [_probe_version_rc(e) for e in exes]
    else:
        versions = [(version_from_path(e), _rc_from_path(e)) for e in exes]
    installs = [Install(exe, ver, rc) for exe, (ver, rc) in zip(exes, versions)]
    installs.sort(key=lambda i: i.sort_key, reverse=True)
    return installs


# --------------------------------------------------------------------------
# Private profile
# --------------------------------------------------------------------------
def _abs_env(name: str, default: Path) -> Path:
    """An environment folder, or default when it is unset or relative (the XDG spec says a relative
    XDG_* value must be ignored; a relative APPDATA/LOCALAPPDATA would resolve against the cwd)."""
    value = os.environ.get(name, "")
    return Path(value).expanduser() if value and Path(value).expanduser().is_absolute() else default


def default_profile_root() -> Path:
    if os.name == "nt":
        return _abs_env("LOCALAPPDATA", Path.home() / "AppData/Local") / APP_ID
    if sys.platform == "darwin":
        return Path.home() / "Library/Application Support" / APP_ID
    return _abs_env("XDG_DATA_HOME", Path.home() / ".local/share") / APP_ID.lower()


def vanilla_dirs() -> list[Path]:
    """Directories a normal FreeCAD uses; the NX profile must stay out of them."""
    dirs = []
    if os.name == "nt":
        dirs.append(_abs_env("APPDATA", Path.home() / "AppData/Roaming") / "FreeCAD")
        dirs.append(_abs_env("LOCALAPPDATA", Path.home() / "AppData/Local") / "FreeCAD")
    elif sys.platform == "darwin":
        dirs.append(Path.home() / "Library/Application Support/FreeCAD")
        dirs.append(Path.home() / "Library/Preferences/FreeCAD")
    else:
        # the same bases normal_profile() uses, plus the legacy folders
        dirs += [Path.home() / ".FreeCAD", Path.home() / ".config/FreeCAD",
                 Path.home() / ".local/share/FreeCAD",
                 _abs_env("XDG_CONFIG_HOME", Path.home() / ".config") / "FreeCAD",
                 _abs_env("XDG_DATA_HOME", Path.home() / ".local/share") / "FreeCAD"]
    out = []
    for d in dirs:
        r = d.resolve()
        if r not in out:
            out.append(r)
    return out


def _is_within(child: Path, parent: Path) -> bool:
    # Windows and (usually) macOS filesystems are case-insensitive: compare case-folded there, so a
    # differently-cased spelling of the vanilla folder cannot slip past the refusal
    fold = os.name == "nt" or sys.platform == "darwin"
    c = child.resolve().parts
    p = Path(parent).resolve().parts
    if fold:
        c = tuple(x.casefold() for x in c)
        p = tuple(x.casefold() for x in p)
    return len(c) >= len(p) and c[:len(p)] == p


def _atomic_write(path: Path, data: bytes) -> None:
    """Write via a temp file in the same folder + os.replace, so a crash or a concurrent reader
    never sees a truncated file. A symlinked target is refused, never written through."""
    if path.is_symlink():
        raise SystemExit(f"Refusing to write through the symlink {path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


@contextlib.contextmanager
def _profile_lock(profile: Path, blocking: bool = True):
    """An advisory lock file in the profile, held around seed/import/reset so concurrent starts
    do not write user.cfg over each other. Yields False when blocking=False and it is held."""
    profile.mkdir(parents=True, exist_ok=True)
    handle = open(profile / ".nxstyle.lock", "a+b")
    locked = False
    try:
        if os.name == "nt":
            import msvcrt
            while True:
                try:
                    handle.seek(0)
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK if not blocking else msvcrt.LK_LOCK, 1)
                    locked = True
                    break
                except OSError:
                    if not blocking:
                        break
                    time.sleep(0.1)
        else:
            import fcntl
            try:
                fcntl.flock(handle, fcntl.LOCK_EX if blocking else fcntl.LOCK_EX | fcntl.LOCK_NB)
                locked = True
            except OSError:
                locked = False
        yield locked
    finally:
        if locked:
            with contextlib.suppress(Exception):
                if os.name == "nt":
                    import msvcrt
                    handle.seek(0)
                    msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(handle, fcntl.LOCK_UN)
        handle.close()


def _looks_like_profile(profile: Path) -> bool:
    return ((profile / PROFILE_MARKER).is_file() or (profile / "config" / "user.cfg").is_file()
            or (profile / "config" / "nxstyle.json").is_file() or (profile / "nxstyle.json").is_file())


def prepare_profile(profile: Path, reset: bool = False) -> dict[str, Path]:
    profile = profile.resolve()
    for vd in vanilla_dirs():
        if _is_within(profile, vd) or _is_within(vd, profile):
            raise SystemExit(f"Refusing to use {profile}: it overlaps the normal FreeCAD folder {vd}")
    home, here = Path.home().resolve(), HERE.resolve()
    if profile.parent == profile or profile in (home, here):
        raise SystemExit(f"Refusing to use {profile} as the NX profile: it is not a profile folder")
    if reset and profile.exists():
        # --reset-profile deletes recursively: only a folder that is empty or recognisably an NX
        # profile may go, never an arbitrary directory a typo named, and never an ancestor of
        # the home folder or of this checkout
        if not profile.is_dir():
            raise SystemExit(f"Refusing to reset {profile}: it is not a folder")
        if _is_within(home, profile) or _is_within(here, profile):
            raise SystemExit(f"Refusing to reset {profile}: it contains the home folder or NX-Style itself")
        if any(profile.iterdir()) and not _looks_like_profile(profile):
            raise SystemExit(f"Refusing to reset {profile}: it does not look like an NX-Style profile "
                             f"(no {PROFILE_MARKER} or config/user.cfg), so nothing was deleted")
        with _profile_lock(profile, blocking=False) as locked:
            if not locked:
                raise SystemExit(f"Refusing to reset {profile}: another NX-Style start is using it")
        shutil.rmtree(profile)
    paths = {
        "home": profile / "config",   # user.cfg / system.cfg
        "data": profile / "data",     # Mod, Macro, preference packs, ...
        "temp": profile / "temp",
    }
    # FreeCAD ignores these variables unless the directories already exist.
    try:
        for p in paths.values():
            p.mkdir(parents=True, exist_ok=True)
        (paths["data"] / "Mod").mkdir(exist_ok=True)
    except OSError as e:
        raise SystemExit(f"Cannot create the NX profile folders in {profile}: {e}") from None
    # a profile sub-folder that is a symlink/junction out of the profile (into the normal
    # FreeCAD profile, say) would break the isolation the overlap check above promises
    for name, p in list(paths.items()) + [("Mod", paths["data"] / "Mod")]:
        resolved = p.resolve()
        if not _is_within(resolved, profile):
            raise SystemExit(f"Refusing to use {profile}: its {name} folder {p} resolves to {resolved}, "
                             "outside the NX profile")
        for vd in vanilla_dirs():
            if _is_within(resolved, vd) or _is_within(vd, resolved):
                raise SystemExit(f"Refusing to use {profile}: its {name} folder overlaps the normal "
                                 f"FreeCAD folder {vd}")
    marker = profile / PROFILE_MARKER
    if not marker.is_file() and not marker.is_symlink():
        with contextlib.suppress(OSError):
            marker.write_text("NX-Style profile; --reset-profile may delete this folder.\n", encoding="utf-8")
    return paths


def seed_user_cfg(paths: dict[str, Path], version: tuple[int, int, int] | None) -> bool:
    """Give a brand-new NX profile the few settings FreeCAD reads before any
    add-on runs: the light stylesheet, no first-run wizard, and no panels in
    overlays (FreeCAD 1.1 puts the Tasks panel in one). Also NX's defaults
    that stay the user's choice afterwards: no view cube. Never touches an
    existing user.cfg. Returns True if it wrote one."""
    cfg = paths["home"] / "user.cfg"
    if cfg.is_symlink():
        raise SystemExit(f"Refusing to use {cfg}: it is a symlink, so FreeCAD would write outside the NX profile")
    if cfg.exists():
        return False
    import xml.etree.ElementTree as ET

    root = ET.Element("FCParameters")
    top = ET.SubElement(root, "FCParamGroup", Name="Root")

    def group(parent, *names):
        for n in names:
            found = next((g for g in parent.findall("FCParamGroup") if g.get("Name") == n), None)
            parent = found if found is not None else ET.SubElement(parent, "FCParamGroup", Name=n)
        return parent

    v11 = bool(version and version >= (1, 1, 0))
    main = group(top, "BaseApp", "Preferences", "MainWindow")
    ET.SubElement(main, "FCText", Name="StyleSheet").text = "FreeCAD.qss" if v11 else "FreeCAD Light.qss"
    if v11:
        ET.SubElement(main, "FCText", Name="Theme").text = "FreeCAD Light"
    start = group(top, "BaseApp", "Preferences", "Mod", "Start")
    ET.SubElement(start, "FCBool", Name="FirstStart2024", Value="0")
    general = group(top, "BaseApp", "Preferences", "General")
    ET.SubElement(general, "FCText", Name="AutoloadModule").text = "PartDesignWorkbench"
    view = group(top, "BaseApp", "Preferences", "View")
    ET.SubElement(view, "FCBool", Name="ShowNaviCube", Value="0")
    for side in ("OverlayLeft", "OverlayRight", "OverlayTop", "OverlayBottom"):
        ET.SubElement(group(top, "BaseApp", "MainWindow", "DockWindows", side), "FCText", Name="Widgets")
    import io
    buf = io.BytesIO()
    ET.ElementTree(root).write(buf, encoding="UTF-8", xml_declaration=True)
    with _profile_lock(paths["home"].parent):
        if cfg.exists():            # a concurrent start seeded it while we waited
            return False
        _atomic_write(cfg, buf.getvalue())
    return True


def build_env(paths: dict[str, Path], extra: dict | None = None) -> dict:
    env = _clean_env()
    env["FREECAD_USER_HOME"] = str(paths["home"])
    env["FREECAD_USER_DATA"] = str(paths["data"])
    env["FREECAD_USER_TEMP"] = str(paths["temp"])
    env["NXSTYLE_PROFILE"] = str(paths["home"].parent)
    if extra:
        for k, v in extra.items():
            if str(k).upper() in PROTECTED_ENV:
                continue            # --env must not defeat the private profile
            # drop a differently-cased duplicate (Windows environment names are case-insensitive)
            for old in [e for e in env if e.upper() == str(k).upper() and e != k]:
                del env[old]
            env[str(k)] = str(v)
    return env


def build_command(install: Install, files: list[str], passthrough: list[str],
                  modules: tuple[Path, ...] = ()) -> list[str]:
    extra = [arg for m in modules for arg in ("-M", str(m))]
    return [str(install.exe), "-M", str(MODULE_DIR), *extra, *passthrough, *files]


# --------------------------------------------------------------------------
# The user's normal FreeCAD profile: preferences brought into the NX profile on request. Only ever read.
# --------------------------------------------------------------------------
VIEW_GROUP = ("BaseApp", "Preferences", "View")
# group -> [(parameter group path under Root, parameter names, or None for the whole group)]
IMPORT_GROUPS = {
    # File › Preferences › Display › Navigation, minus the view cube
    "navigation": [(VIEW_GROUP, ["NavigationStyle", "OrbitStyle", "RotationMode", "ZoomAtCursor", "InvertZoom",
                                 "ZoomStep", "DragAtCursor", "UseNavigationAnimations", "AnimationDuration",
                                 "UseAutoRotation", "UseSpinningAnimations", "DisableTouchTilt", "ShowRotationCenter",
                                 "RotationCenterSize", "RotationCenterColor"])],
    # the Navigation Cube: shown or not, and how it looks
    "view_cube": [(VIEW_GROUP, ["ShowNaviCube"]), (("BaseApp", "Preferences", "NaviCube"), None)],
    # the macro commands of Tools › Customize › Macros (merged, see import_preferences); the macro files are copied
    # into the NX profile's own Macro folder, never shared, so NX-Style never writes into the normal profile
    "macros": [(("BaseApp", "Macro", "Macros"), None)],
}
MACRO_SUFFIXES = (".fcmacro", ".py")      # what FreeCAD's Macros dialog lists
DEFAULT_IMPORT = ["navigation"]
IMPORTED_FILE = "nxstyle.imported.json"


def normal_profile(version: tuple[int, int, int] | None) -> dict[str, Path] | None:
    """The normal FreeCAD profile of this FreeCAD version: {"config": folder of user.cfg, "data": folder of Mod}, or
    None if there is none. FreeCAD 1.1 keeps one per version in a v<major>-<minor> subfolder (v1-1); the newest one
    not newer than this FreeCAD is taken, else the unversioned folder that FreeCAD 1.0 and older use."""
    if os.name == "nt":
        base = _abs_env("APPDATA", Path.home() / "AppData/Roaming") / "FreeCAD"
        bases = {"config": base, "data": base}
    elif sys.platform == "darwin":
        base = Path.home() / "Library/Application Support/FreeCAD"
        bases = {"config": base, "data": base}
    else:
        bases = {"config": _abs_env("XDG_CONFIG_HOME", Path.home() / ".config") / "FreeCAD",
                 "data": _abs_env("XDG_DATA_HOME", Path.home() / ".local/share") / "FreeCAD"}

    def pick(base: Path) -> Path:
        found = []
        if base.is_dir():
            for d in base.iterdir():
                m = re.fullmatch(r"v(\d+)-(\d+)", d.name)
                if m and d.is_dir():
                    v = (int(m.group(1)), int(m.group(2)))
                    if version is None or v <= tuple(version[:2]):
                        found.append((v, d))
        return max(found)[1] if found else base

    out = {k: pick(b) for k, b in bases.items()}
    return out if (out["config"] / "user.cfg").is_file() or (out["data"] / "Mod").is_dir() else None


def _param_group(root, path: tuple[str, ...], create: bool = False):
    """The FCParamGroup at Root/<path> of a parsed user.cfg, made when create is set; None when missing."""
    import xml.etree.ElementTree as ET

    node = next((g for g in root.findall("FCParamGroup") if g.get("Name") == "Root"), None)
    if node is None:
        if not create:
            return None
        node = ET.SubElement(root, "FCParamGroup", Name="Root")
    for name in path:
        found = next((g for g in node.findall("FCParamGroup") if g.get("Name") == name), None)
        if found is None:
            if not create:
                return None
            found = ET.SubElement(node, "FCParamGroup", Name=name)
        node = found
    return node


def _param_value(el):
    """A parameter element's value as Python: FCText -> str, FCBool -> bool, FCInt/FCUInt -> int, FCFloat -> float."""
    kind = el.tag[2:]
    if kind == "Text":
        return el.text or ""
    raw = el.get("Value", "")
    try:
        return raw == "1" if kind == "Bool" else float(raw) if kind == "Float" else int(raw)
    except ValueError:
        return raw


def import_groups(choice) -> list[str]:
    """The groups an --import-preferences value or an "import_preferences" setting names: a list or a comma list,
    true = the default (navigation), "all" = every group. Raises ValueError on an unknown group."""
    if choice is True:
        return list(DEFAULT_IMPORT)
    if not choice:
        return []
    if isinstance(choice, str):
        items = choice.split(",")
    elif isinstance(choice, (list, tuple)) and all(isinstance(x, str) for x in choice):
        items = list(choice)
    else:
        raise ValueError(f"import_preferences must be true, a group name, or a list of group names, not {choice!r}")
    names = [x.strip() for x in items if x.strip()]
    if "all" in names:
        return list(IMPORT_GROUPS)
    unknown = [n for n in names if n not in IMPORT_GROUPS]
    if unknown:
        raise ValueError(f"unknown preference group(s) {unknown}; choose from {sorted(IMPORT_GROUPS)} or 'all'")
    return list(dict.fromkeys(names))


def normal_macro_dir(src_root, normal_data: Path | None) -> Path | None:
    """The normal profile's macro folder: its MacroPath preference, else <data>/Macro (FreeCAD's default)."""
    group = _param_group(src_root, ("BaseApp", "Preferences", "Macro"))
    el = next((e for e in group if e.tag == "FCText" and e.get("Name") == "MacroPath"), None) \
        if group is not None else None
    if el is not None and (el.text or "").strip():
        folder = Path(el.text.strip()).expanduser()
        if not folder.is_absolute() and normal_data:
            folder = normal_data / folder     # relative to the profile it belongs to, not the cwd
        return folder
    return normal_data / "Macro" if normal_data else None


def copy_macros(source: Path | None, target: Path) -> dict:
    """Copy the macro files of the normal macro folder (only read) into the NX profile's. A file the NX profile
    already has is kept as it is, so a macro edited in NX-Style is never overwritten."""
    copied, kept = [], []
    if source is not None and source.is_dir() and not source.is_symlink():
        target.mkdir(parents=True, exist_ok=True)
        for f in sorted(source.rglob("*")):
            if f.is_symlink() or not (f.is_file() and f.suffix.lower() in MACRO_SUFFIXES):
                continue                      # never copy through a symlink, in or out
            if any(part.is_symlink() for part in f.parents if part != source and source in part.parents):
                continue
            rel = f.relative_to(source)
            dest = target / rel
            if os.path.lexists(dest):         # a dangling symlink counts: writing would leave the profile
                kept.append(rel.as_posix())
            else:
                dest.parent.mkdir(parents=True, exist_ok=True)
                if dest.parent.is_symlink() or not _is_within(dest.parent.resolve(), target.resolve()):
                    kept.append(rel.as_posix())
                    continue
                shutil.copy2(f, dest)
                copied.append(rel.as_posix())
    return {"from": str(source) if source else None, "to": str(target), "copied": copied, "kept": kept}


def import_preferences(source_cfg: Path, target_cfg: Path, groups: list[str], normal_data: Path | None = None,
                       macro_target: Path | None = None) -> dict:
    """Copy the parameters of these groups from the normal user.cfg (only read) into the NX profile's user.cfg.

    Single parameters replace the NX profile's; a whole group (the view cube's look) is replaced. Macro commands
    are merged: one from the normal profile whose script the NX profile does not have yet is added under the next
    free Std_Macro_<n>, so the NX profile's own macro commands stay and a second import adds nothing; their macro
    files are copied into macro_target (the NX profile's Macro folder), which stays NX-Style's macro folder.
    Returns the record that NX-Style reads (nxstyle.imported.json): what was copied, and the NX-Style settings it
    stands for ("navigation", "zoom_at_cursor", "invert_wheel_zoom"); nxstyle.json still overrides those.
    Raises ET.ParseError or OSError when the normal user.cfg cannot be read."""
    import copy
    import xml.etree.ElementTree as ET

    try:
        src = ET.parse(source_cfg).getroot()
    except (ET.ParseError, OSError) as e:
        raise ValueError(f"{source_cfg} (the normal profile's user.cfg) could not be read ({e})") from None
    if target_cfg.is_symlink():
        raise ValueError(f"{target_cfg} (the NX profile's user.cfg) is a symlink; refusing to write through it")
    try:
        parser = ET.XMLParser(target=ET.TreeBuilder(insert_comments=True, insert_pis=True))
        tree = ET.parse(target_cfg, parser=parser) if target_cfg.is_file() \
            else ET.ElementTree(ET.Element("FCParameters"))
    except (ET.ParseError, OSError) as e:
        raise ValueError(f"{target_cfg} (the NX profile's user.cfg) could not be read ({e})") from None
    dst = tree.getroot()
    copied: dict[str, dict] = {}
    changed = not target_cfg.is_file()
    for group in groups:
        for path, names in IMPORT_GROUPS[group]:
            sgroup = _param_group(src, path)
            if sgroup is None:
                continue
            key = "/".join(path)
            if path == ("BaseApp", "Macro", "Macros"):
                dgroup = _param_group(dst, path, create=True)
                have = {_macro_identity(g): g.get("Name") for g in dgroup.findall("FCParamGroup")}
                used = {g.get("Name") for g in dgroup.findall("FCParamGroup")}
                added, present = [], []
                for g in sgroup.findall("FCParamGroup"):
                    if _macro_identity(g) in have:
                        present.append({"command": have[_macro_identity(g)], "script": _script(g)})
                        continue
                    n = 0
                    while f"Std_Macro_{n}" in used:
                        n += 1
                    new = copy.deepcopy(g)
                    new.set("Name", f"Std_Macro_{n}")
                    dgroup.append(new)
                    used.add(new.get("Name"))
                    have[_macro_identity(g)] = new.get("Name")
                    changed = True
                    added.append({"command": new.get("Name"), "script": _script(g)})
                    present.append(added[-1])
                # "commands": every macro command of the normal profile, as the NX profile now has it
                copied[key] = {"added": added, "commands": present}
            elif names is None:
                parent = _param_group(dst, path[:-1], create=True)
                old = next((g for g in parent.findall("FCParamGroup") if g.get("Name") == path[-1]), None)
                if old is not None:
                    parent.remove(old)
                parent.append(copy.deepcopy(sgroup))
                changed = True
                copied[key] = {el.get("Name"): _param_value(el) for el in sgroup if el.tag != "FCParamGroup"}
            else:
                dgroup = _param_group(dst, path, create=True)
                for el in sgroup:
                    if el.tag == "FCParamGroup" or el.get("Name") not in names:
                        continue
                    for old in [o for o in dgroup if o.tag != "FCParamGroup" and o.get("Name") == el.get("Name")]:
                        dgroup.remove(old)
                    dgroup.append(copy.deepcopy(el))
                    changed = True
                    copied.setdefault(key, {})[el.get("Name")] = _param_value(el)
    if "macros" in groups and macro_target is not None:
        copied["macro files"] = copy_macros(normal_macro_dir(src, normal_data), macro_target)
        mgroup = _param_group(dst, ("BaseApp", "Preferences", "Macro"), create=True)
        if not any(e.get("Name") == "MacroPath" for e in mgroup if e.tag == "FCText"):
            ET.SubElement(mgroup, "FCText", Name="MacroPath").text = str(macro_target)
            changed = True
    if changed:                       # unchanged: leave the file (and its comments) exactly as it was
        import io
        buf = io.BytesIO()
        tree.write(buf, encoding="UTF-8", xml_declaration=True)
        _atomic_write(target_cfg, buf.getvalue())
    view = copied.get("/".join(VIEW_GROUP), {})
    settings = {}
    if "navigation" in groups:
        for param, setting in (("NavigationStyle", "navigation"), ("ZoomAtCursor", "zoom_at_cursor"),
                               ("InvertZoom", "invert_wheel_zoom")):
            if param in view:
                settings[setting] = view[param]
    return {"source": str(source_cfg), "groups": groups, "parameters": copied, "settings": settings}


def _macro_identity(group) -> tuple:
    """What makes two macro commands the same: the script, or (for a command with no Script) all
    its other fields, so distinct script-less commands do not collapse into one."""
    script = _script(group)
    if script:
        return ("script", script)
    return ("fields", tuple(sorted((e.tag, e.get("Name") or "", e.text or "") for e in group)))


def _script(group) -> str:
    """The script file of a macro command's parameter group."""
    el = next((e for e in group if e.tag == "FCText" and e.get("Name") == "Script"), None)
    return (el.text or "") if el is not None else ""


def bring_preferences(paths: dict[str, Path], groups: list[str], version: tuple[int, int, int] | None,
                      normal_dir: str | dict = "") -> str:
    """At each start: import these groups from the normal profile (normal_dir, else FreeCAD's usual folder) into
    the NX profile and write nxstyle.imported.json; with no group, remove that record, so NX-Style's own defaults
    decide again. Returns the start-up line."""
    record_path = paths["home"] / IMPORTED_FILE
    if not groups:
        if record_path.is_file() and not record_path.is_symlink():
            record_path.unlink()
        return "none imported (--import-preferences, or \"import_preferences\" in nxstyle.json, brings yours)"
    import xml.etree.ElementTree as ET

    normal = normal_dirs(version, normal_dir)
    source = normal["config"] / "user.cfg" if normal else None
    if source is None or not source.is_file() or _is_within(source, paths["home"].parent.resolve()):
        if record_path.is_file() and not record_path.is_symlink():
            record_path.unlink()
        return f"normal FreeCAD profile not found ({source or 'no user.cfg'}); nothing imported"
    macro_target, macro_note = nx_macro_dir(paths) if "macros" in groups else (None, "")
    try:
        with _profile_lock(paths["home"].parent):
            record = import_preferences(source, paths["home"] / "user.cfg", groups, normal["data"], macro_target)
    except (ET.ParseError, OSError, ValueError) as e:
        if record_path.is_file() and not record_path.is_symlink():
            record_path.unlink()
        return f"nothing imported: {e}"
    _atomic_write(record_path, json.dumps(record, indent=2).encode("utf-8"))
    return f"{', '.join(groups)} imported from {source} (only read){macro_note}"


def normal_dirs(version: tuple[int, int, int] | None, normal_dir="") -> dict[str, Path] | None:
    """{"config": folder of user.cfg, "data": folder of Mod and Macro} of the normal profile: "normal_profile" when
    set (one folder for both, as on Windows and macOS, or {"config": ..., "data": ...} for Linux's two), else
    FreeCAD's usual folders (normal_profile)."""
    if isinstance(normal_dir, dict):
        config = normal_dir.get("config") if isinstance(normal_dir.get("config"), str) else None
        data = normal_dir.get("data") if isinstance(normal_dir.get("data"), str) else None
        config, data = config or data, data or config
        return {"config": Path(config).expanduser(), "data": Path(data).expanduser()} if config else None
    if isinstance(normal_dir, str) and normal_dir:
        folder = Path(normal_dir).expanduser()
        return {"config": folder, "data": folder}
    return normal_profile(version)       # unset, or a wrong type in nxstyle.json: treated as unset


def nx_macro_dir(paths: dict[str, Path]) -> tuple[Path | None, str]:
    """Where imported macro files go: the NX profile's MacroPath when it lies inside the NX profile, else
    <profile>/data/Macro (import_preferences makes that its MacroPath when it has none). None, with a note, when
    the NX profile's MacroPath points outside it: nothing is copied there."""
    import xml.etree.ElementTree as ET

    default = paths["data"] / "Macro"
    if default.is_symlink() or (default.exists() and not _is_within(default.resolve(), paths["home"].parent.resolve())):
        return None, f"; macro files not copied: the NX profile's macro folder {default} resolves outside it"
    try:
        root = ET.parse(paths["home"] / "user.cfg").getroot()
    except (OSError, ET.ParseError):
        return default, ""
    group = _param_group(root, ("BaseApp", "Preferences", "Macro"))
    el = next((e for e in group if e.tag == "FCText" and e.get("Name") == "MacroPath"), None) \
        if group is not None else None
    if el is None or not (el.text or "").strip():
        return default, ""
    own = Path(el.text.strip()).expanduser()
    if not own.is_absolute():
        own = paths["home"].parent.resolve() / own
    if _is_within(own, paths["home"].parent.resolve()):
        return own, ""
    return None, f"; macro files not copied: the NX profile's macro folder is {own}, outside the NX profile"


# --------------------------------------------------------------------------
# The user's own add-ons from the normal profile's Mod folder, loaded with -M on request ("user_addons")
# --------------------------------------------------------------------------
VENDOR_DIR = HERE / "vendor"
# a file inside an add-on that says which bundled one it is, whatever its folder is called
BUNDLED_MARKERS = ("strata/__init__.py", "katydid/__init__.py", "SheetMetalCmd.py", "lasercut/join.py",
                   "freecad/nxt/init_gui.py", "freecad/DFM/init_gui.py", "nxstyle/__init__.py",
                   "NXStyle/nxstyle/__init__.py")


def package_name(folder: Path) -> str:
    """The <name> of an add-on's package.xml (the Addon Manager's metadata), or ""."""
    import xml.etree.ElementTree as ET

    try:
        root = ET.parse(folder / "package.xml").getroot()
    except (OSError, ET.ParseError):
        return ""
    el = next((c for c in root if c.tag == "name" or c.tag.endswith("}name")), None)
    return (el.text or "").strip() if el is not None else ""


def addon_identity(folder: Path) -> set[str]:
    """What tells two copies of one add-on apart from others: folder name, package name, bundled markers."""
    ids = {folder.name.lower()}
    name = package_name(folder)
    if name:
        ids.add(name.lower())
    ids |= {f"marker:{m}" for m in BUNDLED_MARKERS if (folder / m).is_file()}
    return ids


def is_freecad_module(folder: Path) -> bool:
    """A folder FreeCAD loads as a module: Init.py / InitGui.py, or a freecad.<name> namespace package."""
    if (folder / "Init.py").is_file() or (folder / "InitGui.py").is_file():
        return True
    ns = folder / "freecad"
    return ns.is_dir() and any((p / "__init__.py").is_file() or (p / "init_gui.py").is_file()
                               for p in ns.iterdir() if p.is_dir())


def find_user_addons(profile: Path, version: tuple[int, int, int] | None, enabled: bool,
                     normal_dir: str | dict = "") -> tuple[list[Path], str]:
    """The add-ons of the normal FreeCAD profile's Mod folder to load with -M, and the start-up line. Off unless
    asked for. Skipped: one bundled under vendor/ (it loads from there, or is off on purpose), one already in the
    NX profile's own Mod folder (FreeCAD loads that itself), one the Addon Manager disabled (ADDON_DISABLED), and a
    folder that is no FreeCAD module (a parts library, a preference pack)."""
    if not enabled:
        return [], "not loaded (--user-addons, or \"user_addons\": true in nxstyle.json, loads them)"
    normal = normal_dirs(version, normal_dir)
    mods = normal["data"] / "Mod" if normal else None
    if mods is None or not mods.is_dir():
        return [], f"none found ({mods or 'no normal FreeCAD profile'})"
    taken = set()
    for d in sorted(VENDOR_DIR.iterdir()) if VENDOR_DIR.is_dir() else []:
        if d.is_dir():
            taken |= addon_identity(d)
    own = profile / "data" / "Mod"
    for d in sorted(own.iterdir()) if own.is_dir() else []:
        if d.is_dir() and not (d / "ADDON_DISABLED").exists():
            taken |= addon_identity(d)
    load, skipped = [], []
    for d in sorted(mods.iterdir(), key=lambda p: p.name.lower()):
        if not d.is_dir():
            continue
        if (d / "ADDON_DISABLED").exists():
            skipped.append(f"{d.name} (disabled)")
        elif not is_freecad_module(d):
            skipped.append(f"{d.name} (not a module)")
        elif addon_identity(d) & taken:
            skipped.append(f"{d.name} (bundled or already in the NX profile)")
        else:
            load.append(d)
            taken |= addon_identity(d)
    why = f"{', '.join(d.name for d in load) or 'none'} from {mods}"
    return load, why + (f"; skipped {', '.join(skipped)}" if skipped else "")


# --------------------------------------------------------------------------
# Strata: data management next to NXStyle (the role Teamcenter plays next to NX)
# --------------------------------------------------------------------------
STRATA_DIR = HERE / "vendor" / "freecad-strata"     # git submodule of github.com/Foadsf/freecad-strata


def settings_file(profile: Path) -> Path:
    """The nxstyle.json NXStyle reads: config/nxstyle.json, or an older one in the profile's root when config/ has
    none (NXStyle before 2026-10-13 kept it there); config/nxstyle.json when there is neither."""
    own, legacy = profile / "config" / "nxstyle.json", profile / "nxstyle.json"
    return legacy if not own.is_file() and legacy.is_file() else own


def load_settings(profile: Path) -> tuple[dict, str | None]:
    """(settings, error) of the profile's nxstyle.json, as NXStyle reads it (nxstyle/config.py): {} and why when it
    cannot be used, {} and None when there is none. A UTF-8 byte order mark, which Windows editors may write, is
    allowed."""
    path = settings_file(profile)
    if not path.is_file():
        return {}, None
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as e:
        return {}, str(e)
    if not isinstance(data, dict):
        return {}, "not a JSON object ({...})"
    return data, None


def read_settings(profile: Path) -> dict:
    """The profile's nxstyle.json as NXStyle reads it; {} when there is none or it cannot be read."""
    return load_settings(profile)[0]


CONFIG_SOURCE = MODULE_DIR / "nxstyle" / "config.py"
PREFS_SOURCE = MODULE_DIR / "nxstyle" / "prefs.py"
DEFAULTS_FILE = "nxstyle.defaults.json"           # nxstyle/config.py DEFAULTS_FILE


def module_literal(source: Path, name: str):
    """A dict literal assigned at the top of one of NXStyle's modules (DEFAULTS, FREECAD_STYLES), read without
    importing it: they need FreeCAD."""
    for node in ast.parse(source.read_text(encoding="utf-8")).body:
        if isinstance(node, ast.Assign) and any(getattr(t, "id", "") == name for t in node.targets):
            return ast.literal_eval(node.value)
    raise ValueError(f"{source} has no {name}")


def settings_fingerprint(values: dict) -> str:
    """nxstyle/config.py fingerprint(): what NXStyle stamps into nxstyle.defaults.json."""
    import hashlib
    return hashlib.sha256(json.dumps(values, sort_keys=True).encode("utf-8")).hexdigest()


def style_class(name: str, styles: dict) -> str | None:
    """nxstyle/prefs.py style_class(): FreeCAD's class name for a navigation style's menu or class name."""
    key = "".join(c for c in str(name).lower() if c.isalnum() or c == ":")
    key = key[len("gui::"):] if key.startswith("gui::") else key
    key = key[:-len("navigationstyle")] if key.endswith("navigationstyle") else key
    return styles.get("openinventor" if key == "inventor" else key)


def settings_report(profile: Path) -> list[str]:
    """The start-up lines about nxstyle.json: which file is read and what it sets, or that there is none, and
    each thing that would make a setting silently not apply: a file that is not valid JSON, an unknown setting
    (a misspelt name), a navigation that is no style, a change made in nxstyle.defaults.json (never read)."""
    import difflib

    profile = profile.resolve()          # name the file by its full path, never an 8.3 form (C:\Users\RUNNER~1)
    path = settings_file(profile)
    data, error = load_settings(profile)
    try:
        defaults = module_literal(CONFIG_SOURCE, "DEFAULTS")
        styles = module_literal(PREFS_SOURCE, "FREECAD_STYLES")
    except (OSError, ValueError, SyntaxError):
        defaults, styles = {}, {}
    lines = []
    if error:
        lines.append(f"{path} could not be read ({error}); NX-Style starts with its defaults")
    elif path.is_file():
        shown = [k for k in data if not k.startswith("_")]
        lines.append(f"{path}" + (f" ({', '.join(shown)})" if shown else " (empty)"))
    else:
        lines.append(f"none: {path} does not exist, so NX-Style's defaults apply")
    if defaults:
        unknown = [k for k in data if k not in defaults and not k.startswith("_")]
        for k in unknown:
            near = difflib.get_close_matches(k, list(defaults), n=1)
            lines.append(f"unknown setting {k!r} is ignored" + (f" (did you mean {near[0]!r}?)" if near else ""))
        for key, kinds, what in (("carbon", dict, "an object"), ("normal_profile", (str, dict), "a folder or an object"),
                                 ("import_preferences", (bool, str, list), "true, a group name or a list"),
                                 ("user_addons", bool, "true or false")):
            if key in data and not isinstance(data[key], kinds):
                lines.append(f"setting {key!r} must be {what}, not {type(data[key]).__name__}: it is ignored")
        if isinstance(data.get("carbon"), dict):
            for key in ("url", "api_key_file"):
                if key in data["carbon"] and not isinstance(data["carbon"][key], str):
                    lines.append(f"setting 'carbon.{key}' must be a string, not "
                                 f"{type(data['carbon'][key]).__name__}: it is ignored")
        if isinstance(data.get("import_preferences"), list) and \
                not all(isinstance(x, str) for x in data["import_preferences"]):
            lines.append("setting 'import_preferences' must list group names (strings): it is ignored")
        nav = data.get("navigation")
        if isinstance(nav, str) and nav not in ("nx", "native") and not style_class(nav, styles) \
                and not (nav.startswith("Gui::") and nav.endswith("NavigationStyle")):
            lines.append(f"navigation {nav!r} is no navigation style: use \"nx\" (NX-Style's), \"native\" (FreeCAD's "
                         f"Siemens NX style) or one of FreeCAD's: {', '.join(sorted(styles))}")
        ref = path.parent / DEFAULTS_FILE
        try:
            stamped = json.loads(ref.read_text(encoding="utf-8-sig")) if ref.is_file() else None
        except (OSError, ValueError):
            stamped = None
        if isinstance(stamped, dict):
            stamp = stamped.pop("_fingerprint", None)
            stamped.pop("_note", None)
            if stamp is None or stamp != settings_fingerprint(stamped):
                edits = {k: v for k, v in stamped.items() if k in defaults and v != defaults[k] and data.get(k) != v}
                if edits:
                    what = "was changed" if stamp is not None else "lists values other than NX-Style's defaults"
                    lines.append(f"{ref} {what} ({', '.join(f'{k}={v!r}' for k, v in edits.items())}), but that file "
                                 f"is only a reference, never read and rewritten at every start: put the settings "
                                 f"you change in {path}")
    return lines


def find_strata(profile: Path, disabled: bool = False) -> tuple[Path | None, str]:
    """The Strata folder to load with -M, or None, and why. One copy only: a Strata the user installed
    into the NX profile (Addon Manager) is loaded by FreeCAD itself, so the bundled one stays out."""
    if disabled:
        return None, "off (--no-strata)"
    cfg = read_settings(profile)
    if cfg.get("plm", "strata") != "strata":
        return None, f"off (nxstyle.json: plm = {cfg.get('plm')!r})"
    mods = profile / "data" / "Mod"
    if mods.is_dir():
        for mod in sorted(mods.iterdir()):
            if (mod / "strata" / "__init__.py").is_file() and not (mod / "ADDON_DISABLED").exists():
                return None, f"installed in the NX profile ({mod})"
    if (STRATA_DIR / "InitGui.py").is_file():
        return STRATA_DIR, f"bundled ({STRATA_DIR})"
    return None, "not found: run 'git submodule update --init' in the freecad-nxstyle folder"


# --------------------------------------------------------------------------
# Katydid: node-based algorithmic modelling (the role of NX's Algorithmic Modeling)
# --------------------------------------------------------------------------
KATYDID_DIR = HERE / "vendor" / "Katydid"            # git submodule of github.com/Foadsf/Katydid


def find_katydid(profile: Path, disabled: bool = False) -> tuple[Path | None, str]:
    """The Katydid folder to load with -M, or None, and why; one copy only, as for Strata."""
    if disabled:
        return None, "off (--no-katydid)"
    cfg = read_settings(profile)
    if cfg.get("algorithmic_modeling", "katydid") != "katydid":
        return None, f"off (nxstyle.json: algorithmic_modeling = {cfg.get('algorithmic_modeling')!r})"
    mods = profile / "data" / "Mod"
    if mods.is_dir():
        for mod in sorted(mods.iterdir()):
            if (mod / "katydid" / "__init__.py").is_file() and not (mod / "ADDON_DISABLED").exists():
                return None, f"installed in the NX profile ({mod})"
    if (KATYDID_DIR / "InitGui.py").is_file():
        return KATYDID_DIR, f"bundled ({KATYDID_DIR})"
    return None, "not found: run 'git submodule update --init' in the freecad-nxstyle folder"


# --------------------------------------------------------------------------
# SheetMetal: FreeCAD's sheet metal add-on (shaise/FreeCAD_SheetMetal, LGPL-2.1) behind NX Sheet Metal
# --------------------------------------------------------------------------
SHEETMETAL_DIR = HERE / "vendor" / "FreeCAD_SheetMetal"   # git submodule of github.com/shaise/FreeCAD_SheetMetal


def find_sheetmetal(profile: Path, disabled: bool = False) -> tuple[Path | None, str]:
    """The SheetMetal folder to load with -M, or None, and why; one copy only, as for Strata. A copy the
    Addon Manager installed into the NX profile is loaded by FreeCAD itself."""
    if disabled:
        return None, "off (--no-sheetmetal)"
    cfg = read_settings(profile)
    if cfg.get("sheet_metal", "sheetmetal") != "sheetmetal":
        return None, f"off (nxstyle.json: sheet_metal = {cfg.get('sheet_metal')!r})"
    mods = profile / "data" / "Mod"
    if mods.is_dir():
        for mod in sorted(mods.iterdir()):
            if (mod / "SheetMetalCmd.py").is_file() and not (mod / "ADDON_DISABLED").exists():
                return None, f"installed in the NX profile ({mod})"
    if (SHEETMETAL_DIR / "InitGui.py").is_file():
        return SHEETMETAL_DIR, f"bundled ({SHEETMETAL_DIR})"
    return None, "not found: run 'git submodule update --init' in the freecad-nxstyle folder"


# --------------------------------------------------------------------------
# LCInterlocking: laser-cut panels with tabs and slots (execuc/LCInterlocking, LGPL-2.1) behind Laser Cut;
# bundled as a fork with two Qt 6 fixes, and NXStyle patches an upstream copy the same way (nxstyle/lcinterlocking.py)
# --------------------------------------------------------------------------
LCINTERLOCKING_DIR = HERE / "vendor" / "LCInterlocking"   # git submodule of github.com/Foadsf/LCInterlocking


def find_lcinterlocking(profile: Path, disabled: bool = False) -> tuple[Path | None, str]:
    """The LCInterlocking folder to load with -M, or None, and why; one copy only, as for Strata. A copy
    the Addon Manager installed into the NX profile is loaded by FreeCAD itself."""
    if disabled:
        return None, "off (--no-lcinterlocking)"
    cfg = read_settings(profile)
    if cfg.get("laser_cut", "lcinterlocking") != "lcinterlocking":
        return None, f"off (nxstyle.json: laser_cut = {cfg.get('laser_cut')!r})"
    mods = profile / "data" / "Mod"
    if mods.is_dir():
        for mod in sorted(mods.iterdir()):
            if (mod / "lasercut" / "join.py").is_file() and not (mod / "ADDON_DISABLED").exists():
                return None, f"installed in the NX profile ({mod})"
    if (LCINTERLOCKING_DIR / "InitGui.py").is_file():
        return LCINTERLOCKING_DIR, f"bundled ({LCINTERLOCKING_DIR})"
    return None, "not found: run 'git submodule update --init' in the freecad-nxstyle folder"


# --------------------------------------------------------------------------
# Nxt: a QtQuick model panel and Property Inspector (obelisk79/FreeCAD-Nxt, LGPL-2.1-or-later). A trial, off by
# default: --nxt or "nxt": true turns it on. A freecad.nxt namespace package, not a workbench; it needs FreeCAD 1.1
# --------------------------------------------------------------------------
NXT_DIR = HERE / "vendor" / "FreeCAD-Nxt"          # git submodule of github.com/obelisk79/FreeCAD-Nxt
NXT_MIN_FREECAD = (1, 1, 0)                        # its package.xml <freecadmin>


def find_nxt(profile: Path, install: Install, enabled: bool = False) -> tuple[Path | None, str]:
    """The Nxt folder to load with -M, or None, and why; one copy only, as for Strata. Off unless --nxt or
    "nxt": true; a copy the Addon Manager installed into the NX profile is loaded by FreeCAD itself either way."""
    mods = profile / "data" / "Mod"
    if mods.is_dir():
        for mod in sorted(mods.iterdir()):
            if (mod / "freecad" / "nxt" / "init_gui.py").is_file() and not (mod / "ADDON_DISABLED").exists():
                return None, f"installed in the NX profile ({mod})"
    if not enabled and read_settings(profile).get("nxt") is not True:
        return None, "off (--nxt or \"nxt\": true in nxstyle.json turns it on)"
    if install.version and install.version < NXT_MIN_FREECAD:
        return None, f"off: it needs FreeCAD {'.'.join(map(str, NXT_MIN_FREECAD))} or newer"
    if (NXT_DIR / "freecad" / "nxt" / "init_gui.py").is_file():
        return NXT_DIR, f"bundled ({NXT_DIR})"
    return None, "not found: run 'git submodule update --init' in the freecad-nxstyle folder"


# --------------------------------------------------------------------------
# Carbon: the manufacturing system (ERP, MES, quality) behind PLM › Manufacturing. A server, not an add-on:
# nothing is loaded; NXStyle's own client (nxstyle/carbon.py) talks to it, so this only reports how it is set up
# --------------------------------------------------------------------------
CARBON_KEY_ENV = "CARBON_API_KEY"


def find_carbon(profile: Path, disabled: bool = False) -> str:
    """How Publish to Manufacturing will connect, for the start-up lines. Never prints the key."""
    if disabled:
        return "off (--no-carbon)"
    cfg = read_settings(profile)
    if cfg.get("manufacturing", "carbon") != "carbon":
        return f"off (nxstyle.json: manufacturing = {cfg.get('manufacturing')!r})"
    c = cfg.get("carbon") if isinstance(cfg.get("carbon"), dict) else {}
    url = c.get("url") if isinstance(c.get("url"), str) and c.get("url") else os.environ.get("CARBON_URL", "")
    if not url:
        return "not set up (PLM > Manufacturing Connection)"
    key_setting = c.get("api_key_file") if isinstance(c.get("api_key_file"), str) and c.get("api_key_file") else None
    key_file = Path(key_setting).expanduser() if key_setting else profile / "config" / "carbon.key"
    if not key_file.is_absolute():
        key_file = profile / "config" / key_file
    if os.environ.get(CARBON_KEY_ENV, "").strip():
        where = CARBON_KEY_ENV
    elif key_file.is_file():
        where = str(key_file)
    else:
        where = "missing (PLM > Manufacturing Connection)"
    return f"{_redacted_url(url)}, API key {where}"


def _redacted_url(url: str) -> str:
    """A URL safe to print: no userinfo, query or fragment (they may carry credentials)."""
    from urllib.parse import urlsplit, urlunsplit
    try:
        parts = urlsplit(url)
        host = parts.hostname or ""
        if parts.port:
            host = f"{host}:{parts.port}"
        return urlunsplit((parts.scheme, host, parts.path, "", "")) if parts.scheme else url.split("?")[0].split("#")[0]
    except ValueError:
        return url.split("@")[-1].split("?")[0].split("#")[0]


# --------------------------------------------------------------------------
# DFM: design-for-manufacturing checks (ryankembrey/FreeCAD-DFM-Workbench, LGPL-2.1-or-later) behind
# Analysis > Molded Part Validation. It imports OCP (cadquery-ocp) on load, which FreeCAD does not ship, so
# --install-dfm-deps puts a pinned copy in a folder of NXStyle's own; the launcher never downloads by itself.
# --------------------------------------------------------------------------
DFM_DIR = HERE / "vendor" / "FreeCAD-DFM-Workbench"   # git submodule: github.com/Foadsf/FreeCAD-DFM-Workbench (fork)
# OCCT 7.8.1, the one FreeCAD 1.1 is built on; OCP loads vtk's DLLs on import; gmsh meshes the part for
# Draft Analysis and Check Wall Thickness. --no-deps: vtk's own requirements (numpy 2, matplotlib) would
# shadow FreeCAD's.
DFM_DEPS = ("cadquery-ocp==7.8.1.1.post1", "vtk==9.3.1", "gmsh==4.15.2")
DFM_VTK_SHADOWS = ("vtkmodules", "vtk.py")     # the vtk wheel's Python side, removed after installing


# --------------------------------------------------------------------------
# JModelica: the Modelica compiler behind the Motion application. A program of its own with its own licences, started as
# a separate process, never bundled: --install-jmodelica or Motion > Install JModelica downloads one pinned release
# --------------------------------------------------------------------------
def jmodelica_module():
    """NXStyle/nxstyle/jmodelica.py, which needs no FreeCAD, loaded without the package around it."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("nxstyle_jmodelica", MODULE_DIR / "nxstyle" / "jmodelica.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def find_jmodelica(profile: Path, disabled: bool = False) -> str:
    """What the Motion application will compile with, for the start-up lines."""
    if disabled:
        return "off (--no-motion)"
    cfg = read_settings(profile)
    if cfg.get("motion", "jmodelica") != "jmodelica":
        return f"off (nxstyle.json: motion = {cfg.get('motion')!r})"
    return jmodelica_module().status(str(cfg.get("jmodelica_home") or ""))


def freecad_python(install: Install, probe: bool = False) -> tuple[Path | None, str]:
    """FreeCAD's own python.exe and its tag ('py311'); (None, '') where FreeCAD has no separate
    interpreter (AppImage, macOS bundle). The tag comes from the pythonXY.dll beside the binary
    (the newest when several are there); probe=True asks the interpreter itself, which
    --install-dfm-deps does before downloading wheels for it."""
    bindir = install.exe.parent
    exe = bindir / "python.exe"
    if not exe.is_file():
        return None, ""
    if probe:
        try:
            out = subprocess.run([str(exe), "-c", "import sys; print(f'{sys.version_info[0]}{sys.version_info[1]}')"],
                                 capture_output=True, text=True, timeout=30, env=_clean_env())
            tag = out.stdout.strip()
            if out.returncode == 0 and re.fullmatch(r"3\d+", tag):
                return exe, "py" + tag
        except (OSError, subprocess.SubprocessError):
            pass
    # python3.dll, the stable-ABI forwarder, sits beside python311.dll; not lexicographic order
    # (python39 sorts after python311), the highest version number
    dlls = [d for d in bindir.glob("python3*.dll") if re.fullmatch(r"python3\d+", d.stem)]
    if not dlls:
        return None, ""
    dll = max(dlls, key=lambda d: int(d.stem[len("python"):]))
    return exe, "py" + dll.stem[len("python"):]


def dfm_deps_dir(install: Install) -> Path | None:
    """Where --install-dfm-deps puts OCP for this FreeCAD's Python, outside any profile so that throwaway
    test profiles share it."""
    _exe, tag = freecad_python(install)
    return default_profile_root() / "pydeps" / tag if tag else None


def has_ocp(folder: Path | None) -> bool:
    return bool(folder) and (folder / "OCP" / "__init__.py").is_file()


def find_dfm(profile: Path, install: Install, disabled: bool = False) -> tuple[tuple[Path, ...], str]:
    """The folders to load with -M for the DFM add-on (its OCP folder first), or (), and why; one copy only,
    as for Strata. Without OCP the add-on fails on load, so it stays out and the reason says how to get it."""
    if disabled:
        return (), "off (--no-dfm)"
    cfg = read_settings(profile)
    if cfg.get("dfm", "dfm") != "dfm":
        return (), f"off (nxstyle.json: dfm = {cfg.get('dfm')!r})"
    deps = dfm_deps_dir(install)
    site = install.exe.parent / "Lib" / "site-packages"
    ocp = (deps,) if has_ocp(deps) else ()
    mods = profile / "data" / "Mod"
    if mods.is_dir():
        for mod in sorted(mods.iterdir()):
            if (mod / "freecad" / "DFM" / "init_gui.py").is_file() and not (mod / "ADDON_DISABLED").exists():
                if not ocp and not has_ocp(site):
                    return (), ("off: DFM is installed in the NX profile but needs OCP (cadquery-ocp), which "
                                "FreeCAD does not ship; run 'python launch_nx.py --install-dfm-deps' once")
                return ocp, f"installed in the NX profile ({mod})"
    if not ocp and not has_ocp(site):
        return (), ("off: it needs OCP (cadquery-ocp), which FreeCAD does not ship; "
                    "run 'python launch_nx.py --install-dfm-deps' once")
    if (DFM_DIR / "freecad" / "DFM" / "init_gui.py").is_file():
        return (*ocp, DFM_DIR), f"bundled ({DFM_DIR})" + (f", OCP from {deps}" if ocp else "")
    return (), "not found: run 'git submodule update --init' in the freecad-nxstyle folder"


def install_dfm_deps(install: Install) -> int:
    """pip-install DFM_DEPS with FreeCAD's own Python into dfm_deps_dir; the one step that downloads.
    Installed into a staging folder and swapped in only on success, so a failed or interrupted run
    leaves the previous set (or none) intact instead of a mixed one that looks ready."""
    exe, tag = freecad_python(install, probe=True)
    target = default_profile_root() / "pydeps" / tag if tag else None
    if exe is None or target is None:
        print("This FreeCAD has no separate python.exe; install cadquery-ocp into its Python yourself "
              "(the Addon Manager does it when it installs DFM).", file=sys.stderr)
        return 2
    target.parent.mkdir(parents=True, exist_ok=True)
    staging = target.with_name(f"{target.name}.staging-{os.getpid()}")
    if staging.exists():
        shutil.rmtree(staging)
    staging.mkdir(parents=True)
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("PIP_")}
    env["PIP_CONFIG_FILE"] = os.devnull        # no user pip.conf redirecting the pinned wheels
    cmd = [str(exe), "-m", "pip", "install", "--disable-pip-version-check", "--no-deps", "--upgrade",
           "--index-url", "https://pypi.org/simple", "--target", str(staging), *DFM_DEPS]
    print(" ".join(cmd))
    try:
        code = subprocess.call(cmd, env=env)
    except OSError as e:
        print(f"cannot run pip: {e}", file=sys.stderr)
        shutil.rmtree(staging, ignore_errors=True)
        return 2
    if code != 0:
        shutil.rmtree(staging, ignore_errors=True)
        return code
    # FreeCAD ships VTK 9.3.1's Python package itself, and FEM uses it: a second copy on the path shadows
    # it and Pre/Post hangs (measured, smoke run 2026-10-27). OCP needs only the wheel's DLLs, vtk.libs.
    for name in DFM_VTK_SHADOWS:
        p = staging / name
        if p.is_dir():
            shutil.rmtree(p)
        elif p.exists():
            p.unlink()
    if not has_ocp(staging):
        print("pip reported success but OCP is not in the result; keeping the previous installation",
              file=sys.stderr)
        shutil.rmtree(staging, ignore_errors=True)
        return 2
    (staging / ".nxstyle-dfm-complete").write_text("\n".join(DFM_DEPS) + "\n", encoding="utf-8")
    backup = target.with_name(f"{target.name}.old-{os.getpid()}")
    if backup.exists():
        shutil.rmtree(backup)
    if target.exists():
        os.replace(target, backup)
    try:
        os.replace(staging, target)
    except OSError:
        if backup.exists() and not target.exists():
            os.replace(backup, target)
        raise
    shutil.rmtree(backup, ignore_errors=True)
    return 0


# --------------------------------------------------------------------------
# Hidden desktop (Windows): run the self-test without windows on the user's screen
# --------------------------------------------------------------------------
# A test run gets a hard memory ceiling. On 2026-10-12 a tutorial replay grew
# FreeCAD past the whole commit limit (RAM + page file, ~59 GB) within a minute,
# twice; Windows then could not start dwm, explorer or even WerFault
# (0xc000012d) and the machine had to be powered off. The 600 s timeout never
# got a chance. Inside a job object the kernel refuses FreeCAD's allocations
# beyond the ceiling and the launcher ends the run, so the rest of the machine
# keeps working.
HARNESS_MEMORY_GB = 4.0
STATUS_NO_MEMORY = 0xC0000017      # exit code of a run ended at the memory ceiling

# The result a harness run must leave (written by NXStyle/nxstyle/harness_result.py, same schema)
HARNESS_SCHEMA = "nxstyle-harness/1"
RESULT_FILES = {"smoke": "smoke.json", "tutorial": "tutorial.json", "run": "run.json"}
EXIT_INVALID_RESULT = 6            # stale, empty, truncated, unfinished or another run's result
EXIT_CHILD_FAILED = 7              # FreeCAD exited with an error code
# The tutorial outcomes (nxstyle/harness_result.py OUTCOMES, kept the same by a unit test): only FAILED
# fails a run, so any other string -- a typo like "FAIL" -- is an invalid result, never a pass.
TUTORIAL_OUTCOMES = ("same", "differs", "missing", "limit", "skipped", "FAILED")
# Every tutorial --tutorials may name (nxstyle/harness_result.py TUTORIAL_KEYS, same test).
TUTORIAL_KEYS = ("A", "B", "C", "D", "E", "F", "G", "H", "I", "J", "K", "L", "M", "N", "O", "P", "Q", "R",
                 "S", "T", "U", "V", "W", "X", "Y", "Z", "AA", "AB", "AC", "AD", "AE", "AF", "AG", "AH",
                 "AJ", "AK", "AL", "AM", "AN", "AO", "AP", "AQ", "AR", "AS", "AT", "AU", "AV", "AW", "AX",
                 "AY", "AZ", "BA", "BB", "BC", "BD", "BE", "BF", "BG", "BH", "BI", "BJ", "BK")

# A run's time limit grows with what it plans to do, so adding self-test steps or tutorials does not push a
# healthy run over a fixed limit, while a run that hangs still ends. The self-test's 87 steps took 679 s on an
# otherwise idle machine (2026-11-01: 567 s of step work, 58 s of planned waits, 55 s around them) and 1705 s on
# the same machine while other work held it at 80 % CPU (1478 s of step work, 19.6 s a step of wall time), where
# the geometry-bound steps run two to three times slower. SMOKE_STEP_S is that loaded per-step cost with
# headroom, so a run that only shares the machine still fits while a run that hangs still ends.
SMOKE_BASE_S = 120                 # FreeCAD's start, Strata's wait, writing the result and closing
SMOKE_STEP_S = 24                  # per planned step of smoke.py's plan(); the 89-step plan -> 2256 s
TUTORIAL_BASE_S = 300
TUTORIAL_EACH_S = 300              # a textbook tutorial takes about a minute, a Katydid one up to about 8
RUN_DEFAULT_S = 1800               # --run SCRIPT: the launcher cannot know what a user's script plans to do
LOCK_POLL_S = 15                   # --lock-wait: how often to try the harness lock again
SMOKE_SOURCE = MODULE_DIR / "nxstyle" / "smoke.py"


def smoke_planned_steps(source: Path = SMOKE_SOURCE) -> int:
    """How many steps Smoke.plan() yields, read from smoke.py without importing it (it needs FreeCAD)."""
    tree = ast.parse(source.read_text(encoding="utf-8"))
    for cls in tree.body:
        if isinstance(cls, ast.ClassDef) and cls.name == "Smoke":
            for fn in cls.body:
                if isinstance(fn, ast.FunctionDef) and fn.name == "plan":
                    return sum(isinstance(n, ast.Yield) for n in ast.walk(fn))
    raise ValueError(f"{source} has no Smoke.plan()")


def harness_timeout(harness: str, tutorials: str, override: int | None = None,
                    steps: int | None = None) -> int:
    """Seconds a smoke, tutorial or script run may take before it is ended as hung: override if given,
    otherwise a base plus an allowance per planned self-test step (steps, default counted from smoke.py) or per
    tutorial, or RUN_DEFAULT_S for a script."""
    if override is not None:
        if override <= 0:
            raise ValueError(f"the time limit must be positive, not {override}")
        return override
    if harness == "run":
        return RUN_DEFAULT_S
    if harness == "tutorial":
        return TUTORIAL_BASE_S + TUTORIAL_EACH_S * len([t for t in tutorials.split(",") if t.strip()])
    return SMOKE_BASE_S + SMOKE_STEP_S * (smoke_planned_steps() if steps is None else steps)


def set_console_errors(*streams) -> None:
    """Let the report print characters the console's code page cannot encode as replacements instead of ending
    the run with a UnicodeEncodeError: NXStyle's own labels carry a tick and a star (the ribbon's done mark,
    the collector's empty mark), and judge_result prints a check's detail back unchanged. stdout and stderr
    unless streams are given."""
    for stream in streams or (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is None:                     # a redirected or replaced stream may not be a TextIOWrapper
            continue
        try:
            reconfigure(errors="replace")
        except (ValueError, OSError):               # detached, closed, or not reconfigurable: leave it
            pass


def unknown_tutorials(tutorials: str) -> list[str]:
    """The --tutorials names that are not tutorials (['(none given)'] for an empty list)."""
    wanted = [t.strip().upper() for t in tutorials.split(",") if t.strip()]
    return [t for t in wanted if t not in TUTORIAL_KEYS] or ([] if wanted else ["(none given)"])


def judge_result(path: Path, harness: str, run_id: str, child_code: int | None,
                 require_all: bool = False) -> int:
    """The exit code of a harness run, from its result file and FreeCAD's exit code. Prints the checks or
    steps. Only a result that names this run, says it is complete and lists every planned step as run is
    believed: an old file left in the output folder, '{}', empty lists or a truncated file fail
    (EXIT_INVALID_RESULT), and so does a FreeCAD that exited with an error (EXIT_CHILD_FAILED), even when an
    earlier, passing result is still in the folder."""
    def bad(why: str, code: int = EXIT_INVALID_RESULT) -> int:
        print(f"{harness} run not accepted: {why}", file=sys.stderr)
        return code

    if not path.is_file():
        if child_code:
            return bad(f"FreeCAD exited with code {child_code} and left no result", 2)
        return bad("no result (FreeCAD crashed or NXStyle failed to load)", 2)
    try:
        result = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as e:
        return bad(f"{path.name} cannot be read ({e}): a truncated or corrupted file")
    if not isinstance(result, dict):
        return bad(f"{path.name} is not a result object")
    if result.get("schema") != HARNESS_SCHEMA or result.get("harness") != harness:
        return bad(f"{path.name} is not a {harness} result of schema {HARNESS_SCHEMA} "
                   f"(schema {result.get('schema')!r}, harness {result.get('harness')!r}): left by an older run?")
    if result.get("run_id") != run_id:
        return bad(f"{path.name} is from another run ({result.get('run_id')!r}), not this one ({run_id}): "
                   "this run left no result of its own")
    if result.get("status") != "complete":
        return bad(f"the run did not finish (status {result.get('status')!r})")
    planned, ran = result.get("planned"), result.get("ran")
    if not isinstance(planned, list) or not planned or not all(isinstance(x, str) for x in planned):
        return bad("the result lists no planned steps")
    if len(set(planned)) != len(planned):
        return bad("the result lists a planned step twice")
    if not isinstance(ran, list) or not all(isinstance(x, str) for x in ran) or sorted(ran) != sorted(planned):
        missing = sorted(set(planned) - set(ran)) if isinstance(ran, list) else planned
        return bad(f"not every planned step ran: {missing[:10]}{' …' if len(missing) > 10 else ''}")
    key = "checks" if harness == "smoke" else "steps"
    rows = result.get(key)
    if not isinstance(rows, list) or not rows or not all(isinstance(r, dict) for r in rows):
        return bad(f"the result has no {key}")
    if harness == "smoke":
        counts = {"pass": 0, "fail": 0, "skipped": 0}
        for c in rows:
            if not isinstance(c, dict):
                return bad(f"a check is not an object: {c!r}")
            status = c.get("status") or ("pass" if c.get("ok") else "fail")
            status = status if status in counts else "fail"
            counts[status] += 1
            label = {"pass": "PASS", "fail": "FAIL", "skipped": "SKIP"}[status]
            print(f"{label}  {c.get('name')}: {c.get('detail', '')}")
        print(f"{len(rows)} checks: {counts['pass']} passed, {counts['fail']} failed, {counts['skipped']} skipped")
        failed = counts["fail"] or (require_all and counts["skipped"])
    else:
        for s in rows:
            if not isinstance(s, dict) or not all(isinstance(s.get(k), str) for k in
                                                  ("tutorial", "nx", "replay", "outcome", "detail")) \
                    or not isinstance(s.get("n"), int) or isinstance(s.get("n"), bool):
                return bad(f"a step row is missing its tutorial/n/nx/replay/outcome/detail: {s!r}")
            if s["outcome"] not in TUTORIAL_OUTCOMES:
                return bad(f"a step outcome is not one of {', '.join(TUTORIAL_OUTCOMES)}: {s['outcome']!r}")
            print(f"{s['tutorial'].split(':', 1)[0]}{s['n']:>3} {s['outcome']:<8} {s['nx']}  [{s['replay']}]  "
                  f"{s['detail']}")
        dropped = result.get("dropped") or []
        if not isinstance(dropped, list):
            return bad("the result's dropped list is malformed")
        if dropped:
            print(f"{len(dropped)} steps not run after a failure in their tutorial: {dropped}")
        failed = any(s["outcome"] == "FAILED" for s in rows)
        # What the replay recorded outside the step rows still fails the run: a modal dialog no step
        # expected (auto-rejected, so the step could still record "same") and a typed number misread
        # after the last step row (mid-run misreads fail the next row in tutorial.py).
        info = result.get("info") if isinstance(result.get("info"), dict) else {}
        modals = [m for m in info.get("unexpected modal dialogs") or []
                  if not str(m).endswith(" -> accepted")]
        misread = info.get("typed numbers misread after the last step") or []
        if modals:
            print(f"unexpected modal dialogs: {modals}", file=sys.stderr)
        if misread:
            print(f"typed numbers misread after the last step: {misread}", file=sys.stderr)
        failed = failed or bool(modals) or bool(misread)
    if child_code:
        return bad(f"FreeCAD exited with code {child_code} after writing its result", EXIT_CHILD_FAILED)
    return 1 if failed else 0


def judge_run(path: Path, run_id: str, child_code: int | None) -> int:
    """The exit code of a --run SCRIPT run: the script's own (sys.exit(n), 1 for an uncaught exception), from
    the result NXStyle/nxstyle/run_script.py wrote. Prints what the script printed, and its traceback. A script
    that ended FreeCAD itself (os._exit) leaves no result: then FreeCAD's exit code, with a note saying so."""
    def bad(why: str, code: int = EXIT_INVALID_RESULT) -> int:
        print(f"run not accepted: {why}", file=sys.stderr)
        return code

    if not path.is_file():
        if child_code is None:
            return bad("no result and no exit code", 2)
        print(f"run: FreeCAD exited with code {child_code} before NX-Style recorded the script's end: the script "
              "ended FreeCAD itself (os._exit), or FreeCAD crashed", file=sys.stderr)
        return child_code if 0 <= child_code < 256 else EXIT_CHILD_FAILED
    try:
        result = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as e:
        return bad(f"{path.name} cannot be read ({e}): a truncated or corrupted file")
    if not isinstance(result, dict) or result.get("schema") != HARNESS_SCHEMA or result.get("harness") != "run":
        return bad(f"{path.name} is not a run result of schema {HARNESS_SCHEMA}")
    if result.get("run_id") != run_id:
        return bad(f"{path.name} is from another run ({result.get('run_id')!r}), not this one ({run_id})")
    if result.get("status") != "complete" or not isinstance(result.get("exit_code"), int) \
            or isinstance(result.get("exit_code"), bool):
        return bad(f"the run did not finish (status {result.get('status')!r})")
    for field in ("output", "traceback"):
        if result.get(field) is not None and not isinstance(result.get(field), str):
            return bad(f"the result's {field} is not text")
    if result.get("output"):
        print(result["output"], end="" if result["output"].endswith("\n") else "\n")
    if result.get("traceback"):
        print(result["traceback"], file=sys.stderr, end="")
    code = result["exit_code"]
    print(f"run: {result.get('script')} ended with exit code {code} after {result.get('seconds')} s")
    if code == 0 and child_code:
        return bad(f"FreeCAD exited with code {child_code} after the script ended", EXIT_CHILD_FAILED)
    return code if 0 <= code < 256 else 1


HARNESS_MUTEX = "Local\\FreeCAD-NXStyle-harness"


def _harness_verdict(code: int, peak: int, limit: int, terminated_for_memory: bool) -> int:
    """The exit code of a finished harness run: STATUS_NO_MEMORY when the run was ended at the ceiling
    or asked for more than it (the job refuses that and Windows counts it in the peak), never merely
    because a successful run peaked near the ceiling."""
    return STATUS_NO_MEMORY if terminated_for_memory or peak > limit else code


class HarnessBusy(RuntimeError):
    """Another smoke/tutorial run is active; runs never overlap."""


def run_on_hidden_desktop(cmd: list[str], env: dict, timeout_s: int,
                          max_memory_gb: float = HARNESS_MEMORY_GB, hidden: bool = True,
                          stats: dict | None = None) -> int | None:
    """Start cmd on a separate, never-shown Win32 desktop and wait for it.

    Returns the exit code, None on timeout, or STATUS_NO_MEMORY when the run hit
    max_memory_gb. The windows exist and paint, but on a desktop nobody is
    looking at, so they cannot steal focus or block input. The process tree runs
    in a job object: memory ceiling, killed when the launcher exits for any
    reason, and no crash dialogs. hidden=False runs on the normal desktop with
    the same limits. stats, if given, receives the peak memory in MB; Windows
    counts a refused request in that peak, so after a stop it can exceed the limit
    (measured: an 8 GB commit refused under a 4 GB ceiling reads 8217 MB).
    """
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    user32.CreateDesktopW.restype = wintypes.HANDLE
    user32.CreateDesktopW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, ctypes.c_void_p,
                                      wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p]
    kernel32.CreateMutexW.restype = wintypes.HANDLE
    kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
    kernel32.CreateJobObjectW.restype = wintypes.HANDLE
    kernel32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    kernel32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    kernel32.QueryInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p,
                                                   wintypes.DWORD, ctypes.c_void_p]
    kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    kernel32.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
    kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel32.ReleaseMutex.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]

    class BASIC_LIMIT(ctypes.Structure):
        _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                    ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                    ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                    ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD),
                    ("SchedulingClass", wintypes.DWORD)]

    class EXTENDED_LIMIT(ctypes.Structure):
        _fields_ = [("Basic", BASIC_LIMIT), ("IoInfo", ctypes.c_uint64 * 6),
                    ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                    ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]

    class STARTUPINFOW(ctypes.Structure):
        _fields_ = [("cb", wintypes.DWORD), ("lpReserved", wintypes.LPWSTR), ("lpDesktop", wintypes.LPWSTR),
                    ("lpTitle", wintypes.LPWSTR), ("dwX", wintypes.DWORD), ("dwY", wintypes.DWORD),
                    ("dwXSize", wintypes.DWORD), ("dwYSize", wintypes.DWORD), ("dwXCountChars", wintypes.DWORD),
                    ("dwYCountChars", wintypes.DWORD), ("dwFillAttribute", wintypes.DWORD),
                    ("dwFlags", wintypes.DWORD), ("wShowWindow", wintypes.WORD), ("cbReserved2", wintypes.WORD),
                    ("lpReserved2", ctypes.c_void_p), ("hStdInput", wintypes.HANDLE),
                    ("hStdOutput", wintypes.HANDLE), ("hStdError", wintypes.HANDLE)]

    class PROCESS_INFORMATION(ctypes.Structure):
        _fields_ = [("hProcess", wintypes.HANDLE), ("hThread", wintypes.HANDLE),
                    ("dwProcessId", wintypes.DWORD), ("dwThreadId", wintypes.DWORD)]

    # One run at a time: three FreeCADs started side by side were the first of
    # the two machine-wide memory exhaustions.
    mutex = kernel32.CreateMutexW(None, False, HARNESS_MUTEX)
    if not mutex:
        raise OSError(ctypes.get_last_error(), "CreateMutexW failed")
    if kernel32.WaitForSingleObject(mutex, 0) not in (0, 0x80):   # WAIT_OBJECT_0, WAIT_ABANDONED
        kernel32.CloseHandle(mutex)
        raise HarnessBusy("another NX-style smoke/tutorial run is active; wait for it to finish")

    limit = int(max_memory_gb * 1024 ** 3)
    job = desk = None
    try:
        job = kernel32.CreateJobObjectW(None, None)
        if not job:
            raise OSError(ctypes.get_last_error(), "CreateJobObjectW failed")
        info = EXTENDED_LIMIT()
        # JOB_MEMORY | DIE_ON_UNHANDLED_EXCEPTION (no WerFault dialog) | KILL_ON_JOB_CLOSE
        info.Basic.LimitFlags = 0x0200 | 0x0400 | 0x2000
        info.JobMemoryLimit = limit
        if not kernel32.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info)):
            raise OSError(ctypes.get_last_error(), "SetInformationJobObject failed")

        def peak() -> int:
            q = EXTENDED_LIMIT()
            kernel32.QueryInformationJobObject(job, 9, ctypes.byref(q), ctypes.sizeof(q), None)
            return q.PeakJobMemoryUsed

        name = f"NXStyleSmoke{os.getpid()}"
        desk = user32.CreateDesktopW(name, None, None, 0, 0x10000000, None) if hidden else None  # GENERIC_ALL
        if hidden and not desk:
            raise OSError(ctypes.get_last_error(), "CreateDesktopW failed")
        si = STARTUPINFOW()
        si.cb = ctypes.sizeof(si)
        si.lpDesktop = f"WinSta0\\{name}" if hidden else None
        pi = PROCESS_INFORMATION()
        block = "".join(f"{k}={v}\0" for k, v in env.items()) + "\0"
        cmdline = subprocess.list2cmdline(cmd)
        # Hard-error and GP-fault boxes are inherited settings: none reach the screen.
        kernel32.SetErrorMode(0x0001 | 0x0002)   # SEM_FAILCRITICALERRORS | SEM_NOGPFAULTERRORBOX
        ok = kernel32.CreateProcessW(None, ctypes.create_unicode_buffer(cmdline), None, None, False,
                                     0x00000400 | 0x00000004,  # CREATE_UNICODE_ENVIRONMENT | CREATE_SUSPENDED
                                     ctypes.create_unicode_buffer(block), None,
                                     ctypes.byref(si), ctypes.byref(pi))
        if not ok:
            raise OSError(ctypes.get_last_error(), "CreateProcessW failed")
        try:
            # In the job before its first instruction, so every child is in it too.
            if not kernel32.AssignProcessToJobObject(job, pi.hProcess):
                err = ctypes.get_last_error()
                kernel32.TerminateProcess(pi.hProcess, 3)
                raise OSError(err, "AssignProcessToJobObject failed")
            kernel32.ResumeThread(pi.hThread)
            deadline = time.monotonic() + timeout_s
            terminated_for_memory = False
            while True:
                waited = kernel32.WaitForSingleObject(pi.hProcess, 250)
                if waited == 0:                       # WAIT_OBJECT_0: finished
                    break
                if waited == 0xFFFFFFFF:              # WAIT_FAILED
                    raise OSError(ctypes.get_last_error(), "WaitForSingleObject failed")
                if peak() >= limit - 64 * 1024 ** 2:
                    terminated_for_memory = True
                    kernel32.TerminateJobObject(job, STATUS_NO_MEMORY)
                    kernel32.WaitForSingleObject(pi.hProcess, 10_000)
                    break
                if time.monotonic() > deadline:
                    kernel32.TerminateJobObject(job, 3)
                    return None
            code = wintypes.DWORD()
            kernel32.GetExitCodeProcess(pi.hProcess, ctypes.byref(code))
            return _harness_verdict(code.value, peak(), limit, terminated_for_memory)
        finally:
            if stats is not None:
                stats["peak_mb"] = peak() // 1024 ** 2
                stats["limit_mb"] = limit // 1024 ** 2
            kernel32.CloseHandle(pi.hThread)
            kernel32.CloseHandle(pi.hProcess)
    finally:
        if desk:
            user32.CloseDesktop(desk)
        if job:
            kernel32.CloseHandle(job)      # KILL_ON_JOB_CLOSE: nothing of the run survives
        kernel32.ReleaseMutex(mutex)
        kernel32.CloseHandle(mutex)


# --------------------------------------------------------------------------
# Headless check: NX-Style and its bundled add-ons load in this FreeCAD's freecadcmd (the release workflow runs
# it on every bundle; packaging/check_bundle.py does the checking inside FreeCAD)
# --------------------------------------------------------------------------
CHECK_SCRIPT = HERE / "packaging" / "check_bundle.py"


def _kill_tree(proc) -> None:
    """End a process and everything it started (its process group on POSIX), then reap it."""
    if os.name != "nt" and getattr(proc, "pid", None):
        with contextlib.suppress(ProcessLookupError, PermissionError, OSError):
            os.killpg(os.getpgid(proc.pid), 9)
    with contextlib.suppress(Exception):
        proc.kill()
    with contextlib.suppress(Exception):
        proc.wait(timeout=10)


def headless_check_command(install: Install, modules: tuple[Path, ...]) -> list[str] | None:
    """freecadcmd with NX-Style and modules on -M, running CHECK_SCRIPT; None when this FreeCAD has no
    freecadcmd to run."""
    base = console_command(install)
    if base is None:
        return None
    extra = [arg for m in modules for arg in ("-M", str(m))]
    return [*base, "-M", str(MODULE_DIR), *extra, str(CHECK_SCRIPT)]


def console_command(install: Install) -> list[str] | None:
    """How to run this FreeCAD's freecadcmd; None when it has none."""
    if install.exe.suffix.lower() == ".appimage":
        return [str(install.exe), "freecadcmd"]     # an AppImage runs its bundled tool named first
    console = _console_exe(install.exe)
    return None if console is None else [str(console)]


JOURNAL_SCRIPT = MODULE_DIR / "nxstyle" / "nxopen" / "run_journal.py"


def run_journal(install: Install, journal: Path, arguments: list[str], env: dict[str, str],
                profile: Path | None = None) -> int:
    """Play a journal written for NX (NXOpen, Python) without a window: NX's run_journal. The journal's folder is
    not changed into, so relative names mean what they mean in this shell. Exits with 0, or 1 when it stopped."""
    base = console_command(install)
    if base is None:
        print(f"no freecadcmd found for {install.exe}", file=sys.stderr)
        return 2
    own = profile or Path(tempfile.mkdtemp(prefix="nxstyle-journal-"))
    try:
        full = build_env(prepare_profile(own), {**env, "NXSTYLE_JOURNAL": str(journal.resolve()),
                                                "NXSTYLE_JOURNAL_ARGS": json.dumps(arguments),
                                                "PYTHONIOENCODING": "utf-8"})
        return subprocess.run([*base, "-M", str(MODULE_DIR), str(JOURNAL_SCRIPT)], env=full).returncode
    finally:
        if profile is None:
            shutil.rmtree(own, ignore_errors=True)


def headless_check(install: Install, args) -> int:
    profile = Path(tempfile.mkdtemp(prefix="nxstyle-check-"))
    try:
        found = [find_strata(profile, args.no_strata), find_katydid(profile, args.no_katydid),
                 find_sheetmetal(profile, args.no_sheetmetal),
                 find_lcinterlocking(profile, args.no_lcinterlocking)]
        dfm_modules, _dfm_why = find_dfm(profile, install, disabled=args.no_dfm)
        nxt_module, _nxt_why = find_nxt(profile, install, enabled=args.nxt)
        modules = tuple(m for m, _why in found if m) + dfm_modules + ((nxt_module,) if nxt_module else ())
        check_addons = [name for name, (m, why) in zip(
            ("Strata", "Katydid", "SheetMetal", "LCInterlocking"), found) if m or "NX profile" in why]
        if dfm_modules:
            check_addons.append("DFM")
        if nxt_module:
            check_addons.append("Nxt")
        cmd = headless_check_command(install, modules)
        if cmd is None:
            print(f"no freecadcmd found for {install.exe}", file=sys.stderr)
            return 2
        if not CHECK_SCRIPT.is_file():
            print(f"missing {CHECK_SCRIPT}", file=sys.stderr)
            return 2
        out = profile / "check.json"
        # NXSTYLE_EXPECT_FREECAD / NXSTYLE_EXPECT_VERSION, if set, reach the script with the rest of the environment
        env = build_env(prepare_profile(profile / "p"),
                        {"NXSTYLE_CHECK_OUT": out, "NXSTYLE_CHECK_ADDONS": ",".join(check_addons)})
        print(f"FreeCAD {install.version_str}: {install.exe}")
        print(" ".join(cmd), flush=True)
        proc = subprocess.Popen(cmd, env=env, start_new_session=(os.name != "nt"))
        try:
            code = proc.wait(timeout=600)
        except subprocess.TimeoutExpired:
            _kill_tree(proc)
            print("headless check timed out", file=sys.stderr)
            return 3
        try:
            result = json.loads(out.read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            print(f"headless check left no result ({e}); freecadcmd exited with {code}", file=sys.stderr)
            return 2
        ok = code == 0 and isinstance(result, dict) and result.get("ok") is True
        print(f"headless check: {'passed' if ok else 'FAILED'} (freecadcmd exit {code})")
        return 0 if ok else 1
    finally:
        shutil.rmtree(profile, ignore_errors=True)


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------
def pick_install(path: str | None, probe: bool = True) -> Install:
    if path:
        exe = Path(path).expanduser()
        if exe.is_dir():
            for cand in [exe / "Contents" / "MacOS" / "FreeCAD"] + \
                    [exe / sub / name for sub in ("bin", "") for name in _exe_names()]:
                if cand.is_file():
                    exe = cand
                    break
        if not exe.is_file():
            raise SystemExit(f"FreeCAD executable not found: {path}")
        exe = exe.resolve()
        version, rc = _probe_version_rc(exe) if probe else (version_from_path(exe), _rc_from_path(exe))
        return Install(exe, version, rc)
    installs = discover(probe=probe)
    if not installs:
        raise SystemExit("No FreeCAD found. Install FreeCAD 1.0 or newer, or pass --freecad PATH.")
    return installs[0]


# every tutorial NXStyle/nxstyle/tutorial.py can replay (ALL_TUTORIALS there); the same set as
# TUTORIAL_KEYS above (kept equal to harness_result.TUTORIAL_KEYS by a unit test), aliased so the
# --tutorials default and unknown_tutorials() can never disagree
KNOWN_TUTORIALS = TUTORIAL_KEYS


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("files", nargs="*", help="documents to open")
    ap.add_argument("--freecad", help="FreeCAD executable or install folder (default: newest found)")
    ap.add_argument("--profile", type=Path, help=f"profile folder (default: {default_profile_root()}/profile-<ver>; "
                    "with --smoke-test/--tutorial/--run a fresh temporary one, or this folder kept between runs)")
    ap.add_argument("--reset-profile", action="store_true", help="delete the NX profile before starting")
    ap.add_argument("--list", action="store_true", help="list FreeCAD installs and exit")
    ap.add_argument("--dry-run", action="store_true", help="print what would run, start nothing")
    ap.add_argument("--wait", action="store_true", help="wait for FreeCAD to exit")
    ap.add_argument("--smoke-test", type=Path, metavar="OUTDIR",
                    help="run the built-in self-test in a fresh throwaway profile, write results to OUTDIR")
    ap.add_argument("--tutorial", type=Path, metavar="OUTDIR",
                    help="replay the NX textbook tutorials in a throwaway profile, write results to OUTDIR")
    ap.add_argument("--run", type=Path, metavar="SCRIPT",
                    help="run the Python SCRIPT in FreeCAD once NX-Style and the add-ons it bundles are up, then close "
                         "FreeCAD and exit with the script's exit code (sys.exit(n); 1 for an uncaught exception). "
                         "Bounded like --smoke-test: a throwaway profile unless --profile, a hidden desktop on Windows "
                         f"unless --visible, --max-memory-gb, --timeout (default {RUN_DEFAULT_S} s), one run at a "
                         "time. What the script prints is shown afterwards; parameters go in with --env")
    ap.add_argument("--journal", type=Path, metavar="FILE",
                    help="play a Python journal written for NX (NXOpen) without a window, like NX's run_journal, and "
                         "exit with 0, or 1 when it stopped. The journal's own arguments follow --: "
                         "--journal plate.py -- 100 50")
    ap.add_argument("--env", action="append", default=[], metavar="NAME=VALUE",
                    help="set an environment variable for FreeCAD (repeatable), e.g. a --run script's parameters")
    ap.add_argument("--lock-wait", type=int, default=0, metavar="SECONDS",
                    help="with --smoke-test/--tutorial/--run: when another such run is active, wait up to this long "
                         "for it to finish instead of refusing (exit 5)")
    ap.add_argument("--tutorials", default=",".join(KNOWN_TUTORIALS),
                    help="with --tutorial: which exercises to replay (A Adjuster, B cylinder+cone, "
                         "C Rod-Guide, D Pulley with drawing, E Saddle Bracket, F Dryer Housing, "
                         "G Shaft Support assembly, H GD&T plate drawing, I Gasket (trim, fillet, "
                         "offset), J parametric constraints, K spreadsheet-driven plate, L Locator (CSG), "
                         "M U-Bracket (parent/child, suppress), N U-Bracket drawing (runs M first), "
                         "O Grasshopper basics, P waffle canopy, Q faceted planter, R masterclass tube, all on the Katydid canvas, "
                         "S tolerance stack-up of a pin, T guide bush documented to ISO GPS with 3D PMI and its drawing, "
                         "U volume claims and assembly clearance, V release and engineering change (runs T first), "
                         "W sheet metal bracket, X pin location of a laser module, Y PMI model views, "
                         "Z MBD exchange through STEP AP242, AA composite position evaluated from CMM data, "
                         "AB measurement capability (TUR, guard bands, gauge studies), "
                         "AC title block and revision block from the release (runs T and V first), "
                         "AD a laser-cut tray with tabs and slots, AE one Extrude through the command controller: "
                         "None (new body), Unite, Subtract, edit, cancel, undo, reopen, "
                         "AF Arbor Press Base: a sketch constrained to size, extruded, AG Impeller Lower Casing: a sketch built with Move Curve copies, AH Impeller: tangent arcs by centre and by 3 points, AJ Circular Base: a disc with four slots, AK Holder: a sketch with Quick Trim and Rotate Curve copies, AL design intent through STEP, AM receiving STEP (application protocol, BOM, sketch), "
                         "AN Arbor Press Plate: Block, Datum Plane, Datum Axis and six holes, "
                         "AO Impeller Lower Casing: AG's sketch revolved, extruded and mirrored (runs AG first), "
                         "AP Impeller Shaft: Cylinder, Cone and Cylinder united, each at the centre of the last edge, "
                         "AQ Hexagonal Screw: cylinders, a hexagon head, a Sphere Intersect, "
                         "AR Hexagonal Nut: a hexagon, Sphere Intersect, Mirror, hole, Chamfer, "
                         "AS Arbor Press L-Bar: Blocks, Move Object, Combine, Edge Blend, "
                         "AT Arbor Press Rack: a tapered pocket patterned 19 times, a hole, "
                         "AU Impeller: AH's blade with a Cone, Extrude, Circular Pattern and two holes (runs AH first), "
                         "AV Rocker Arm: typed arcs, a bar and bosses, countersunk and counterbored holes, "
                         "AW Holder: AK's sketch modelled in 3D, arm, hub, lugs, cup, slot, holes (runs AK first), "
                         "AX Impeller Upper Casing: AO's casing edited to the other side, a manhole (runs AO first), "
                         "AY Die Cavity: Blocks, a spline section revolved to cut, a cavity with posts, Edge Blends, "
                         "AZ Rack drawing: Base and Projected Views, dimensions, a section (runs AT first), "
                         "BA PMI on the impeller: Linear, Radial, Centerline, Note, inherited by a drawing (runs AU first), "
                         "BB Hex bolt drawing: hidden lines, dimensions, a thread note with a leader (runs AQ first), "

                         "BC release to manufacturing in Carbon (runs T and V first), "
                         "BD a crank-rocker linkage driven and solved in Motion, BE a robot arm taught two moves, BF the linkage's accuracy and clearance, BG the lightest linkage for a swing (these need JModelica), BH a fan rotor, BI a guide wheel assembled and exploded, BJ a bearing flange with 3D PMI, BK a piston engine (needs JModelica))")
    ap.add_argument("--keep-open", action="store_true", help="with --smoke-test: leave FreeCAD open afterwards")
    ap.add_argument("--require-all", action="store_true",
                    help="with --smoke-test: a check skipped because this FreeCAD lacks what it needs (no pythonocc, "
                         "no FEM, no QtTest) fails the run instead of being reported apart")
    ap.add_argument("--visible", action="store_true",
                    help="with --smoke-test/--tutorial/--run on Windows: show FreeCAD on your desktop instead of a "
                         "hidden one")
    ap.add_argument("--timeout", type=int, metavar="SECONDS",
                    help=f"with --smoke-test/--tutorial/--run: end the run after this many seconds (default: "
                         f"{SMOKE_BASE_S} s + {SMOKE_STEP_S} s per planned self-test step, {TUTORIAL_BASE_S} s + "
                         f"{TUTORIAL_EACH_S} s per tutorial, {RUN_DEFAULT_S} s for a script)")
    ap.add_argument("--max-memory-gb", type=float, default=HARNESS_MEMORY_GB,
                    help=f"with --smoke-test/--tutorial/--run on Windows: end the run when FreeCAD uses more "
                         f"(default {HARNESS_MEMORY_GB:g})")
    ap.add_argument("--no-strata", action="store_true",
                    help="start without Strata (versions, releases and sync; on by default)")
    ap.add_argument("--no-katydid", action="store_true",
                    help="start without Katydid (the node-based Algorithmic Modeling canvas; on by default)")
    ap.add_argument("--no-sheetmetal", action="store_true",
                    help="start without the SheetMetal add-on (NX Sheet Metal; on by default)")
    ap.add_argument("--no-lcinterlocking", action="store_true",
                    help="start without the LCInterlocking add-on (Laser Cut; on by default)")
    ap.add_argument("--nxt", action="store_true",
                    help="start with the FreeCAD-Nxt add-on (model panel, Property Inspector; a trial, off by "
                         "default; FreeCAD 1.1 or newer)")
    ap.add_argument("--no-carbon", action="store_true",
                    help="start without the Carbon commands (PLM > Manufacturing; they need a Carbon server)")
    ap.add_argument("--no-dfm", action="store_true",
                    help="start without the DFM add-on (Analysis > Molded Part Validation; on by default once "
                         "--install-dfm-deps has run)")
    ap.add_argument("--no-motion", action="store_true",
                    help="start without the Motion application (mechanisms and robots, compiled by JModelica)")
    ap.add_argument("--install-jmodelica", nargs="?", const="", metavar="ARCHIVE",
                    help="install the JModelica release the Motion application uses (a download of 55 to 191 MB, or the "
                         "release's ARCHIVE you downloaded; its SHA-256 is checked), then exit")
    ap.add_argument("--import-preferences", nargs="?", const="navigation", metavar="GROUPS",
                    help=f"copy preferences from your normal FreeCAD profile, which is only read: a comma list of "
                         f"{', '.join(IMPORT_GROUPS)} or all (default: navigation); \"import_preferences\" in "
                         f"nxstyle.json does it at every start")
    ap.add_argument("--user-addons", action="store_true",
                    help="also load the add-ons of your normal FreeCAD profile's Mod folder (not those NX-Style "
                         "bundles or the NX profile has); \"user_addons\": true in nxstyle.json does it at every start")
    ap.add_argument("--install-dfm-deps", action="store_true",
                    help=f"install what the DFM add-on needs ({', '.join(DFM_DEPS)}) with FreeCAD's own Python "
                         f"into {default_profile_root()}/pydeps, then exit (downloads about 165 MB)")
    ap.add_argument("--headless-check", action="store_true",
                    help="load NX-Style and the add-ons it bundles in this FreeCAD's freecadcmd (no GUI) in a "
                         "throwaway profile, report, and exit 0 only if all of it loads")
    ap.add_argument("passthrough", nargs=argparse.REMAINDER,
                    help="arguments after -- go to FreeCAD unchanged")
    args = ap.parse_args(argv)
    set_console_errors()
    if args.timeout is not None and args.timeout <= 0:
        ap.error(f"--timeout must be a positive number of seconds, not {args.timeout}")
    if args.lock_wait < 0:
        ap.error(f"--lock-wait must be 0 or more seconds, not {args.lock_wait}")
    if sum(bool(x) for x in (args.smoke_test, args.tutorial, args.run)) > 1:
        ap.error("--smoke-test, --tutorial and --run each start their own run: give one of them")
    if args.journal is not None and not args.journal.is_file():
        ap.error(f"--journal: no such file: {args.journal}")
    if args.run is not None and not args.run.is_file():
        ap.error(f"--run: no such script: {args.run}")
    # A typo must not silently shrink the replay: every named tutorial has to exist
    # (checked even without --tutorial, so a bad list is never silently ignored).
    tutorials = [t.strip().upper() for t in args.tutorials.split(",") if t.strip()]
    unknown = unknown_tutorials(args.tutorials)
    if unknown or not tutorials:
        ap.error(f"--tutorials: unknown tutorial(s) {', '.join(unknown)}; "
                 f"choose from {','.join(KNOWN_TUTORIALS)}")
    args.tutorials = ",".join(dict.fromkeys(tutorials))
    user_env = {}
    for item in args.env:
        name, sep, value = item.partition("=")
        if not sep or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
            ap.error(f"--env takes NAME=VALUE, not {item!r}")
        if name.upper() in PROTECTED_ENV:
            ap.error(f"--env {name} would defeat the private NX profile; it is set by the launcher")
        user_env[name] = value
    passthrough = args.passthrough[1:] if args.passthrough[:1] == ["--"] else args.passthrough

    if args.list:
        for inst in discover(probe=False):   # listing starts nothing
            print(f"{inst.version_str:>10}  {inst.exe}")
        return 0

    if args.install_jmodelica is not None:                    # needs no FreeCAD
        if args.dry_run:
            print(json.dumps({"dry_run": True, "would": "download and install JModelica",
                              "into": args.install_jmodelica or "the default folder"}, indent=2))
            return 0
        return jmodelica_module().main(["install", *([args.install_jmodelica] if args.install_jmodelica else [])])

    # --dry-run starts nothing: no version probe, no download, no check, no folder created
    install = pick_install(args.freecad, probe=not args.dry_run)
    if install.version is None:
        print("warning: this FreeCAD's version could not be determined; NX-Style needs 1.0 or newer",
              file=sys.stderr)
    elif install.version < (1, 0, 0) or (install.version == (1, 0, 0) and install.rc):
        print(f"warning: FreeCAD {install.version_str} is older than 1.0 and is not supported", file=sys.stderr)
    if args.dry_run and (args.install_dfm_deps or args.headless_check):
        what = "install the DFM dependencies (downloads about 165 MB)" if args.install_dfm_deps \
            else "run the headless bundle check in freecadcmd"
        print(json.dumps({"dry_run": True, "would": what, "freecad": str(install.exe),
                          "version": install.version_str}, indent=2))
        return 0
    if args.install_dfm_deps:
        return install_dfm_deps(install)
    if args.headless_check:
        return headless_check(install, args)
    if not MODULE_DIR.is_dir():
        print(f"NX-Style's module folder {MODULE_DIR} is missing; the bundle is incomplete", file=sys.stderr)
        return 2
    if args.journal:
        return run_journal(install, args.journal, [*map(str, args.files), *passthrough], user_env, args.profile)

    extra = dict(user_env)
    harness = "smoke" if args.smoke_test else "tutorial" if args.tutorial else "run" if args.run else None
    if harness:
        extra.setdefault("NXSTYLE_COMPILE_JOBS", "1")      # JModelica's C compilers count towards the memory ceiling
        if harness == "run":                  # the result goes to a folder of its own, removed afterwards
            out = Path(tempfile.gettempdir()) / "nxstyle-run-out-<temporary>" if args.dry_run \
                else Path(tempfile.mkdtemp(prefix="nxstyle-run-out-"))
        else:
            out = (args.smoke_test or args.tutorial).resolve()
            if not args.dry_run:
                out.mkdir(parents=True, exist_ok=True)
        profile = args.profile or (Path(tempfile.gettempdir()) / f"nxstyle-{harness}-<temporary>"
                                   if args.dry_run else Path(tempfile.mkdtemp(prefix=f"nxstyle-{harness}-")))
        run_id = uuid.uuid4().hex             # the result must carry it: a file from another run is rejected
        if harness == "run":
            extra.update(NXSTYLE_RUN_SCRIPT=str(args.run.resolve()), NXSTYLE_RUN_OUT=out, NXSTYLE_RUN_ID=run_id)
        else:
            extra.update({f"NXSTYLE_{harness.upper()}_OUT": out, "NXSTYLE_SMOKE_EXIT": "0" if args.keep_open else "1",
                          "NXSTYLE_TUTORIALS": args.tutorials, "NXSTYLE_RUN_ID": run_id})
        # a throwaway profile by default; a --profile given is kept between runs (a second start sees
        # what the first one saved), unless --reset-profile is given too
        reset = args.reset_profile if args.profile else True
    else:
        ver = f"{install.version[0]}.{install.version[1]}" if install.version else "unknown"
        profile = args.profile or default_profile_root() / f"profile-{ver}"
        reset = args.reset_profile

    # With --reset-profile the old profile is deleted first (or, for --dry-run, treated as already
    # gone): settings and "installed in the NX profile" verdicts must not come from a profile that
    # is about to disappear
    prepared = None
    if reset and not args.dry_run:
        prepared = prepare_profile(profile, reset=True)
        reading = profile.resolve()
    elif reset:
        reading = profile.resolve().with_name(profile.resolve().name + ".reset-preview-absent")
        while reading.exists():
            reading = reading.with_name(reading.name + "-x")
    else:
        reading = profile.resolve()
    settings = read_settings(reading)
    settings_why = settings_report(reading)
    if reset:
        settings_why = [f"the NX profile {profile.resolve()} is reset first; its old settings do not apply"]
    try:
        groups = import_groups(args.import_preferences if args.import_preferences is not None
                               else settings.get("import_preferences"))
    except ValueError as e:
        if args.import_preferences is not None:
            ap.error(str(e))
        groups = []          # a malformed setting falls back to defaults, as settings_report says
        settings_why = settings_why + [f"import_preferences ignored: {e}"]
    strata, strata_why = find_strata(reading, disabled=args.no_strata)
    extra["NXSTYLE_STRATA_EXPECTED"] = "1" if strata or "NX profile" in strata_why else "0"
    katydid, katydid_why = find_katydid(reading, disabled=args.no_katydid)
    # Expected unless explicitly off: "not found" (submodule missing) is a failure the
    # self-test/tutorial must report, not a silent skip of its checks/tutorials.
    extra["NXSTYLE_KATYDID_EXPECTED"] = "0" if katydid_why.startswith("off") else "1"
    sheetmetal, sheetmetal_why = find_sheetmetal(reading, disabled=args.no_sheetmetal)
    # Expected unless explicitly off: "not found" (submodule missing) is a failure the
    # self-test/tutorial must report, not a silent skip of its checks/tutorials.
    extra["NXSTYLE_SHEETMETAL_EXPECTED"] = "0" if sheetmetal_why.startswith("off") else "1"
    lcinterlocking, lcinterlocking_why = find_lcinterlocking(reading, disabled=args.no_lcinterlocking)
    # Expected unless explicitly off: "not found" (submodule missing) is a failure the
    # self-test/tutorial must report, not a silent skip of its checks/tutorials.
    extra["NXSTYLE_LCINTERLOCKING_EXPECTED"] = "0" if lcinterlocking_why.startswith("off") else "1"
    carbon_why = find_carbon(reading, disabled=args.no_carbon)
    if args.no_carbon:
        extra["NXSTYLE_CARBON"] = "0"
    jmodelica_why = find_jmodelica(reading, disabled=args.no_motion)
    if args.no_motion:
        extra["NXSTYLE_MOTION"] = "0"
    dfm, dfm_why = find_dfm(reading, install, disabled=args.no_dfm)
    extra["NXSTYLE_DFM_EXPECTED"] = "1" if dfm_why.startswith(("bundled", "installed")) else "0"
    nxt, nxt_why = find_nxt(reading, install, enabled=args.nxt)
    if nxt or "NX profile" in nxt_why:
        extra["NXSTYLE_NXT_EXPECTED"] = "1"
    addons, addons_why = find_user_addons(reading, install.version,
                                          args.user_addons or settings.get("user_addons") is True,
                                          settings.get("normal_profile", ""))
    if addons:
        extra["NXSTYLE_USER_ADDONS"] = os.pathsep.join(str(a) for a in addons)
    cmd = build_command(install, args.files, passthrough,
                        tuple(m for m in (strata, katydid, sheetmetal, lcinterlocking) if m) + dfm
                        + ((nxt,) if nxt else ()) + tuple(addons))
    if args.dry_run:
        print(json.dumps({"freecad": str(install.exe), "version": install.version_str,
                          "profile": str(profile.resolve()), "settings": settings_why,
                          "strata": strata_why, "katydid": katydid_why,
                          "sheetmetal": sheetmetal_why, "lcinterlocking": lcinterlocking_why, "dfm": dfm_why,
                          "nxt": nxt_why, "carbon": carbon_why, "jmodelica": jmodelica_why, "import_preferences": groups,
                          "user_addons": addons_why,
                          "command": cmd},
                         indent=2))
        return 0

    paths = prepared if prepared is not None else prepare_profile(profile, reset=reset)
    seed_user_cfg(paths, install.version)
    prefs_why = bring_preferences(paths, groups, install.version, settings.get("normal_profile", ""))
    env = build_env(paths, extra)
    print(f"FreeCAD {install.version_str}: {install.exe}")
    print(f"NX profile: {profile.resolve()}")
    for line in settings_why:
        print(f"Settings: {line}")
    print(f"Strata: {strata_why}")
    print(f"Katydid: {katydid_why}")
    print(f"SheetMetal: {sheetmetal_why}")
    print(f"LCInterlocking: {lcinterlocking_why}")
    print(f"Carbon: {carbon_why}")
    print(f"DFM: {dfm_why}")
    print(f"JModelica: {jmodelica_why}")
    print(f"Nxt: {nxt_why}")
    print(f"Preferences: {prefs_why}")
    print(f"Your add-ons: {addons_why}")

    if harness:
        try:
            return run_harness(harness, cmd, env, args, profile, out, run_id)
        finally:
            if harness == "run":
                shutil.rmtree(out, ignore_errors=True)

    kwargs = {}
    if os.name == "nt" and not args.wait:
        kwargs["creationflags"] = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    elif not args.wait:
        kwargs["start_new_session"] = True
    try:
        proc = subprocess.Popen(cmd, env=env, **kwargs)
    except OSError as e:
        print(f"cannot start FreeCAD ({cmd[0]}): {e}", file=sys.stderr)
        return 2
    if args.wait:
        return proc.wait()
    time.sleep(0.2)
    code = proc.poll()
    if code:
        print(f"FreeCAD exited immediately with code {code}", file=sys.stderr)
        return code if 0 < code < 256 else EXIT_CHILD_FAILED
    return 0


def _harness_lock():
    """The one-at-a-time harness lock on POSIX (Windows uses its named mutex): a lock file held
    for the run. Returns the open handle, or None when another run holds it."""
    import fcntl
    uid = os.getuid() if hasattr(os, "getuid") else 0
    path = Path(os.environ.get("NXSTYLE_HARNESS_LOCK")
                or Path(tempfile.gettempdir()) / f"nxstyle-harness-{uid}.lock")
    handle = open(path, "a+b")
    try:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        handle.close()
        return None
    return handle


def run_harness(harness: str, cmd: list[str], env: dict, args: argparse.Namespace, profile: Path, out: Path,
                run_id: str) -> int:
    """Run a smoke, tutorial or script run bounded (time, one at a time, and on Windows memory and a
    hidden desktop) and judge its result."""
    lock = None
    if os.name != "nt":
        give_up = time.monotonic() + args.lock_wait
        waited = False
        while lock is None:
            lock = _harness_lock()
            if lock is not None:
                break
            if time.monotonic() >= give_up:
                print(f"{harness} run refused: another NX-style smoke/tutorial run is active"
                      + (f" (waited {args.lock_wait} s)" if args.lock_wait else ""), file=sys.stderr)
                return 5
            if not waited:
                print(f"another run is active; waiting for it (up to {args.lock_wait} s in all)", flush=True)
                waited = True
            time.sleep(min(LOCK_POLL_S, max(0.0, give_up - time.monotonic())))
    try:
        return _run_harness_locked(harness, cmd, env, args, profile, out, run_id)
    finally:
        if lock is not None:
            lock.close()               # closing releases the flock


def _run_harness_locked(harness: str, cmd: list[str], env: dict, args: argparse.Namespace, profile: Path,
                        out: Path, run_id: str) -> int:
    if os.name == "nt":
        stats = {}
        timeout_s = harness_timeout(harness, args.tutorials, args.timeout)
        print(f"time limit: {timeout_s} s")
        give_up = time.monotonic() + args.lock_wait
        waited = False
        while True:
            try:
                code = run_on_hidden_desktop(cmd, env, timeout_s=timeout_s, max_memory_gb=args.max_memory_gb,
                                             hidden=not args.visible, stats=stats)
                break
            except HarnessBusy as e:
                if time.monotonic() >= give_up:
                    print(f"{harness} run refused: {e}"
                          + (f" (waited {args.lock_wait} s)" if args.lock_wait else ""), file=sys.stderr)
                    return 5
                if not waited:                      # said once, not on every poll
                    print(f"another run is active; waiting for it (up to {args.lock_wait} s in all)", flush=True)
                    waited = True
                time.sleep(min(LOCK_POLL_S, max(0.0, give_up - time.monotonic())))
        if code == STATUS_NO_MEMORY:
            # the job's peak counter includes the request it refused
            print(f"{harness} run stopped: FreeCAD asked for {stats.get('peak_mb', 0)} MB in total, over the "
                  f"{args.max_memory_gb:g} GB ceiling; the request was refused and the run ended, "
                  f"the rest of the machine was not affected", file=sys.stderr)
            return 4
        print(f"peak memory: {stats.get('peak_mb', 0)} MB of {stats.get('limit_mb', 0)} MB allowed")
        if code is None:
            print(f"{harness} run timed out", file=sys.stderr)
            return 3
    else:
        # its own session, so a timeout or Ctrl-C ends FreeCAD's children too, not just FreeCAD.
        # There is no memory ceiling here (that is the Windows job object); the README says so.
        proc = subprocess.Popen(cmd, env=env, start_new_session=True)
        try:
            code = proc.wait(timeout=harness_timeout(harness, args.tutorials, args.timeout))
        except subprocess.TimeoutExpired:
            _kill_tree(proc)
            print(f"{harness} run timed out", file=sys.stderr)
            return 3
        except KeyboardInterrupt:
            _kill_tree(proc)
            raise
    if not args.profile:
        shutil.rmtree(profile, ignore_errors=True)
    if harness == "run":
        return judge_run(out / RESULT_FILES["run"], run_id, code)
    return judge_result(out / RESULT_FILES[harness], harness, run_id, code, require_all=args.require_all)


if __name__ == "__main__":
    sys.exit(main())
