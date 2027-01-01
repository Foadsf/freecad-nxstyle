# SPDX-License-Identifier: LGPL-2.1-or-later
"""JModelica, the Modelica compiler behind the Motion application: find it, install it, compile with it
(no FreeCAD, standard library only; the launcher loads this file too).

JModelica (https://github.com/JModelica/JModelica) is a program of its own: a Java compiler, C libraries
and, on Windows, a C compiler, under GPL-3.0 or CPL-1.0 and other licences. NX-Style contains none of it and never
loads it into FreeCAD: it is started as a separate process that reads a .mo file and writes an FMU.

One release is pinned below with the SHA-256 of its archives. It is installed on request only, into a
folder of its own that other programs can use too (OctaLink finds it there on Windows), never into the
project or FreeCAD.
"""

from __future__ import annotations

import contextlib
import hashlib
import os
import platform
import re
import shutil
import signal
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.request
import zipfile
from pathlib import Path

RELEASE = "2.17.2"
BASE_URL = f"https://github.com/JModelica/JModelica/releases/download/{RELEASE}/"
# from the release's SHA256SUMS; the sizes are those of the archives, in MB
ARCHIVES = {
    "windows-x86_64": (".zip", "b357fe6b09f527eb8decd8fc06645eacc7180534e3ef03eccee779f621b737d4", 197),
    "linux-x86_64": (".tar.gz", "3bf93d8f3d466192c7e25a33915238fe4d883187550a90228e8b3de7c91f46ee", 66),
    "linux-aarch64": (".tar.gz", "ebf46e447c9a2e8246e1940ec218297c95d5ea3eec71409cec931e8461c908fa", 65),
    "macos-aarch64": (".tar.gz", "98a6a82a5e24c5bafc623cfc6edb4fd193408b82803031c21130a85adf1997ac", 61),
    "macos-x86_64": (".tar.gz", "f690f442d6be13264d36e9f2edfc11d8f35492f2dad90ae4dc96cdd5df824bcd", 62),
}
VARIABLES = ("NXSTYLE_JMODELICA", "JMODELICA_HOME")
HINT = ("JModelica is not installed. Install it with Motion > Install JModelica, or run "
        "'python launch_nx.py --install-jmodelica' once.")
CACHE_ENTRIES = 60
COMPILE_LIMIT_S = 900
# Two things to get past in releases up to 2.15.0-rc1, both fixed by https://github.com/JModelica/JModelica/pull/90.
# OctaLab 0.1.3 installs that release, and ``discover`` finds it there. For a model with a large linear loop (a robot
# with many joints) it writes C code that does not compile, a sparse Jacobian; a dense one is the same maths. And the C
# code of a freely turning body misses declarations: GCC 14 and later refuse what earlier ones warned about, although it
# works, so these two are made warnings again, through make's own MAKEFLAGS.
OPTIONS = ("generate_sparse_block_jacobian_threshold:100000",)
LENIENT = ("-Wno-implicit-function-declaration", "-Wno-incompatible-pointer-types",
           "-Wno-incompatible-function-pointer-types")
DEFECTIVE = ("2.14", "2.15.0-rc1")


class JModelicaError(RuntimeError):
    """JModelica is missing, cannot be installed, or refused a model; the text says why."""


class Cancelled(JModelicaError):
    """The user stopped it."""


# --------------------------------------------------------------------------
# Discovery
# --------------------------------------------------------------------------
class Installation:
    def __init__(self, home: Path, source: str):
        self.home, self.source = Path(home), source

    @property
    def version(self) -> str:
        try:
            return (self.home / "version.txt").read_text(encoding="utf-8").split()[0]
        except (OSError, IndexError):
            return "unknown"

    def __str__(self) -> str:
        return f"{self.version} ({self.source}): {self.home}"


def data_root() -> Path:
    """NX-Style's own data folder, the one the launcher keeps its profiles in."""
    if os.name == "nt":
        return Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "FreeCAD-NXStyle"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "FreeCAD-NXStyle"
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share") / "freecad-nxstyle"


def install_dir() -> Path:
    """Where install() puts the pinned release. On Windows the per-user programs folder, whose short path also
    keeps the archive's deep folders below 260 characters."""
    if os.name == "nt":
        root = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "Programs"
    else:
        root = data_root().parent
    return root / f"jmodelica-{RELEASE}"


def _octalab_dir() -> Path:
    """Where OctaLab installs the same release for itself, as an unpacked wheel."""
    if os.name == "nt":
        root = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "OctaLab"
    elif sys.platform == "darwin":
        root = Path.home() / "Library" / "Application Support" / "OctaLab"
    else:
        root = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share") / "octalab"
    return root / "tools" / "jmodelica"


def installation(path, source: str) -> Installation | None:
    """The installation at ``path``: an unpacked archive, an unpacked wheel, or its bin/jmodelica."""
    path = Path(path).expanduser()
    if path.is_file():
        path = path.resolve().parent.parent
    for home in (path, path / "pymodelica" / "home"):
        if (home / "lib" / "Compiler.jar").is_file():
            return Installation(home.resolve(), source)
    return None


def discover(chosen: str = "") -> Installation | None:
    """The JModelica to use, or None. ``chosen`` (the setting jmodelica_home), NXSTYLE_JMODELICA and
    JMODELICA_HOME are explicit: a wrong one is not papered over with another installation."""
    for value, source in [(chosen, "jmodelica_home in nxstyle.json")] + [(os.environ.get(v), v) for v in VARIABLES]:
        if value:
            found = installation(value, source)
            if found is None:
                raise JModelicaError(f"{source} is {value}, where there is no JModelica. Correct it or remove it.")
            return found
    command = shutil.which("jmodelica")
    places = [(install_dir(), "installed by NX-Style"), (_octalab_dir(), "installed by OctaLab")]
    if command:
        places.append((Path(command).resolve(), "PATH"))
    for path, source in places:
        found = installation(path, source)
        if found:
            return found
    return None


def require(chosen: str = "") -> Installation:
    found = discover(chosen)
    if found is None:
        raise JModelicaError(HINT)
    problem = missing_c_compiler(found)
    if problem:
        raise JModelicaError(problem)
    return found


def missing_c_compiler(found: Installation) -> str:
    """Why this computer cannot build an FMU although JModelica is there, or an empty string."""
    if os.name == "nt":
        if (found.home / "ucrt64" / "bin" / "gcc.exe").is_file() or os.environ.get("MINGW_HOME"):
            return ""
        return f"JModelica's C compiler is missing from {found.home}. Install JModelica again."
    if sys.platform == "darwin":
        ok = subprocess.run(["xcode-select", "-p"], capture_output=True, check=False).returncode == 0
        return "" if ok else "Compiling a model needs Apple's command line tools: run xcode-select --install"
    missing = [n for n in ("gcc", "g++", "make") if not shutil.which(n)]
    return f"Compiling a model needs {', '.join(missing)} (Debian, Ubuntu: sudo apt install build-essential)." \
        if missing else ""


def status(chosen: str = "") -> str:
    """One line for the launcher and the settings."""
    try:
        found = discover(chosen)
    except JModelicaError as exc:
        return str(exc)
    if found is None:
        return "not installed (python launch_nx.py --install-jmodelica)"
    return f"{found}" + (f"; {missing_c_compiler(found)}" if missing_c_compiler(found) else "")


# --------------------------------------------------------------------------
# Installation
# --------------------------------------------------------------------------
def platform_key() -> str:
    machine = platform.machine().lower()
    arm = machine in ("arm64", "aarch64")
    if os.name == "nt":
        return "windows-x86_64"                              # also on Windows on Arm, as the release says
    if sys.platform == "darwin":
        return "macos-aarch64" if arm else "macos-x86_64"
    if sys.platform.startswith("linux") and (arm or machine in ("x86_64", "amd64")):
        return "linux-aarch64" if arm else "linux-x86_64"
    raise JModelicaError(f"JModelica {RELEASE} has no build for {sys.platform} on {platform.machine()}.")


def archive_name(key: str | None = None) -> str:
    key = key or platform_key()
    return f"jmodelica-{RELEASE}-{key}{ARCHIVES[key][0]}"


def _long(path: Path) -> str:
    """A path Windows accepts beyond 260 characters."""
    return "\\\\?\\" + str(path.resolve()) if os.name == "nt" else str(path)


def _unpack(archive: Path, folder: Path, cancelled) -> None:
    root = folder.resolve()

    def inside(name: str) -> None:
        target = Path(os.path.normpath(root / name))
        if name.startswith(("/", "\\")) or (root != target and root not in target.parents):
            raise JModelicaError(f"{archive.name} holds an unsafe path: {name}")

    if archive.suffix == ".zip":
        with zipfile.ZipFile(archive) as z:
            for member in z.infolist():
                if cancelled():
                    raise Cancelled("The installation was cancelled.")
                inside(member.filename)
                z.extract(member, _long(folder))
        return
    with tarfile.open(archive) as t:
        for member in t:
            if cancelled():
                raise Cancelled("The installation was cancelled.")
            inside(member.name)
            if member.issym() or member.islnk():
                inside(os.path.join(os.path.dirname(member.name) if member.issym() else "", member.linkname))
            elif not (member.isfile() or member.isdir()):
                raise JModelicaError(f"{archive.name} holds something that is no file: {member.name}")
            member.uid = member.gid = 0
            member.uname = member.gname = ""
            member.mode &= 0o755
            t.extract(member, folder, **({"filter": "tar"} if hasattr(tarfile, "tar_filter") else {}))


def install(archive=None, progress=None, cancelled=lambda: False, target: Path | None = None) -> Installation:
    """Install the pinned release and return it. ``archive`` is the release's file for this computer, downloaded
    before (for a computer without internet); its SHA-256 is checked just the same. What was installed before
    is replaced only when the new one is complete. ``progress(fraction, text)``."""
    say = progress or (lambda fraction, text: None)
    key = platform_key()
    name, wanted = archive_name(key), ARCHIVES[key][1]
    final = Path(target) if target else install_dir()
    final.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="jm-", dir=final.parent, ignore_cleanup_errors=True) as work:
        work = Path(work)
        digest, done = hashlib.sha256(), 0
        if archive is None:
            path = work / name
            request = urllib.request.Request(BASE_URL + name, headers={"User-Agent": "freecad-nxstyle"})
            try:
                with urllib.request.urlopen(request, timeout=60) as response, open(path, "wb") as out:
                    total = int(response.headers.get("Content-Length") or ARCHIVES[key][2] * 1_000_000)
                    for chunk in iter(lambda: response.read(1 << 18), b""):
                        if cancelled():
                            raise Cancelled("The installation was cancelled.")
                        out.write(chunk)
                        digest.update(chunk)
                        done += len(chunk)
                        say(0.7 * min(1.0, done / total), f"Downloading {done // 1_000_000} of {total // 1_000_000} MB")
            except OSError as exc:
                raise JModelicaError(f"{name} could not be downloaded: {exc}. You can download it yourself from the "
                                     f"JModelica {RELEASE} release and give the file.") from None
        else:
            path = Path(archive)
            try:
                with open(path, "rb") as stream:
                    for chunk in iter(lambda: stream.read(1 << 20), b""):
                        digest.update(chunk)
            except OSError as exc:
                raise JModelicaError(f"{path} cannot be read: {exc}") from None
        if digest.hexdigest() != wanted:
            raise JModelicaError(f"{path.name} is not the release's {name}: its SHA-256 is {digest.hexdigest()}, "
                                 f"expected {wanted}. Nothing was installed.")
        say(0.75, "Unpacking")
        fresh = work / "new"
        fresh.mkdir()
        _unpack(path, fresh, cancelled)
        inner = next((p for p in fresh.iterdir() if (p / "lib" / "Compiler.jar").is_file()), None)
        if inner is None:
            raise JModelicaError(f"{name} does not hold JModelica.")
        old = work / "old"
        if final.exists():
            try:
                final.rename(old)
            except OSError as exc:
                raise JModelicaError(f"{final} is in use; close running simulations and try again ({exc}).") from None
        try:
            inner.rename(final)
        except OSError as exc:
            if old.exists():
                old.rename(final)
            raise JModelicaError(f"JModelica could not be put in {final}: {exc}") from None
        if old.exists():
            shutil.rmtree(_long(old), ignore_errors=True)
    say(1.0, "Installed")
    return Installation(final, "installed by NX-Style")


# --------------------------------------------------------------------------
# Running a program that can be stopped
# --------------------------------------------------------------------------
def stop_tree(process: subprocess.Popen) -> None:
    """End a process started by ``run`` and everything it started (the compiler runs make and gcc)."""
    if process.poll() is not None:
        return
    if os.name == "nt":
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(process.pid)], capture_output=True, check=False,
                       creationflags=subprocess.CREATE_NO_WINDOW)
    else:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    try:
        process.wait(timeout=15)
    except subprocess.TimeoutExpired:
        process.kill()


@contextlib.contextmanager
def _own_dlls():
    """FreeCAD on Windows adds its bin folder to the places DLLs are loaded from (SetDllDirectory), and programs it
    starts inherit that: GCC then loads FreeCAD's DLLs instead of its own and ends without a message."""
    if os.name != "nt":
        yield
        return
    import ctypes
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    size = kernel.GetDllDirectoryW(0, None)
    before = ctypes.create_unicode_buffer(max(size, 1))
    kernel.GetDllDirectoryW(len(before), before)
    kernel.SetDllDirectoryW(None)
    try:
        yield
    finally:
        if before.value:
            kernel.SetDllDirectoryW(before.value)


def run(command: list[str], folder: Path, env: dict | None = None, limit: float = COMPILE_LIMIT_S,
        cancelled=lambda: False, on_line=None, what: str = "The program") -> tuple[int, str]:
    """Run ``command`` in ``folder``; returns (exit code, output). ``on_line`` sees each new line of output."""
    log = Path(folder) / "output.txt"
    options = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {"start_new_session": True}
    with open(log, "wb") as out, _own_dlls():
        process = subprocess.Popen(command, cwd=folder, env=env, stdin=subprocess.DEVNULL, stdout=out,
                                   stderr=subprocess.STDOUT, **options)
    started, seen = time.monotonic(), 0
    try:
        while True:
            finished = process.poll() is not None
            if on_line:
                with open(log, "rb") as stream:
                    stream.seek(seen)
                    fresh = stream.read()
                whole = fresh.rfind(b"\n") + 1
                seen += whole
                for line in fresh[:whole].decode("utf-8", "replace").splitlines():
                    on_line(line)
            if finished:
                break
            if cancelled():
                raise Cancelled("Cancelled.")
            if time.monotonic() - started > limit:
                raise JModelicaError(f"{what} took more than {limit:g} s and was stopped.")
            time.sleep(0.05)
    finally:
        stop_tree(process)
    return process.returncode, log.read_text(encoding="utf-8", errors="replace")


# --------------------------------------------------------------------------
# Compiling
# --------------------------------------------------------------------------
def cache_dir() -> Path:
    return Path(os.environ.get("NXSTYLE_FMU_CACHE") or data_root() / "cache" / "fmu")


def readable_error(output: str) -> str:
    """The compiler's errors without its warnings, its Java names and the paths of the temporary folder."""
    blocks, keep = [], False
    for line in output.splitlines():
        if re.match(r"(Error|Syntax error|.*[Ee]xception|.*error:)", line.strip()):
            keep = True
        elif re.match(r"(Warning|Compliance)", line):
            keep = False
        if keep and line.strip():
            blocks.append(re.sub(r"in file '[^']*[\\/]([^'\\/]+)'", r"in \1", line.rstrip()))
    text = "\n".join(blocks) or output.strip()[-2000:] or "The compiler gave no reason."
    if blocks and not any(re.match(r"(Error|Syntax error|.*error:)", b.strip()) for b in blocks):
        text += "\n" + "\n".join(output.strip().splitlines()[-12:])      # only that it failed: what came last says more
    return text if len(text) < 4000 else text[:4000] + "\n..."


def parameters(fmu: Path) -> list[str]:
    """What can be set in an unpacked FMU before a run."""
    try:
        from . import fmi2
    except ImportError:
        import fmi2
    return fmi2.read_description(fmu).parameters


def compile_model(text: str, model: str, found: Installation, cancelled=lambda: False, on_line=None,
                  same_as: str | None = None) -> Path:
    """Compile Modelica source to a co-simulation FMU and return it unpacked, in the cache: the same source
    is compiled once. ``model`` is the class to compile. ``same_as``: what the cache goes by in place of the source, for
    sources that differ only in parameters; the caller then sets all of them."""
    try:
        from . import fmi2
    except ImportError:
        import fmi2
    defective = found.version.startswith(DEFECTIVE)
    options = list(OPTIONS) if defective else []
    key = hashlib.sha256("\0".join(["1", found.version, platform_key(), model, *options,
                                    text if same_as is None else "same\0" + same_as]).encode()).hexdigest()
    root = cache_dir()
    ready = root / key[:32]
    if (ready / "modelDescription.xml").is_file():
        os.utime(ready)
        return ready
    root.mkdir(parents=True, exist_ok=True)
    home = found.home
    with tempfile.TemporaryDirectory(prefix="new-", dir=root, ignore_cleanup_errors=True) as work:
        work = Path(work)
        source = work / f"{model.split('.')[0]}.mo"
        source.write_text(text, encoding="utf-8")
        env = dict(os.environ, JMODELICA_HOME=str(home), JAVA_HOME=str(home / "runtime"),
                   MODELICAPATH=str(home / "ThirdParty" / "MSL"), TMP=str(work), TEMP=str(work), TMPDIR=str(work))
        if os.name == "nt":
            mingw = Path(os.environ.get("MINGW_HOME") or home / "ucrt64")
            env.update(MINGW_HOME=str(mingw), PATH=str(mingw / "bin") + os.pathsep + env.get("PATH", ""))
        if defective:
            flags = LENIENT[:2] if os.name == "nt" else ("gcc", *LENIENT)
            env["MAKEFLAGS"] = f" -- {'EXT_OPTION' if os.name == 'nt' else 'CC'}=" + "\\ ".join(flags)
        for name in ("PYTHONHOME", "PYTHONPATH", "LD_LIBRARY_PATH", "DYLD_LIBRARY_PATH"):
            env.pop(name, None)                              # FreeCAD's own, wrong for another program
        java = home / "runtime" / "bin" / ("java.exe" if os.name == "nt" else "java")
        # Four C compilers at once, each 0.2 GB, unless told otherwise: a test run has a memory ceiling.
        options += [f"max_n_proc:{int(n)}" for n in [os.environ.get("NXSTYLE_COMPILE_JOBS", "")] if n.isdecimal() and int(n)]
        # A compiler run is short, so Java's slower-starting optimiser and parallel collector do not pay back. The
        # models here need 0.6 GB; JMODELICA_JAVA_OPTS raises the limit (Java takes the last one given).
        command = [str(java), "-Xss32m", "-Xms32m", "-Xmx1536m", "-XX:+UseSerialGC", "-XX:TieredStopAtLevel=1", f"-Djava.io.tmpdir={work}",
                   *os.environ.get("JMODELICA_JAVA_OPTS", "").split(), "-cp", str(home / "lib" / "*"),
                   "org.jmodelica.modelica.compiler.ModelicaCompiler", "-log=w", "-target=cs", "-version=2.0",
                   *(["-opt=" + ",".join(options)] if options else []), f"-out={work}", str(source), model]
        if "," in str(source):
            raise JModelicaError(f"JModelica cannot work in a folder with a comma in its name: {root}. Set "
                                 "NXSTYLE_FMU_CACHE to another one.")
        code, output = run(command, work, env, COMPILE_LIMIT_S, cancelled, on_line, "Compiling the model")
        fmu = work / (model.replace(".", "_") + ".fmu")
        if code or not fmu.is_file():
            raise JModelicaError(f"JModelica could not compile {model}:\n{readable_error(output)}")
        fmi2.unpack(fmu, work / "fmu")
        try:
            (work / "fmu").rename(ready)
        except OSError:
            if not (ready / "modelDescription.xml").is_file():
                raise
    _prune(root)
    return ready


def pack(folder: Path, path) -> None:
    """Write an unpacked FMU from the cache as an .fmu file."""
    target = Path(path)
    fresh = target.with_name(target.name + ".part")
    try:
        with zipfile.ZipFile(fresh, "w", zipfile.ZIP_DEFLATED) as z:
            for p in sorted(Path(folder).rglob("*")):
                if p.is_file():
                    z.write(p, p.relative_to(folder).as_posix())
        os.replace(fresh, target)
    finally:
        fresh.unlink(missing_ok=True)


def _prune(root: Path) -> None:
    entries = [p for p in root.iterdir() if re.fullmatch(r"[0-9a-f]{32}", p.name)]
    for old in sorted(entries, key=lambda p: p.stat().st_mtime, reverse=True)[CACHE_ENTRIES:]:
        shutil.rmtree(old, ignore_errors=True)


def python() -> str:
    """A Python that can run fmi2.py. Inside FreeCAD sys.executable is FreeCAD itself on some builds."""
    names = ("python.exe",) if os.name == "nt" else ("python3", "python")
    for folder in dict.fromkeys([Path(sys.executable).parent, Path(sys.prefix) / "bin", Path(sys.prefix)]):
        for name in names:
            if (folder / name).is_file():
                return str(folder / name)
    if Path(sys.executable).stem.lower().startswith("python"):
        return sys.executable
    found = shutil.which("python3") or shutil.which("python")
    if not found:
        raise JModelicaError("No Python was found to run the simulation in a process of its own.")
    return found


def simulate(fmu: Path, stop: float, steps: int, outputs: list[str], runs=None, tolerance: float = 1e-8,
             keep_going: bool = False, cancelled=lambda: False, progress=None, limit: float = 3600.0):
    """Run an unpacked FMU in a process of its own. Returns (failed {run: reason}, [array of rows per run]):
    see fmi2.py."""
    import json
    try:
        from . import fmi2
    except ImportError:
        import fmi2
    script = Path(__file__).resolve().parent / "fmi2.py"

    def line(text):
        if progress and text.startswith("progress "):
            progress(float(text.split()[1]))

    with tempfile.TemporaryDirectory(prefix="nxstyle-run-", ignore_cleanup_errors=True) as work:
        job = {"fmu": str(fmu), "stop": stop, "steps": steps, "tolerance": tolerance, "outputs": list(outputs),
               "runs": runs or [{}], "keep_going": keep_going, "result": str(Path(work) / "result.bin")}
        (Path(work) / "job.json").write_text(json.dumps(job), encoding="utf-8")
        env = {k: v for k, v in os.environ.items() if k not in ("PYTHONHOME", "PYTHONPATH")}
        _code, output = run([python(), "-I", str(script), str(Path(work) / "job.json")], Path(work), env, limit,
                            cancelled, line, "The simulation")
        try:
            outcome, rows = fmi2.read_result(job)
        except fmi2.FmuError as exc:
            detail = output.strip()[-1500:] if "crashed" in str(exc) else ""
            raise JModelicaError(str(exc) + (f"\n{detail}" if detail else "")) from None
    return {int(k): v for k, v in outcome["failed"].items()}, rows


# --------------------------------------------------------------------------
def main(argv: list[str]) -> int:
    """python jmodelica.py [status | install [ARCHIVE]]"""
    if argv[:1] == ["install"]:
        shown = [""]

        def say(fraction, text):
            line = f"{int(100 * fraction) // 10 * 10:3d} % {text.split(' ')[0]}"
            if line != shown[0]:
                shown[0] = line
                print(line, flush=True)
        try:
            print(f"Installed JModelica {install(argv[1] if len(argv) > 1 else None, say)}")
        except JModelicaError as exc:
            print(exc, file=sys.stderr)
            return 1
        return 0
    print(status())
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
